"""Servicio de autonomía de la carga útil (docs/arquitectura.md). Es el código que iría en vuelo.

Proceso aparte del chatbot. Dos capas:

  Capa determinista (siempre): detector sobre el volcado completo, informe estructurado,
  avisos de severidad alta, previsión de energía y suelo de cierre de pase. Es la que
  garantiza la seguridad y la que queda si el LLM falla, llega tarde o no está.

  Agente (si hay): un LLM con herramientas MCP que se activa en dos disparos:
    - "informe": en t1, con el borrador del informe y el registro completo, hasta el AOS;
    - "vigilancia": en el pase, cuando la previsión entra en la banda de decisión.
  Sus peticiones salen con el retraso que le cuesta pensar (perfil de hardware).

Modos: OFF (no hace nada), SOMBRA (calcula y pide, el OBC ignora las peticiones) y
ACTIVA. El interruptor local fuerza OFF.
"""
from __future__ import annotations

import math

from .analisis import detectar, factor_generacion
from .decisores import Reglas
from .energia import prever_soc
from .icd import MODOS_AUTONOMIA, Informe, Peticion, TelemetriaViva, Volcado
from .interruptor import Interruptor


class ServicioAutonomia:
    def __init__(self, p: dict, decisor=None, interruptor: Interruptor | None = None, agente=None):
        self.p = p
        self.respaldo = Reglas(p["periodo_vigilancia_s"])
        self.decisor = decisor or self.respaldo
        self.interruptor = interruptor
        self.agente = agente
        self.modo = p["modo_inicial"]
        self.factor_gen = 1.0
        self.fallos_decisor = 0
        self.intervenciones_suelo = 0
        self.ultima_prevision: dict | None = None
        self.bitacora: list[str] = []          # persiste entre encendidos (tarjeta de la CM5)
        self.ajustes: list[dict] = []
        self.peticiones: list[dict] = []       # historial con la respuesta del OBC; persiste como la bitácora
        self._por_peticion: dict[int, dict] = {}
        self._salida: list[Peticion] = []      # peticiones del agente, con su hora de llegada
        self._volcado: Volcado | None = None
        self._anomalias: list = []
        self._cierre_pedido = False
        self._ultima_vigilancia = -1e9
        self._agente_libre = -1e9

    def fijar_modo(self, modo: str) -> None:
        if modo not in MODOS_AUTONOMIA:
            raise ValueError(f"modo de autonomía desconocido: {modo}")
        self.modo = modo

    @property
    def activo(self) -> bool:
        return self.modo != "OFF" and not (self.interruptor and self.interruptor.desactivada())

    def nuevo_encendido(self) -> None:
        self._cierre_pedido = False
        self._ultima_vigilancia = -1e9
        self._agente_libre = -1e9
        self._salida.clear()
        if self.agente:
            self.agente.nuevo_encendido()

    def tiempo_analisis_s(self, volcado: Volcado) -> float:
        return len(volcado.muestras) * self.p["coste_analisis_s_muestra"]

    # ---------- historial de peticiones ----------
    MAX_HISTORIAL = 30

    def registrar(self, pet: Peticion) -> Peticion:
        """Apunta una petición al emitirla, de cualquier origen (reglas, suelo, agente)."""
        e = {"t": round(pet.t), "tipo": pet.tipo, "origen": pet.origen, "motivo": pet.motivo,
             "resultado": "pendiente", "t_respuesta": None}
        self.peticiones.append(e)
        self._por_peticion[id(pet)] = e
        if len(self.peticiones) > self.MAX_HISTORIAL:
            viejo = self.peticiones.pop(0)
            self._por_peticion = {k: v for k, v in self._por_peticion.items() if v is not viejo}
        return pet

    def resolver(self, pet: Peticion, resultado: str, t: float) -> None:
        """RESPUESTA_PETICION del OBC (o no_entregada si la CM5 se apagó antes)."""
        e = self._por_peticion.pop(id(pet), None)
        if e is not None:
            e.update(resultado=resultado, t_respuesta=round(t))

    # ---------- agente ----------
    def _emitir(self, pet: Peticion) -> str:
        self.registrar(pet)
        self._salida.append(pet)
        if pet.tipo == "CERRAR_PASE":
            self._cierre_pedido = True
        return "encolada" if self.modo == "ACTIVA" else "encolada_sombra"

    def contexto(self, t: float, disparo: str, entorno: dict | None = None, **extra):
        from .agente import Contexto
        e = entorno or {}
        return Contexto(t=t, disparo=disparo, p=self.p, modo=self.modo, volcado=self._volcado,
                        anomalias=self._anomalias, efemerides=e.get("efemerides"), tv=e.get("tv"),
                        fin_pase=e.get("fin_pase"), aos=e.get("aos"), fase=e.get("fase"),
                        modo_obc=e.get("modo_obc"), factor_gen=self.factor_gen, bitacora=self.bitacora,
                        ajustes=self.ajustes, peticiones=self.peticiones, emitir=self._emitir, **extra)

    def _activar(self, ctx, situacion: dict, plazo_s: float = math.inf):
        try:
            act = self.agente.activar(ctx, situacion, plazo_s)
        except Exception:
            self.fallos_decisor += 1
            return None
        if act.error:
            self.fallos_decisor += 1
        return act

    def sacar_salida(self) -> list[Peticion]:
        out, self._salida = self._salida, []
        return out

    # ---------- informe ----------
    def preparar_informe(self, t: float, volcado: Volcado, disponible_s: float,
                         entorno: dict | None = None) -> tuple[Informe | None, float]:
        """Devuelve (informe, segundos que tarda). None si la autonomía está apagada."""
        if not self.activo:
            return None, 0.0
        n = len(volcado.muestras)
        necesario = self.tiempo_analisis_s(volcado)
        cobertura = 1.0 if necesario <= disponible_s else max(0.0, disponible_s / necesario)
        k = int(n * cobertura)
        muestras = volcado.muestras[n - k:] if k else []
        anomalias = detectar(muestras, volcado.eventos, self.p)
        f = factor_generacion(muestras, self.p)
        if f is not None:
            self.factor_gen = f
        dur = min(necesario, max(0.0, disponible_s))
        inf = Informe(t + dur, completo=cobertura >= 1.0, cobertura=round(cobertura, 3), anomalias=anomalias)
        self._volcado, self._anomalias = volcado, anomalias
        if self.agente is not None:
            plazo = disponible_s - dur - self.p.get("margen_plazo_s", 2.0)
            if plazo > 0:
                ctx = self.contexto(t + dur, "informe", entorno, informe=inf, limite=t + dur + plazo)
                act = self._activar(ctx, self._situacion_informe(ctx, plazo), plazo)
                if act is not None:
                    dur += min(act.latencia_s, plazo)
                    inf.t = t + dur
        elif self.p.get("resumen_llm"):
            try:
                inf.texto = self.decisor.resumen(inf)
            except Exception:
                self.fallos_decisor += 1
        return inf, dur

    def _situacion_informe(self, ctx, plazo: float) -> dict:
        s = {"disparo": "informe", "t": round(ctx.t), "plazo_s": round(plazo, 1),
             "s_hasta_aos": round(ctx.aos - ctx.t) if ctx.aos is not None else None,
             "cobertura_analisis": ctx.informe.cobertura, "entradas_bitacora": len(self.bitacora)}
        if self.p.get("precargar_contexto", True):
            from .agente.herramientas import listar_anomalias
            s["anomalias"] = listar_anomalias(ctx, {})["anomalias"]
        return s

    def avisos(self, informe: Informe | None) -> list[Peticion]:
        """Suelo determinista: un aviso por cada anomalía de severidad alta, haya agente o no."""
        if informe is None or not self.activo:
            return []
        return [self.registrar(Peticion("AVISO_ANOMALIA", informe.t, f"{a.tipo}@{round(a.t_ini)}"))
                for a in informe.anomalias if a.severidad >= 3]

    # ---------- vigilancia ----------
    def vigilar(self, t: float, tv: TelemetriaViva, fin_pase: float, proximo_aos: float | None,
                fraccion_eclipse: float, entorno: dict | None = None) -> list[Peticion]:
        if not self.activo or self._cierre_pedido or proximo_aos is None:
            return []
        if t - self._ultima_vigilancia < self.p["periodo_vigilancia_s"]:
            return []
        self._ultima_vigilancia = t
        prev = prever_soc(self.p, tv.soc, t, fin_pase, proximo_aos - self.p["t1_s"],
                          fraccion_eclipse, self.factor_gen)
        self.ultima_prevision = prev
        if self.agente is None:
            try:
                cerrar, motivo = self.decisor.decidir_cierre(prev)
            except Exception:
                self.fallos_decisor += 1
                cerrar, motivo = self.respaldo.decidir_cierre(prev)
            if not cerrar:
                return []
            self._cierre_pedido = True
            return [self.registrar(Peticion("CERRAR_PASE", t, motivo))]

        en_banda = prev["soc_proximo_si_sigue"] < prev["objetivo"] + self.p["banda_disparo_soc"]
        if en_banda and t >= self._agente_libre:
            e = dict(entorno or {}, tv=tv, fin_pase=fin_pase)
            ctx = self.contexto(t, "vigilancia", e, prevision=prev)
            s = {"disparo": "vigilancia", "t": round(t), "soc": round(tv.soc, 4),
                 "periodo_vigilancia_s": self.p["periodo_vigilancia_s"], "entradas_bitacora": len(self.bitacora)}
            if self.p.get("precargar_contexto", True):
                s["prevision"] = prev
            act = self._activar(ctx, s)
            self._agente_libre = t + (act.latencia_s if act else 0.0)
        salida = self.sacar_salida()
        # suelo: si el último instante útil ya pasó y nadie ha pedido cerrar, lo piden las reglas
        if (not self._cierre_pedido and self.p.get("suelo_reglas", True)
                and prev["soc_proximo_si_sigue"] < prev["objetivo"] and prev["cerrar_en_s"] <= 0):
            self._cierre_pedido = True
            self.intervenciones_suelo += 1
            salida.append(self.registrar(Peticion("CERRAR_PASE", t, "suelo determinista: el agente no cerró a tiempo",
                                                  origen="suelo")))
        return salida
