"""Utilidades comunes de los tests: configuración y escenarios mínimos."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

with open(RAIZ / "config.toml", "rb") as f:
    _CFG = tomllib.load(f)


def cfg(interruptor: str | Path | None = None) -> dict:
    """Copia de config.toml con el interruptor apuntando a un fichero que no existe."""
    c = copy.deepcopy(_CFG)
    c["rutas"]["interruptor"] = str(interruptor or RAIZ / "tests" / "_no_existe.off")
    return c


def escenario(**extra) -> dict:
    """Una órbita, un objetivo al principio y sin fallos."""
    esc = {"nombre": "test", "duracion_s": 5640.0,
           "objetivos": [{"nombre": "valencia", "orbita": 0, "inicio": 0.080, "fin": 0.105}]}
    esc.update(extra)
    return esc
