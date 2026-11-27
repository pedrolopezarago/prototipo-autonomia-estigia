"""Utilidades comunes de los tests: configuración, efemérides sintéticas y muestras de HK."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

from autonomia.icd import MuestraHK
from autonomia.mision import parametros_autonomia
from autonomia.sim import Efemerides, Pase

RAIZ = Path(__file__).resolve().parents[1]

with open(RAIZ / "config.toml", "rb") as f:
    _CFG = tomllib.load(f)


def cfg(**secciones) -> dict:
    """Copia de config.toml con el interruptor apuntando a un fichero que no existe."""
    c = copy.deepcopy(_CFG)
    c["rutas"]["interruptor"] = str(RAIZ / "tests" / "_no_existe.off")
    for k, v in secciones.items():
        c[k].update(v)
    return c


def p_autonomia(**extra) -> dict:
    p = parametros_autonomia(cfg())
    p.update(extra)
    return p


# Un pase útil de 400 s en t=6000 y otro en t=12000; eclipse de 2000 a 4000 y de 8000 a 10000.
PASES = [Pase(6000.0, 6400.0, 40.0), Pase(12000.0, 12400.0, 40.0)]
ECLIPSES = [(2000.0, 4000.0), (8000.0, 10000.0)]


def efemerides() -> Efemerides:
    return Efemerides(list(PASES), list(ECLIPSES), 6000.0)


def muestra(t: float, **campos) -> MuestraHK:
    base = dict(t=t, soc=0.8, v_bat=7.9, p_gen=3.5, p_carga=1.4, t_bat=18.0, calentador=False,
                luz=True, lcl_adcs=True, i_adcs=0.04, modo="ESPERA")
    base.update(campos)
    return MuestraHK(**base)
