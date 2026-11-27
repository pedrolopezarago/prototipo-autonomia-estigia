"""CLI del prototipo.

  python -m autonomia simular --escenario escenarios/nominal.toml [--decisor reglas|llm] [--exportar-volcados DIR]
  python -m autonomia evaluar [--decisor reglas|llm] [--escenarios escenarios/]
  python -m autonomia barrido --escenario escenarios/bateria_justa.toml --param pase.t1_s --valores 45,60,90,120
  python -m autonomia banco --volcado salida/volcados/volcado_03.json      # en la CM5: mide el coste del análisis
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
import tomllib
from pathlib import Path

from .analisis import detectar
from .decisores import DecisorLLM, Reglas
from .evaluar import cargar_escenario, evaluar_escenario, imprimir
from .icd import Evento, MuestraHK, Volcado
from .mision import fusionar, parametros_autonomia

METRICAS_BARRIDO = ["pases_carga_util", "entradas_seguro", "tiempo_seguro_s", "soc_min_pct",
                    "wh_carga_util_por_pase", "mensajes_enviados", "mensajes_respondidos",
                    "mensajes_perdidos_cierre", "cierres_aceptados", "informes_incompletos", "informes_tarde"]


def crear_decisor(cfg: dict, nombre: str):
    if nombre == "reglas":
        return Reglas(cfg["autonomia"]["periodo_vigilancia_s"])
    if nombre == "llm":
        l = cfg["llm"]
        return DecisorLLM(l["modelo"], l["host"], l["timeout_s"], l["temperatura"])
    raise ValueError(f"decisor desconocido: {nombre}")


def _valor(texto: str):
    for tipo in (int, float):
        try:
            return tipo(texto)
        except ValueError:
            pass
    return {"true": True, "false": False}.get(texto.lower(), texto)


def _anidar(ruta: str, valor) -> dict:
    out: dict = {}
    d = out
    partes = ruta.split(".")
    for k in partes[:-1]:
        d = d.setdefault(k, {})
    d[partes[-1]] = valor
    return out


def exportar_volcados(volcados: list[Volcado], carpeta: Path) -> None:
    carpeta.mkdir(parents=True, exist_ok=True)
    for i, v in enumerate(volcados):
        datos = {"muestras": [dataclasses.asdict(m) for m in v.muestras],
                 "eventos": [dataclasses.asdict(e) for e in v.eventos]}
        (carpeta / f"volcado_{i:02d}.json").write_text(json.dumps(datos), encoding="utf-8")


def banco(cfg: dict, ruta: str, repeticiones: int) -> None:
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    v = Volcado([MuestraHK(**m) for m in datos["muestras"]], [Evento(**e) for e in datos["eventos"]])
    p = parametros_autonomia(cfg)
    t0 = time.perf_counter()
    for _ in range(repeticiones):
        anomalias = detectar(v.muestras, v.eventos, p)
    dur = (time.perf_counter() - t0) / repeticiones
    n = max(1, len(v.muestras))
    print(f"volcado: {len(v.muestras)} muestras, {len(v.eventos)} eventos, {v.bytes / 1024:.1f} KB")
    print(f"análisis: {dur * 1000:.1f} ms por volcado, {dur / n * 1e6:.1f} µs por muestra, {len(anomalias)} anomalías")
    print(f"→ [autonomia] coste_analisis_s_muestra = {dur / n:.2e}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="autonomia")
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("simular")
    s.add_argument("--escenario", required=True)
    s.add_argument("--decisor")
    s.add_argument("--exportar-volcados")
    e = sub.add_parser("evaluar")
    e.add_argument("--decisor")
    e.add_argument("--escenarios", default="escenarios")
    b = sub.add_parser("barrido")
    b.add_argument("--escenario", required=True)
    b.add_argument("--param", required=True, help="clave de config, p. ej. trafico.usuarios")
    b.add_argument("--valores", required=True, help="lista separada por comas")
    b.add_argument("--decisor")
    k = sub.add_parser("banco")
    k.add_argument("--volcado", required=True)
    k.add_argument("--repeticiones", type=int, default=20)
    args = ap.parse_args(argv)

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)

    if args.cmd == "banco":
        banco(cfg, args.volcado, args.repeticiones)
        return 0

    nombre = args.decisor or cfg["decisor"]
    decisor = crear_decisor(cfg, nombre)

    if args.cmd == "simular":
        esc = cargar_escenario(args.escenario)
        print(f"Escenario {esc['nombre']} · decisor {nombre} · traza {cfg['rutas']['traza']}")
        cb = (lambda m: exportar_volcados(m.cm5.volcados, Path(args.exportar_volcados))) if args.exportar_volcados else None
        r = evaluar_escenario(cfg, esc, decisor, cfg["rutas"]["traza"], cb)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if not r["incumplidos"] else 1

    if args.cmd == "barrido":
        esc = cargar_escenario(args.escenario)
        valores = [_valor(x) for x in args.valores.split(",")]
        print(f"Barrido de {args.param} en {esc['nombre']} · decisor {nombre}\n")
        print(f"{args.param:>22}" + "".join(f"{m[:13]:>14}" for m in METRICAS_BARRIDO))
        for v in valores:
            esc_v = dict(esc, config=fusionar(esc.get("config", {}), _anidar(args.param, v)))
            r = evaluar_escenario(cfg, esc_v, crear_decisor(cfg, nombre))
            print(f"{str(v):>22}" + "".join(f"{r[m]:>14}" for m in METRICAS_BARRIDO))
        return 0

    filas = []
    for ruta in sorted(Path(args.escenarios).glob("*.toml")):
        esc = cargar_escenario(ruta)
        traza = Path(cfg["rutas"]["traza"]).with_name(f"traza_{nombre}_{esc['nombre']}.jsonl")
        print(f"… {esc['nombre']}", file=sys.stderr, flush=True)
        filas.append((esc["nombre"], evaluar_escenario(cfg, esc, crear_decisor(cfg, nombre), traza)))
    print(f"Decisor: {nombre}\n")
    imprimir(filas)
    return 0 if all(not r["incumplidos"] for _, r in filas) else 1


if __name__ == "__main__":
    sys.exit(main())
