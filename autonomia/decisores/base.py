"""Interfaz de decisor.

El decisor solo toma dos decisiones: si pedir al OBC que cierre el pase y, de forma
opcional, qué frase añadir al informe. Todo lo demás (análisis, informe estructurado,
previsión) es código determinista del servicio. Si el decisor lanza una excepción,
el servicio usa Reglas para esa decisión.
"""
from __future__ import annotations

from typing import Protocol

from ..icd import Informe


class Decisor(Protocol):
    nombre: str

    def decidir_cierre(self, prevision: dict) -> tuple[bool, str]:
        """(pedir cierre, motivo)."""
        ...

    def resumen(self, informe: Informe) -> str | None:
        ...
