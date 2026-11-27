"""Planta física de Estigia: energía, térmico y fallos.

- EPS (ISIS ICEPS2): batería 2S1P, paneles fijos en el cuerpo y canales del PDU con
  LCL de rearme automático. El calentador de la batería es autónomo, con umbral de
  15 ºC (TFM §1.3.2.4): ni el OBC ni la CM5 lo mandan.
- Actitud (ISIS iMTQ): solo magnetopares, sin apuntamiento fino. La generación es una
  media con variación lenta por el giro, no depende de ningún modo de apuntamiento.
- Cargas: plataforma, iMTQ, transmisor TTC, calentador y carga útil (CM5 + LoRa),
  cuya potencia la fija el modelo de la CM5 en cada paso.

Los números están en config.toml ([eps], [termico]) y son PROVISIONALES.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .orbita import Efemerides

TIPOS_FALLO = ("panel_degradado", "lcl_disparo", "seu_obc", "frio_extremo", "cm5_colgada")


@dataclass
class Fallo:
    tipo: str
    t: float = 0.0
    valor: float = 0.0
    dur_s: float = 0.0
    canal: str = "adcs"
    pase: int | None = None        # alternativa a t: relativo al AOS del pase n (desde 0)
    desde_aos_s: float = 0.0

    def __post_init__(self):
        if self.tipo not in TIPOS_FALLO:
            raise ValueError(f"fallo desconocido: {self.tipo}")


class Planta:
    def __init__(self, ef: Efemerides, eps: dict, termico: dict, fallos: list[Fallo], dt: float,
                 carga_inicial: float, semilla: int = 0):
        self.ef, self.p, self.pt, self.dt = ef, eps, termico, dt
        self.rng = random.Random(semilla)
        self.fallos = sorted(fallos, key=lambda f: f.t)
        self.capacidad_wh = eps["capacidad_wh"]
        self.carga_wh = self.capacidad_wh * carga_inicial
        self.temp_bat = termico["temp_inicial_c"]
        self.calentador = False
        self.factor_solar = 1.0
        self.frio_c, self._fin_frio = 0.0, -1.0
        self.lcl_adcs, self._rearme_adcs = True, -1.0
        # estado que fijan el OBC y la CM5
        self.ttc_tx = False
        self.lora_tx = False
        self.carga_util_w = 0.0
        self.cm5_encendida = False
        # salidas del paso
        self.corte = False
        self.p_gen = 0.0
        self.p_carga = 0.0
        self.luz = True
        self.t = 0.0

    @property
    def soc(self) -> float:
        return self.carga_wh / self.capacidad_wh

    def _aplicar_fallos(self, t: float) -> list[str]:
        ev = []
        while self.fallos and self.fallos[0].t <= t:
            f = self.fallos.pop(0)
            if f.tipo == "panel_degradado":
                self.factor_solar = f.valor
            elif f.tipo == "lcl_disparo":
                self.lcl_adcs, self._rearme_adcs = False, t + (f.dur_s or self.p["lcl_rearme_s"])
            elif f.tipo == "frio_extremo":
                self.frio_c, self._fin_frio = f.valor, t + f.dur_s
            ev.append(f"fallo:{f.tipo}")   # seu_obc y cm5_colgada los atienden OBC y CM5
        return ev

    def paso(self, t: float) -> list[str]:
        p, pt, dt = self.p, self.pt, self.dt
        self.t = t
        ev = self._aplicar_fallos(t)
        if not self.lcl_adcs and t >= self._rearme_adcs:
            self.lcl_adcs = True
        if self.frio_c and t >= self._fin_frio:
            self.frio_c = 0.0

        eclipse = self.ef.en_eclipse(t)
        self.luz = not eclipse
        giro = 1.0 + p["variacion_actitud"] * math.sin(2 * math.pi * t / p["periodo_giro_s"])
        self.p_gen = 0.0 if eclipse else p["generacion_iluminado_w"] * self.factor_solar * giro

        # térmico: tendencia al objetivo de iluminación o eclipse; termostato autónomo con 1 ºC de histéresis
        if not self.corte:
            if self.temp_bat < pt["umbral_calentador_c"]:
                self.calentador = True
            elif self.temp_bat > pt["umbral_calentador_c"] + 1.0:
                self.calentador = False
        else:
            self.calentador = False
        objetivo = (pt["objetivo_eclipse_c"] if eclipse else pt["objetivo_iluminado_c"]) + self.frio_c
        dT = (objetivo - self.temp_bat) / pt["constante_s"]
        dT += pt["calentamiento_c_s"] if self.calentador else 0.0
        dT += pt["calentamiento_cm5_c_s"] if self.cm5_encendida else 0.0
        self.temp_bat += dT * dt

        if self.corte:
            cargas = 0.0
        else:
            cargas = p["plataforma_base_w"] + (p["adcs_w"] if self.lcl_adcs else 0.0)
            cargas += p["ttc_tx_w"] if self.ttc_tx else 0.0
            cargas += p["calentador_w"] if self.calentador else 0.0
            cargas += self.carga_util_w
        self.p_carga = cargas
        self.carga_wh = max(0.0, min(self.capacidad_wh, self.carga_wh + (self.p_gen - cargas) * dt / 3600))

        if not self.corte and self.soc < self._corte_soc:
            self.corte = True
            ev.append("corte_subtension")
        elif self.corte and self.soc > 0.20:
            self.corte = False
            ev.append("fin_corte_subtension")
        return ev

    _corte_soc = 0.05

    def medir(self, valor: float) -> float:
        """Medida con ruido relativo de los sensores de housekeeping."""
        return valor * (1.0 + self.rng.gauss(0.0, self.p["ruido_medida"]))
