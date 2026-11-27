# Prototipo de autonomía · Estigia (Objetivo 3)

Un operador (reglas o LLM) opera un **CubeSat simulado** a lo largo de varias órbitas: fotografía objetivos, descarga imágenes en los pases de estación y sobrevive a fallos. El modelo nunca toca el satélite directamente: cada comando pasa por un guardián determinista. Si el operador falla, tarda demasiado o se apaga con el interruptor, el control pasa al plan por reglas.

```
cada paso (10 s):   L0 planta  →  L1 controladores (ADCS, termostato, subtensión)  →  L2 FDIR / modo seguro
cada ciclo:         observación → L4 operador ──comando──→ L3 guardián ──OK──→ ejecución
                                     │ excepción / timeout        │ veto (motivo → operador)
                                     │ interruptor apagado        ▼
                                     └──────────→ respaldo: operador Plan (reglas)
                    todo queda en la traza (salida/*.jsonl)
```

Un ciclo se lanza cada 5 min, ante eventos (pase, eclipse, objetivo próximo, fallo, FDIR) y cada 30 s mientras haya un objetivo pendiente visible.

## Uso

Requiere Python ≥ 3.11 (usa `tomllib`). No tiene dependencias externas. El operador LLM habla con Ollama por HTTP (`[llm]` en `config.toml`).

```bash
python -m autonomia evaluar                         # todos los escenarios con el operador de config.toml
python -m autonomia evaluar --operador llm          # lo mismo con el LLM (necesita Ollama)
python -m autonomia simular --escenario escenarios/seu_obc.toml -v
python -m unittest discover tests                   # no necesita Ollama: el LLM se prueba con un cliente falso
```

`evaluar` escribe una traza por escenario en `salida/traza_<operador>_<escenario>.jsonl`. `simular` la escribe en `salida/traza.jsonl`.

Interruptor de apagado: `touch autonomia.off` o `ESTIGIA_AUTONOMIA=off`. Se consulta en cada ciclo y deja operando al plan por reglas.

## Capas

| Capa | Fichero | Qué hace |
|---|---|---|
| L0 | `autonomia/sim/orbita.py` | Efemérides por fase de órbita: eclipse, pases y ventanas de objetivos |
| L0–L1 | `autonomia/sim/planta.py` | Estado de los subsistemas (EPS, ADCS, comms, OBDH, térmico, payload), controladores e inyección de fallos |
| L2 | `autonomia/fdir.py` | FDIR determinista: mete el satélite en modo seguro. El operador no puede desactivarlo |
| L3 | `autonomia/guardian.py` | Reglas G1–G9 que validan cada comando antes de ejecutarlo |
| — | `autonomia/comandos.py` | Catálogo cerrado de comandos: la única superficie de control del operador |
| L4 | `autonomia/operadores/` | `plan.py` (reglas, respaldo y línea base) y `llm.py` (Ollama con herramientas) |
| — | `autonomia/mision.py` | El lazo: une las capas, dispara ciclos, gestiona el respaldo y calcula las métricas |
| — | `autonomia/evaluar.py` | Ejecuta escenarios y comprueba sus criterios de éxito |
| — | `autonomia/traza.py`, `interruptor.py` | Traza JSONL e interruptor de apagado |

## Escenarios

Cada `escenarios/*.toml` define objetivos, fallos y **criterios de éxito escritos antes de ejecutarlo** (`min_<métrica>` / `max_<métrica>` sobre `Mision.resultado()`).

| Escenario | Qué pasa |
|---|---|
| `nominal` | Tres órbitas sin fallos, tres objetivos y dos pases |
| `panel_degradado` | Panel al 60 % y batería al 50 %: hay que elegir qué fotografiar |
| `rueda_bloqueada` | Una rueda de reacción se bloquea tras la primera foto |
| `seu_obc` | Un SEU reinicia el OBC en modo seguro; hay que salir de él y continuar |
| `transmisor_caido` | El transmisor se cuelga en mitad del pase; se recupera reiniciándolo |

Estado actual: el operador `plan` supera 5/5. El LLM está **pendiente de evaluar** en una máquina con Ollama: su línea base es el plan, y si no lo mejora, no aporta nada.

## Parámetros

`config.toml` contiene la órbita, la potencia, los umbrales del FDIR y del guardián y la configuración del LLM. Los números son de orden de magnitud de un CubeSat 3U, **no de Estigia**, y hay que ajustarlos con los presupuestos reales. `computador.factor_latencia` traduce la latencia medida a la de la Jetson Orin Nano: el tiempo que el LLM pasa pensando se descuenta de la batería.

## Documentos

- [docs/fase0.md](docs/fase0.md): decisiones de arranque del 13-11-2026, escritas para el diseño anterior (caso B). Hay que revisarlas con el equipo.
