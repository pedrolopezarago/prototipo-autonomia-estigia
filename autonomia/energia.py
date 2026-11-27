"""Previsión de energía de la CM5 (spec §6.3).

Estima el SoC con el que se llegará al inicio del próximo pase (AOS−t1) y el último
momento en que cerrar el pase actual todavía deja llegar con el margen pedido. Usa
solo lo que la CM5 sabe: telemetría viva, efemérides del OBC y su modelo de consumo,
corregido con la generación medida en el último volcado (si un panel rinde menos,
la previsión lo sabe).

Cerrar en tc cuesta la carga útil desde ahora hasta tc más el tramo t2 de cierre
ordenado, así que el SoC previsto es lineal en tc y el límite sale directo.
"""
from __future__ import annotations


def balance_orbital_w(p: dict, fraccion_eclipse: float, factor_generacion: float) -> float:
    """Potencia neta media por órbita con la carga útil apagada."""
    gen = p["generacion_esperada_w"] * factor_generacion * (1.0 - fraccion_eclipse)
    return gen - p["consumo_plataforma_w"] - p["calentador_medio_w"]


def prever_soc(p: dict, soc: float, t: float, fin_pase: float, proximo_inicio: float,
               fraccion_eclipse: float, factor_generacion: float = 1.0) -> dict:
    cap, pcu = p["capacidad_wh"], p["potencia_carga_util_w"]
    bal = balance_orbital_w(p, fraccion_eclipse, factor_generacion)
    resto = max(0.0, fin_pase - t)
    hasta_proximo = max(resto, proximo_inicio - t)
    objetivo = p["soc_min_carga_util"] + p["margen_soc"]
    # SoC en el próximo inicio si se cierra ya (con t2) y si se sigue hasta el final
    si_cierra = soc + (bal * hasta_proximo - pcu * p["t2_s"]) / 3600 / cap
    si_sigue = soc + (bal * hasta_proximo - pcu * resto) / 3600 / cap
    # último instante de cierre que deja el objetivo: si_cierra - pcu*(tc - t) = objetivo
    cerrar_en = (si_cierra - objetivo) * 3600 * cap / pcu if pcu > 0 else float("inf")
    return {
        "soc": round(soc, 4),
        "soc_proximo_si_sigue": round(min(1.0, si_sigue), 4),
        "soc_proximo_si_cierra": round(min(1.0, si_cierra), 4),
        "objetivo": round(objetivo, 4),
        "cerrar_en_s": round(cerrar_en),          # <= 0: ya hay que cerrar; >= resto: no hace falta
        "resto_pase_s": round(resto),
        "hueco_s": round(hasta_proximo - resto),
        "balance_orbital_w": round(bal, 3),
        "factor_generacion": round(factor_generacion, 3),
    }
