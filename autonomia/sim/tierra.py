"""Segmento de tierra (ETSIT): lo que llega por el TTC y lo que tierra puede detectar con ello.

Es la línea base para medir la ventaja de analizar a bordo (docs/mision.md). Tierra usa el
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
        self.muestras_ventana = 0     # muestras a resolución completa por PRIORIZAR_BAJADA

    def recibir(self, t: float, presupuesto: int, muestras: list[MuestraHK], eventos: list[Evento],
                informe: Informe | None, informe_bytes: int,
                ventana: tuple[float, float] | None = None) -> dict:
        """Reparte el presupuesto: informe > eventos > ventana priorizada > housekeeping diezmado."""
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
        prioridad: list[MuestraHK] = []
        if ventana is not None:
            prioridad = [m for m in muestras if ventana[0] <= m.t <= ventana[1]][:max(0, libre // BYTES_MUESTRA)]
            libre -= len(prioridad) * BYTES_MUESTRA
            self.muestras_ventana += len(prioridad)
            ya = {id(m) for m in prioridad}
            muestras = [m for m in muestras if id(m) not in ya]
        cabe = libre // BYTES_MUESTRA
        if cabe >= len(muestras):
            resto = muestras
        elif cabe <= 0:
            resto = []
        else:
            resto = muestras[::math.ceil(len(muestras) / cabe)]
        recibidas = sorted(prioridad + resto, key=lambda m: m.t)
        libre += len(prioridad) * BYTES_MUESTRA
        usados = presupuesto - libre + len(recibidas) * BYTES_MUESTRA
        self.bytes_bajados += usados
        self.detecciones += [(a, t) for a in detectar(recibidas, ev, self.p)]
        return {"informe": informe is not None, "eventos": len(ev), "muestras": len(recibidas),
                "muestras_ventana": len(prioridad), "muestras_generadas": len(muestras) + len(prioridad),
                "bytes": usados}
