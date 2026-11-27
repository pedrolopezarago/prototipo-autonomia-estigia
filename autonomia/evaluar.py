"""Evaluación: corre escenarios con un operador y comprueba sus criterios de éxito.

Criterios admitidos en [criterios] del escenario: min_<métrica> y max_<métrica>, sobre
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


def evaluar_escenario(cfg: dict, esc: dict, crear_operador, ruta_traza=None, al_ciclo=None) -> dict:
    m = Mision(cfg, esc, crear_operador(), Traza(ruta_traza),
               Interruptor(cfg["rutas"]["interruptor"]))
    r = m.correr(al_ciclo)
    r["incumplidos"] = comprobar(r, esc.get("criterios", {}))
    return r


def imprimir(filas: list[tuple[str, dict]]) -> None:
    cab = f"{'escenario':<20}{'img ok/bajadas':>15}{'m.seguro':>9}{'cortes':>7}{'soc min':>8}" \
          f"{'rechazos':>9}{'respaldo':>9}{'lat s':>7}  resultado"
    print(cab)
    for nombre, r in filas:
        estado = "✔" if not r["incumplidos"] else "✘ " + "; ".join(r["incumplidos"])
        print(f"{nombre:<20}{str(r['imagenes_buenas']) + '/' + str(r['imagenes_descargadas']) + ' de ' + str(r['objetivos']):>15}"
              f"{r['entradas_modo_seguro']:>9}{r['cortes_subtension']:>7}{r['soc_min_pct']:>8}"
              f"{r['comandos_rechazados']:>9}{r['ciclos_respaldo']:>9}{r['latencia_media_s']:>7}  {estado}")
    ok = sum(not r["incumplidos"] for _, r in filas)
    print(f"\n{ok}/{len(filas)} escenarios superados")
