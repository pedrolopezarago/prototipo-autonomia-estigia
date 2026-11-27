"""Interfaz de operador (L4).

Un operador recibe la observación del ciclo y una función `ejecutar(nombre, args)` que pasa
cada comando por el guardián. Devuelve un resumen del ciclo. No toca la planta directamente.
Si lanza una excepción, el lazo usa el operador de respaldo para ese ciclo.
"""
from __future__ import annotations

from typing import Callable, Protocol

Ejecutar = Callable[[str, dict], dict]


class Operador(Protocol):
    nombre: str

    def ciclo(self, obs: dict, ejecutar: Ejecutar) -> str:
        ...
