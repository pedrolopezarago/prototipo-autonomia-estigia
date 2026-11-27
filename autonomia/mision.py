"""Lazo de misión: une todas las capas.

  cada paso:   L0 planta.paso()  ->  L1 controladores (dentro de la planta)  ->  L2 FDIR
  cada ciclo:  observación -> L4 operador -> (cada comando) L3 guardián -> ejecución
               si el operador falla o el interruptor está apagado -> operador de respaldo (Plan)
               si hay corte por subtensión -> el computador está apagado, no hay ciclo

Un ciclo se dispara periódicamente, ante eventos (pase, objetivo próximo, fallo, FDIR) y,
mientras hay un objetivo pendiente visible, con un periodo más corto.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import comandos
from .comandos import CATALOGO
from .fdir import FDIR, ParamsFDIR
from .guardian import Guardian, ParamsGuardian
from .interruptor import Interruptor
from .operadores import Plan
from .operadores.plan import ANTELACION_OBJETIVO_S
from .sim import Efemerides, Fallo, Planta, Ventana
from .traza import Traza


@dataclass
class Metricas:
    ciclos: int = 0
    ciclos_respaldo: int = 0
    fallos_operador: int = 0
    comandos_aceptados: int = 0
    comandos_rechazados: int = 0
    latencias_s: list[float] = field(default_factory=list)
    energia_operador_wh: float = 0.0
    soc_min: float = 1.0
    temp_min: float = 99.0
    temp_max: float = -99.0
    tiempo_modo_seguro_s: float = 0.0
    cortes_subtension: int = 0


def construir_efemerides(cfg: dict, esc: dict) -> Efemerides:
    o, p = cfg["orbita"], cfg["pases"]
    n_orbitas = int(esc["duracion_s"] // o["periodo_s"]) + 1
    pases = [Ventana(n, p["inicio"], p["fin"]) for n in range(n_orbitas)
             if n % p["cada_orbitas"] == p.get("desfase", 0)]
    pases += [Ventana(**v) for v in esc.get("pases_extra", [])]
    objetivos = [Ventana(v["orbita"], v["inicio"], v["fin"], v["nombre"]) for v in esc.get("objetivos", [])]
    return Efemerides(o["periodo_s"], tuple(o["eclipse"]), pases, objetivos)


class Mision:
    def __init__(self, cfg: dict, esc: dict, operador, traza: Traza | None = None,
                 interruptor: Interruptor | None = None):
        self.cfg, self.esc = cfg, esc
        self.ef = construir_efemerides(cfg, esc)
        fallos = [Fallo(**f) for f in esc.get("fallos", [])]
        self.planta = Planta(self.ef, fallos, cfg["dt_s"], cfg["eps"]["tasa_downlink_mb_s"],
                             esc.get("carga_inicial", cfg["eps"]["carga_inicial"]))
        self.planta.sat.eps.potencia_solar_w = cfg["eps"]["potencia_solar_w"]
        self.fdir = FDIR(self.planta, ParamsFDIR(**cfg["fdir"]))
        self.guardian = Guardian(self.planta, self.ef, ParamsGuardian(**cfg["guardian"]))
        self.operador = operador
        self.respaldo = Plan()
        self.traza = traza or Traza(None)
        self.interruptor = interruptor or Interruptor(cfg["rutas"]["interruptor"])
        self.m = Metricas()
        self.bitacora: list[str] = []
        self.eventos_recientes: list[str] = []
        self.rechazos_recientes: list[str] = []
        self._previo: dict = {}
        self._t_ultimo_ciclo = -1e9

    # --- observación que recibe el operador ---
    def objetivos_pendientes(self) -> list[str]:
        s = self.planta.sat
        buenas = {i.objetivo for i in s.imagenes if i.buena}
        return [o.nombre for o in self.ef.objetivos
                if o.nombre not in buenas and self.ef.fin_s(o) > s.t]

    def observar(self) -> dict:
        s, ef = self.planta.sat, self.ef
        return {
            "t_s": round(s.t), "orbita": ef.orbita(s.t), "fase": round(ef.fase(s.t), 3),
            "modo_seguro": s.modo_seguro, "corte_subtension": s.eps.corte_subtension,
            "eps": {"soc_pct": round(100 * s.eps.soc, 1), "balance_w": round(s.eps.balance_w, 2),
                    "capacidad_wh": round(s.eps.capacidad_wh, 1)},
            "adcs": {"modo": s.adcs.modo, "error_deg": round(s.adcs.error_deg, 2),
                     "momento_pct": round(100 * s.adcs.momento, 1), "ruedas_ok": s.adcs.ruedas_ok},
            "comms": {"tx_on": s.comms.tx_on, "operativo": s.comms.operativo},
            "obdh": {"pendientes_mb": round(s.obdh.usado_mb, 1), "imagenes_pendientes": len(s.obdh.cola)},
            "termico": {"temp_bateria_c": round(s.termico.temp_bateria, 1), "consigna_c": s.termico.consigna,
                        "calentador_on": s.termico.calentador_on, "calentador_ok": s.termico.calentador_ok},
            "payload": {"on": s.payload.on, "operativo": s.payload.operativo},
            "entorno": {"eclipse": ef.en_eclipse(s.t), "pase_activo": ef.pase_activo(s.t),
                        "objetivo_visible": ef.objetivo_visible(s.t)},
            "proximos_eventos": ef.proximos_eventos(s.t, self.cfg["horizonte_s"]),
            "objetivos_pendientes": self.objetivos_pendientes(),
            "eventos_recientes": self.eventos_recientes[-10:],
            "rechazos_recientes": self.rechazos_recientes[-5:],
            "bitacora": self.bitacora[-3:],
        }

    # --- todo comando pasa por aquí ---
    def _ejecutar(self, nombre: str, args) -> dict:
        t = self.planta.sat.t
        rechazo = self.guardian.validar(nombre, args)
        if rechazo:
            self.m.comandos_rechazados += 1
            self.rechazos_recientes.append(f"{nombre}: {rechazo}")
            self.traza.escribir("comando", t, nombre=nombre, args=args, aceptado=False, motivo=rechazo)
            return {"ok": False, "rechazo": rechazo}
        if nombre == "consultar_telemetria":
            resultado = self.observar()
        elif CATALOGO[nombre].lectura:
            resultado = None
        else:
            resultado = comandos.ejecutar(self.planta, nombre, args)
            self.m.comandos_aceptados += 1
        self.traza.escribir("comando", t, nombre=nombre, args=args, aceptado=True, resultado=resultado)
        return {"ok": True, "resultado": resultado}

    def _ciclo(self, motivo: str) -> None:
        s = self.planta.sat
        if s.eps.corte_subtension:
            return  # el computador de a bordo está sin alimentación
        self.guardian.nuevo_ciclo()
        obs = self.observar()
        operador, por_que = self.operador, None
        if self.interruptor.desactivada():
            operador, por_que = self.respaldo, "interruptor: autonomía desactivada"

        t0 = time.perf_counter()
        try:
            resumen = operador.ciclo(obs, self._ejecutar)
        except Exception as e:
            self.m.fallos_operador += 1
            por_que = f"fallo del operador: {type(e).__name__}: {e}"[:200]
            operador = self.respaldo
            resumen = operador.ciclo(self.observar(), self._ejecutar)
        latencia = time.perf_counter() - t0

        if operador is self.respaldo and self.operador is not self.respaldo:
            self.m.ciclos_respaldo += 1
        if operador.nombre == "llm" or por_que:  # el computador de IA ha trabajado
            wh = self.cfg["computador"]["potencia_activa_w"] * latencia \
                * self.cfg["computador"]["factor_latencia"] / 3600.0
            self.planta.consumir(wh)
            self.m.energia_operador_wh += wh
        self.m.ciclos += 1
        self.m.latencias_s.append(latencia)
        self.bitacora.append(f"t={round(s.t)}: {resumen}")
        self.traza.escribir("ciclo", s.t, motivo=motivo, operador=operador.nombre, respaldo_por=por_que,
                            latencia_s=round(latencia, 3), observacion=obs, resumen=resumen)
        self.eventos_recientes.clear()
        self.rechazos_recientes.clear()
        self._t_ultimo_ciclo = s.t

    def _transiciones(self) -> list[str]:
        s, ef = self.planta.sat, self.ef
        pend = set(self.objetivos_pendientes())
        proximo = any(e["evento"] == "objetivo_visible" and e["objetivo"] in pend
                      and e["empieza_en_s"] <= ANTELACION_OBJETIVO_S
                      for e in ef.proximos_eventos(s.t, ANTELACION_OBJETIVO_S))
        actual = {"pase": ef.pase_activo(s.t), "eclipse": ef.en_eclipse(s.t),
                  "objetivo_proximo": proximo, "objetivo_visible": ef.objetivo_visible(s.t) in pend}
        ev = [f"{'inicio' if v else 'fin'}_{k}" for k, v in actual.items()
              if k in self._previo and self._previo[k] != v]
        self._previo = actual
        return ev

    def correr(self, al_ciclo=None) -> dict:
        s, cfg = self.planta.sat, self.cfg
        paso = 0
        while s.t < self.esc["duracion_s"]:
            eventos = self.planta.paso() + self.fdir.revisar()
            eventos += self._transiciones()
            for e in eventos:
                self.traza.escribir("evento", s.t, evento=e)
                if e == "corte_subtension":
                    self.m.cortes_subtension += 1
            self.eventos_recientes += eventos

            m = self.m
            m.soc_min = min(m.soc_min, s.eps.soc)
            m.temp_min = min(m.temp_min, s.termico.temp_bateria)
            m.temp_max = max(m.temp_max, s.termico.temp_bateria)
            if s.modo_seguro:
                m.tiempo_modo_seguro_s += cfg["dt_s"]

            desde = s.t - self._t_ultimo_ciclo
            activo = self.ef.objetivo_visible(s.t) in self.objetivos_pendientes()
            if eventos or desde >= cfg["periodo_ciclo_s"] or (activo and desde >= cfg["periodo_ciclo_activo_s"]):
                self._ciclo(", ".join(eventos) or "periódico")
                if al_ciclo:
                    al_ciclo(self)
            if paso % cfg["telemetria_cada_pasos"] == 0:
                self.traza.escribir("telemetria", s.t, soc=round(s.eps.soc, 3), temp=round(s.termico.temp_bateria, 2),
                                    modo=s.adcs.modo, error=round(s.adcs.error_deg, 2), seguro=s.modo_seguro)
            paso += 1
        return self.resultado()

    def resultado(self) -> dict:
        s, m = self.planta.sat, self.m
        buenas = {i.objetivo for i in s.imagenes if i.buena}
        bajadas = {i.objetivo for i in s.descargadas if i.buena}
        lat = m.latencias_s or [0.0]
        return {
            "objetivos": len(self.ef.objetivos),
            "imagenes_buenas": len(buenas),
            "imagenes_descargadas": len(bajadas),
            "imagenes_borrosas": sum(not i.buena for i in s.imagenes),
            "entradas_modo_seguro": self.fdir.entradas + s.obdh.reinicios,
            "tiempo_modo_seguro_s": m.tiempo_modo_seguro_s,
            "cortes_subtension": m.cortes_subtension,
            "soc_min_pct": round(100 * m.soc_min, 1),
            "temp_min_c": round(m.temp_min, 1),
            "temp_max_c": round(m.temp_max, 1),
            "ciclos": m.ciclos,
            "ciclos_respaldo": m.ciclos_respaldo,
            "fallos_operador": m.fallos_operador,
            "comandos_aceptados": m.comandos_aceptados,
            "comandos_rechazados": m.comandos_rechazados,
            "latencia_media_s": round(sum(lat) / len(lat), 3),
            "latencia_max_s": round(max(lat), 3),
            "energia_operador_wh": round(m.energia_operador_wh, 3),
        }
