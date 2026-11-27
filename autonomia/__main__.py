"""CLI del prototipo.

  python -m autonomia simular --escenario escenarios/nominal.toml [--operador plan|llm] [-v]
  python -m autonomia evaluar [--operador plan|llm] [--escenarios escenarios/]
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from .evaluar import cargar_escenario, evaluar_escenario, imprimir
from .operadores import LLM, Plan


def fabrica_operador(cfg: dict, nombre: str):
    if nombre == "plan":
        return Plan
    if nombre == "llm":
        l = cfg["llm"]
        return lambda: LLM(l["modelo"], l["host"], l["timeout_s"], l["max_llamadas"],
                           l["temperatura"], l["num_ctx"], l["pensar"])
    raise ValueError(f"operador desconocido: {nombre}")


def mostrar_ciclo(m) -> None:
    ultimo = m.bitacora[-1] if m.bitacora else ""
    s = m.planta.sat
    print(f"  [{ultimo.split(':', 1)[0]:>8}] soc={s.eps.soc:5.0%} modo={s.adcs.modo:<15}"
          f"{' SEGURO' if s.modo_seguro else ''}  {ultimo.split(':', 1)[-1].strip()[:110]}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="autonomia")
    p.add_argument("--config", default="config.toml")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("simular")
    s.add_argument("--escenario", required=True)
    s.add_argument("--operador")
    s.add_argument("-v", "--verbose", action="store_true", help="mostrar cada ciclo")
    e = sub.add_parser("evaluar")
    e.add_argument("--operador")
    e.add_argument("--escenarios", default="escenarios")
    args = p.parse_args(argv)

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    nombre_op = args.operador or cfg["operador"]
    fabrica = fabrica_operador(cfg, nombre_op)

    if args.cmd == "simular":
        esc = cargar_escenario(args.escenario)
        print(f"Escenario {esc['nombre']} · operador {nombre_op} · traza {cfg['rutas']['traza']}")
        r = evaluar_escenario(cfg, esc, fabrica, cfg["rutas"]["traza"],
                              mostrar_ciclo if args.verbose else None)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if not r["incumplidos"] else 1

    filas = []
    for ruta in sorted(Path(args.escenarios).glob("*.toml")):
        esc = cargar_escenario(ruta)
        traza = Path(cfg["rutas"]["traza"]).with_name(f"traza_{nombre_op}_{esc['nombre']}.jsonl")
        print(f"… {esc['nombre']}", file=sys.stderr, flush=True)
        filas.append((esc["nombre"], evaluar_escenario(cfg, esc, fabrica, traza)))
    print(f"Operador: {nombre_op}\n")
    imprimir(filas)
    return 0 if all(not r["incumplidos"] for _, r in filas) else 1


if __name__ == "__main__":
    sys.exit(main())
