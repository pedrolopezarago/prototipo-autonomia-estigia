"""Evaluación: corre escenarios y comprueba sus criterios de éxito.

Criterios admitidos en [criterios] del escenario: min_<métrica> y max_<métrica> sobre
cualquier clave de Mision.resultado(). Se escriben ANTES de correr el escenario.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from .interruptor import Interruptor
from .mision import Mision
from .traza import Traza


def cargar_escenario(ruta: str | Path) -> dict:
    with open(ruta, "rb") as f:
        esc = tomllib.load(f)
    esc.setdefault("nombre", Path(ruta).stem)
    return esc


def comprobar(resultado: dict, criterios: dict) -> list[str]:
    """Devuelve la lista de criterios incumplidos."""
    fallos = []
    for clave, limite in criterios.items():
        tipo, metrica = clave.split("_", 1)
        v = resultado[metrica]
        if (tipo == "min" and v < limite) or (tipo == "max" and v > limite):
            fallos.append(f"{metrica}={v} ({tipo} {limite})")
    return fallos


def evaluar_escenario(cfg: dict, esc: dict, decisor=None, ruta_traza=None, mision_cb=None, agente=None) -> dict:
    m = Mision(cfg, esc, decisor, Traza(ruta_traza), Interruptor(cfg["rutas"]["interruptor"]), agente=agente)
    r = m.correr()
    r["incumplidos"] = comprobar(r, esc.get("criterios", {}))
    if mision_cb:
        mision_cb(m)
    return r


def imprimir(filas: list[tuple[str, dict]]) -> None:
    print(f"{'escenario':<18}{'pases':>8}{'soc min':>8}{'seguro':>7}{'Wh/pase':>8}{'resp/env':>9}"
          f"{'bordo':>6}{'tierra':>7}{'fallos':>7}{'bajado':>7}{'cierres':>8}  resultado")
    for nombre, r in filas:
        estado = "✔" if not r["incumplidos"] else "✘ " + "; ".join(r["incumplidos"])
        print(f"{nombre:<18}{str(r['pases_carga_util']) + '/' + str(r['pases']):>8}{r['soc_min_pct']:>8}"
              f"{r['entradas_seguro']:>7}{r['wh_carga_util_por_pase']:>8}"
              f"{str(r['mensajes_respondidos']) + '/' + str(r['mensajes_enviados']):>9}"
              f"{r['detectados_bordo']:>6}{r['detectados_tierra']:>7}{r['fallos_detectables']:>7}"
              f"{r['fraccion_bajada']:>7}{r['cierres_aceptados']:>8}  {estado}")
    con_agente = [(n, r) for n, r in filas if "agente_activaciones" in r]
    if con_agente:
        print(f"\n{'agente':<18}{'activ':>7}{'llm':>6}{'herram':>7}{'rechaz':>7}{'tarde':>6}{'lat max':>8}"
              f"{'suelo':>6}{'ventan':>7}{'resum':>6}{'recom':>6}")
        for nombre, r in con_agente:
            print(f"{nombre:<18}{r['agente_activaciones']:>7}{r['agente_llamadas_llm']:>6}{r['agente_herramientas']:>7}"
                  f"{r['agente_rechazos_guardia']:>7}{r['agente_fuera_plazo']:>6}{r['agente_latencia_max_s']:>8}"
                  f"{r['intervenciones_suelo']:>6}{r['ventanas_priorizadas']:>7}{r['informes_con_resumen']:>6}"
                  f"{r['recomendaciones']:>6}")
    ok = sum(not r["incumplidos"] for _, r in filas)
    print(f"\n{ok}/{len(filas)} escenarios superados")
