"""Segmento de tierra (ETSIT): lo que llega por el TTC y lo que tierra puede detectar con ello.

Es la línea base para medir la ventaja de analizar a bordo (spec §3). Tierra usa el
mismo detector que la CM5, pero solo sobre lo que cabe en el enlace: baliza, informe
de a bordo, eventos y el housekeeping diezmado al presupuesto de bytes del pase.
"""
from __future__ import annotations

import math

from ..analisis import detectar
from ..icd import BYTES_EVENTO, BYTES_MUESTRA, Anomalia, Evento, Informe, MuestraHK


class Tierra:
    def __init__(self, p_autonomia: dict, recibe_eventos: bool = True):
        self.p = p_autonomia
        self.recibe_eventos = recibe_eventos
        self.detecciones: list[tuple[Anomalia, float]] = []        # (anomalía, cuándo la supo tierra)
        self.detecciones_bordo: list[tuple[Anomalia, float]] = []  # anomalías del informe de a bordo
        self.informes: list[Informe] = []
        self.bytes_bajados = 0

    def recibir(self, t: float, presupuesto: int, muestras: list[MuestraHK], eventos: list[Evento],
                informe: Informe | None, informe_bytes: int) -> dict:
        """Reparte el presupuesto: informe > eventos > housekeeping diezmado."""
        libre = presupuesto
        if informe is not None and informe_bytes <= libre:
            libre -= informe_bytes
            self.informes.append(informe)
            self.detecciones_bordo += [(a, t) for a in informe.anomalias]
        else:
            informe = None
        ev = []
        if self.recibe_eventos:
            n_ev = min(len(eventos), libre // BYTES_EVENTO)
            ev = eventos[:n_ev]
            libre -= n_ev * BYTES_EVENTO
        cabe = libre // BYTES_MUESTRA
        if cabe >= len(muestras):
            recibidas = muestras
        elif cabe <= 0:
            recibidas = []
        else:
            recibidas = muestras[::math.ceil(len(muestras) / cabe)]
        usados = presupuesto - libre + len(recibidas) * BYTES_MUESTRA
        self.bytes_bajados += usados
        self.detecciones += [(a, t) for a in detectar(recibidas, ev, self.p)]
        return {"informe": informe is not None, "eventos": len(ev), "muestras": len(recibidas),
                "muestras_generadas": len(muestras), "bytes": usados}
