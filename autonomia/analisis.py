"""Detección de anomalías en el registro de housekeeping (docs/arquitectura.md).

Es código de vuelo: corre en la CM5 sobre el volcado completo. Tierra usa la misma
función sobre lo que le llega por el TTC, para que la comparación entre detectar a
bordo y en tierra sea justa: mismo algoritmo, distintos datos.

Tres familias:
  1. Límites fijos: valores fuera de rango (SoC, temperatura, LCL del iMTQ).
  2. Desvío respecto al modelo: generación en iluminación por debajo de lo esperado;
     calentador funcionando en eclipse más de lo previsto.
  3. Eventos entre pases: reinicios, entradas en modo seguro, watchdog de la CM5.
"""
from __future__ import annotations

from .icd import Anomalia, Evento, MuestraHK

EVENTO_A_ANOMALIA = {
    "REINICIO_OBC": ("reinicio_obc", "OBC", 3),
    "ENTRADA_SEGURO": ("entrada_seguro", "OBC", 3),
    "WATCHDOG_CM5": ("watchdog_cm5", "PL", 2),
    "CORTE_SUBTENSION": ("corte_subtension", "EPS", 3),
}


def _tramos(muestras: list[MuestraHK], cond) -> list[list[MuestraHK]]:
    """Tramos contiguos de muestras que cumplen cond."""
    tramos, actual = [], []
    for m in muestras:
        if cond(m):
            actual.append(m)
        elif actual:
            tramos.append(actual)
            actual = []
    if actual:
        tramos.append(actual)
    return tramos


def _limites(muestras: list[MuestraHK], p: dict) -> list[Anomalia]:
    out = []
    for tr in _tramos(muestras, lambda m: m.soc < p["soc_limite"]):
        out.append(Anomalia("soc_bajo", "EPS", tr[0].t, tr[-1].t, 2, min(m.soc for m in tr), p["soc_limite"]))
    for tr in _tramos(muestras, lambda m: not (p["temp_bateria_min_c"] <= m.t_bat <= p["temp_bateria_max_c"])):
        peor = max(tr, key=lambda m: abs(m.t_bat - 20))
        ref = p["temp_bateria_min_c"] if peor.t_bat < p["temp_bateria_min_c"] else p["temp_bateria_max_c"]
        out.append(Anomalia("temperatura_bateria", "TCS", tr[0].t, tr[-1].t, 3, peor.t_bat, ref))
    for tr in _tramos(muestras, lambda m: m.i_adcs < 0.005):
        out.append(Anomalia("lcl_disparo", "ADCS", tr[0].t, tr[-1].t, 2, 0.0, p["adcs_corriente_a"]))
    return out


def _desvios(muestras: list[MuestraHK], p: dict, generacion_esperada_w: float) -> list[Anomalia]:
    out = []
    n_min = p["muestras_min_arco"]
    for tr in _tramos(muestras, lambda m: m.luz):
        if len(tr) < n_min:
            continue
        media = sum(m.p_gen for m in tr) / len(tr)
        if media < p["fraccion_desvio_generacion"] * generacion_esperada_w:
            out.append(Anomalia("generacion_baja", "EPS", tr[0].t, tr[-1].t, 2, media, generacion_esperada_w))
    for tr in _tramos(muestras, lambda m: not m.luz):
        if len(tr) < n_min:
            continue
        ciclo = sum(m.calentador for m in tr) / len(tr)
        if ciclo > p["ciclo_calentador_max"]:
            out.append(Anomalia("calentador_excesivo", "TCS", tr[0].t, tr[-1].t, 2, ciclo, p["ciclo_calentador_max"]))
    return out


def _eventos(eventos: list[Evento]) -> list[Anomalia]:
    out = []
    for e in eventos:
        if e.tipo in EVENTO_A_ANOMALIA:
            tipo, sub, sev = EVENTO_A_ANOMALIA[e.tipo]
            out.append(Anomalia(tipo, sub, e.t, e.t, sev, float(e.dato), 0.0))
    return out


def detectar(muestras: list[MuestraHK], eventos: list[Evento], p: dict) -> list[Anomalia]:
    return _limites(muestras, p) + _desvios(muestras, p, p["generacion_esperada_w"]) + _eventos(eventos)


def factor_generacion(muestras: list[MuestraHK], p: dict) -> float | None:
    """Generación media medida en iluminación / esperada. Corrige la previsión de energía."""
    luz = [m.p_gen for m in muestras if m.luz]
    if len(luz) < p["muestras_min_arco"]:
        return None
    return (sum(luz) / len(luz)) / p["generacion_esperada_w"]
