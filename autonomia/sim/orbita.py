"""Efemérides simplificadas: órbita circular LEO con eclipse, pases de estación y objetivos.

No hay mecánica orbital real: todo se expresa como fase de órbita (0..1). Es suficiente
para que el operador tenga que planificar alrededor de ventanas que se abren y cierran.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Ventana:
    orbita: int
    inicio: float  # fase 0..1
    fin: float
    nombre: str = ""


class Efemerides:
    def __init__(self, periodo_s: float, eclipse: tuple[float, float],
                 pases: list[Ventana], objetivos: list[Ventana]):
        self.periodo_s = periodo_s
        self.eclipse = eclipse
        self.pases = pases
        self.objetivos = objetivos

    def orbita(self, t: float) -> int:
        return int(t // self.periodo_s)

    def fase(self, t: float) -> float:
        return (t % self.periodo_s) / self.periodo_s

    def _dentro(self, v: Ventana, t: float) -> bool:
        return self.orbita(t) == v.orbita and v.inicio <= self.fase(t) < v.fin

    def en_eclipse(self, t: float) -> bool:
        return self.eclipse[0] <= self.fase(t) < self.eclipse[1]

    def pase_activo(self, t: float) -> bool:
        return any(self._dentro(p, t) for p in self.pases)

    def objetivo_visible(self, t: float) -> str | None:
        return next((o.nombre for o in self.objetivos if self._dentro(o, t)), None)

    def inicio_s(self, v: Ventana) -> float:
        return (v.orbita + v.inicio) * self.periodo_s

    def fin_s(self, v: Ventana) -> float:
        return (v.orbita + v.fin) * self.periodo_s

    def proximos_eventos(self, t: float, horizonte_s: float) -> list[dict]:
        """Eventos futuros dentro del horizonte, ordenados. Es lo que permite planificar."""
        ev = []
        for p in self.pases:
            if t < self.fin_s(p) and self.inicio_s(p) - t <= horizonte_s:
                ev.append({"evento": "pase_estacion", "empieza_en_s": round(max(0, self.inicio_s(p) - t)),
                           "dura_s": round(self.fin_s(p) - max(t, self.inicio_s(p)))})
        for o in self.objetivos:
            if t < self.fin_s(o) and self.inicio_s(o) - t <= horizonte_s:
                ev.append({"evento": "objetivo_visible", "objetivo": o.nombre,
                           "empieza_en_s": round(max(0, self.inicio_s(o) - t)),
                           "dura_s": round(self.fin_s(o) - max(t, self.inicio_s(o)))})
        P = self.periodo_s
        base = self.orbita(t) * P
        for k in range(0, int(horizonte_s // P) + 2):
            ini, fin = base + (k + self.eclipse[0]) * P, base + (k + self.eclipse[1]) * P
            if t < fin and ini - t <= horizonte_s:
                ev.append({"evento": "eclipse", "empieza_en_s": round(max(0, ini - t)),
                           "dura_s": round(fin - max(t, ini))})
        return sorted(ev, key=lambda e: e["empieza_en_s"])
