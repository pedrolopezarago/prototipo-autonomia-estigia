"""Interruptor local de apagado, para el banco de pruebas.

La autonomía está desactivada si existe el fichero bandera o si la variable de entorno
ESTIGIA_AUTONOMIA vale "off". Se consulta en cada paso, así que se puede apagar en
caliente (`touch autonomia.off`) sin reiniciar nada ni tocar el resto del payload.
"""
from __future__ import annotations

import os
from pathlib import Path


class Interruptor:
    def __init__(self, fichero: str | Path):
        self.fichero = Path(fichero)

    def desactivada(self) -> bool:
        return os.environ.get("ESTIGIA_AUTONOMIA", "").lower() == "off" or self.fichero.exists()
