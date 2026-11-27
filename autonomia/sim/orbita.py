"""Efemérides de Estigia: pases sobre la estación ETSIT y eclipses.

Órbita circular con precesión del nodo por J2, Tierra esférica que rota y Sol fijo
en la fecha dada. No es un propagador de vuelo, pero da pases de duración y
frecuencia realistas sobre Valencia (elevación >= 15º) y la fracción de eclipse
que corresponde a la inclinación y la altitud. Los parámetros están en [orbita].
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

MU = 398600.4418        # km^3/s^2
RE = 6378.137           # km
J2 = 1.08263e-3
WE = 7.2921159e-5       # rad/s
OBLICUIDAD = math.radians(23.44)


@dataclass(frozen=True)
class Pase:
    aos: float
    los: float
    elev_max_deg: float = 0.0

    @property
    def dura_s(self) -> float:
        return self.los - self.aos


class Efemerides:
    """Ventanas precalculadas. Se puede construir directamente con listas (tests)."""

    def __init__(self, pases: list[Pase], eclipses: list[tuple[float, float]], periodo_s: float):
        self.pases = sorted(pases, key=lambda p: p.aos)
        self.eclipses = sorted(eclipses)
        self.periodo_s = periodo_s
        self._ini_ecl = [e[0] for e in self.eclipses]
        self._aos = [p.aos for p in self.pases]

    def en_eclipse(self, t: float) -> bool:
        i = bisect.bisect_right(self._ini_ecl, t) - 1
        return i >= 0 and t < self.eclipses[i][1]

    def pase_en(self, t: float) -> Pase | None:
        i = bisect.bisect_right(self._aos, t) - 1
        return self.pases[i] if i >= 0 and t < self.pases[i].los else None

    def siguientes_pases(self, t: float, n: int = 3) -> list[Pase]:
        """Pases cuyo AOS es posterior a t."""
        i = bisect.bisect_right(self._aos, t)
        return self.pases[i:i + n]

    def fraccion_eclipse(self, duracion_s: float | None = None) -> float:
        if not self.eclipses:
            return 0.0
        total = duracion_s or (self.eclipses[-1][1] - self.eclipses[0][0])
        return min(1.0, sum(f - i for i, f in self.eclipses) / total) if total > 0 else 0.0


def _unir_tramos(ts: list[float], dentro: list[bool], paso: float) -> list[tuple[float, float]]:
    tramos, ini = [], None
    for t, d in zip(ts, dentro):
        if d and ini is None:
            ini = t
        elif not d and ini is not None:
            tramos.append((ini, t))
            ini = None
    if ini is not None:
        tramos.append((ini, ts[-1] + paso))
    return tramos


def calcular_efemerides(orb: dict, est: dict, duracion_s: float) -> Efemerides:
    r = RE + orb["altitud_km"]
    n = math.sqrt(MU / r ** 3)
    inc = math.radians(orb["inclinacion_deg"])
    raan0 = math.radians(orb.get("raan_deg", 0.0))
    u0 = math.radians(orb.get("argumento_latitud_deg", 0.0))
    raan_dot = -1.5 * n * J2 * (RE / r) ** 2 * math.cos(inc)
    paso = orb.get("paso_efemerides_s", 10.0)

    lam = 2 * math.pi * (orb.get("dia_del_anio", 80) - 80) / 365.25
    sol = (math.cos(lam), math.sin(lam) * math.cos(OBLICUIDAD), math.sin(lam) * math.sin(OBLICUIDAD))

    lat, lon = math.radians(est["latitud_deg"]), math.radians(est["longitud_deg"])
    elev_min = est["elevacion_min_deg"]

    ts, elevs, sombra = [], [], []
    t = 0.0
    while t <= duracion_s + paso:
        u, raan = u0 + n * t, raan0 + raan_dot * t
        cu, su, co, so, ci, si = math.cos(u), math.sin(u), math.cos(raan), math.sin(raan), math.cos(inc), math.sin(inc)
        x = r * (co * cu - so * su * ci)
        y = r * (so * cu + co * su * ci)
        z = r * su * si
        # eclipse: sombra cilíndrica
        d = x * sol[0] + y * sol[1] + z * sol[2]
        perp2 = (x - d * sol[0]) ** 2 + (y - d * sol[1]) ** 2 + (z - d * sol[2]) ** 2
        sombra.append(d < 0 and perp2 < RE ** 2)
        # estación en ECI
        th = lon + WE * t
        ex, ey, ez = math.cos(lat) * math.cos(th), math.cos(lat) * math.sin(th), math.sin(lat)
        rx, ry, rz = x - RE * ex, y - RE * ey, z - RE * ez
        rho = math.sqrt(rx * rx + ry * ry + rz * rz)
        elevs.append(math.degrees(math.asin((rx * ex + ry * ey + rz * ez) / rho)))
        ts.append(t)
        t += paso

    pases = []
    i = 1
    while i < len(ts):
        if elevs[i - 1] < elev_min <= elevs[i]:
            aos = ts[i - 1] + paso * (elev_min - elevs[i - 1]) / (elevs[i] - elevs[i - 1])
            j, emax = i, elevs[i]
            while j + 1 < len(ts) and elevs[j + 1] >= elev_min:
                j += 1
                emax = max(emax, elevs[j])
            if j + 1 < len(ts):
                los = ts[j] + paso * (elevs[j] - elev_min) / (elevs[j] - elevs[j + 1])
                if los <= duracion_s:
                    pases.append(Pase(round(aos, 1), round(los, 1), round(emax, 1)))
            i = j + 1
        i += 1
    return Efemerides(pases, _unir_tramos(ts, sombra, paso), 2 * math.pi / n)
