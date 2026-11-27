"""Servicio de autonomía de la CM5 (spec §6). Es el código que iría en vuelo.

Proceso aparte del chatbot. En cada encendido:
  1. recibe el VOLCADO_HK y las EFEMERIDES del OBC;
  2. analiza el registro completo en el tiempo que queda hasta el AOS (si no da
     tiempo, analiza la parte más reciente y marca el informe como incompleto);
  3. entrega el INFORME_AOS y un AVISO_ANOMALIA por cada anomalía de severidad alta;
  4. durante el pase vigila la energía y, si hace falta, pide CERRAR_PASE una vez.

Modos: OFF (no hace nada), SOMBRA (calcula y pide, el OBC ignora las peticiones) y
ACTIVA. El interruptor local fuerza OFF.
"""
from __future__ import annotations

from .analisis import detectar, factor_generacion
from .decisores import Reglas
from .energia import prever_soc
from .icd import MODOS_AUTONOMIA, Informe, Peticion, TelemetriaViva, Volcado
from .interruptor import Interruptor


class ServicioAutonomia:
    def __init__(self, p: dict, decisor=None, interruptor: Interruptor | None = None):
        self.p = p
        self.respaldo = Reglas(p["periodo_vigilancia_s"])
        self.decisor = decisor or self.respaldo
        self.interruptor = interruptor
        self.modo = p["modo_inicial"]
        self.factor_gen = 1.0
        self.fallos_decisor = 0
        self.ultima_prevision: dict | None = None
        self._cierre_pedido = False
        self._ultima_vigilancia = -1e9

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

    def tiempo_analisis_s(self, volcado: Volcado) -> float:
        return len(volcado.muestras) * self.p["coste_analisis_s_muestra"]

    def preparar_informe(self, t: float, volcado: Volcado, disponible_s: float) -> tuple[Informe | None, float]:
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
        if self.p.get("resumen_llm"):
            try:
                inf.texto = self.decisor.resumen(inf)
            except Exception:
                self.fallos_decisor += 1
        return inf, dur

    def avisos(self, informe: Informe | None) -> list[Peticion]:
        if informe is None or not self.activo:
            return []
        return [Peticion("AVISO_ANOMALIA", informe.t, f"{a.tipo}@{round(a.t_ini)}")
                for a in informe.anomalias if a.severidad >= 3]

    def vigilar(self, t: float, tv: TelemetriaViva, fin_pase: float, proximo_aos: float | None,
                fraccion_eclipse: float) -> list[Peticion]:
        if not self.activo or self._cierre_pedido or proximo_aos is None:
            return []
        if t - self._ultima_vigilancia < self.p["periodo_vigilancia_s"]:
            return []
        self._ultima_vigilancia = t
        prev = prever_soc(self.p, tv.soc, t, fin_pase, proximo_aos - self.p["t1_s"],
                          fraccion_eclipse, self.factor_gen)
        self.ultima_prevision = prev
        try:
            cerrar, motivo = self.decisor.decidir_cierre(prev)
        except Exception:
            self.fallos_decisor += 1
            cerrar, motivo = self.respaldo.decidir_cierre(prev)
        if not cerrar:
            return []
        self._cierre_pedido = True
        return [Peticion("CERRAR_PASE", t, motivo)]
