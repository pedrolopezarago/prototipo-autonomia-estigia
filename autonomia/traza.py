"""Traza: una línea JSON por registro (ciclo, comando, evento o telemetría).

Toda decisión deja traza: qué vio el operador, qué propuso, qué dijo el guardián y qué pasó.
"""
from __future__ import annotations

import json
from pathlib import Path


class Traza:
    def __init__(self, ruta: str | Path | None):
        self.ruta = Path(ruta) if ruta else None
        if self.ruta:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            self.ruta.write_text("", encoding="utf-8")

    def escribir(self, tipo: str, t: float, **datos) -> None:
        if not self.ruta:
            return
        with open(self.ruta, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tipo": tipo, "t": t, **datos}, ensure_ascii=False, default=str) + "\n")
