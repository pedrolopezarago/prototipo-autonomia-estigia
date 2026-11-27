# Simulador

El simulador reproduce Estigia a nivel ConOps: órbita, pases, energía, térmico, OBC, carga útil, chatbot y tierra. Así se puede medir la autonomía antes de tener hardware. Usa solo la biblioteca estándar de Python 3.11 o posterior.

## Qué se modela

| Módulo | Qué es |
|---|---|
| `sim/orbita.py` | Órbita circular con precesión J2, Tierra en rotación y sombra cilíndrica. Pases sobre ETSIT con elevación ≥ 15º y eclipses |
| `sim/planta.py` | EPS: batería, paneles con giro lento, calentador autónomo a 15 ºC y LCL con rearme. Modelo térmico de un nodo. Inyección de fallos |
| `sim/obc.py` | OBC: modos, FDIR, cronograma del pase, registro de housekeeping y eventos, watchdog de la CM5, bajada por TTC y árbitro de peticiones |
| `sim/cm5.py` | La CM5 como hardware: alimentación, arranque, cuelgues, cola de peticiones. Ejecuta el servicio de autonomía real (`servicio.py`) |
| `sim/lora.py` | Usuarios LoRa y tiempos del chatbot (tokens/s, cola, cierre de admisión) |
| `sim/tierra.py` | Lo que baja por TTC y lo que detecta tierra con eso, usando el mismo detector que a bordo |
| `mision.py` | El lazo de simulación (paso de 5 s), la comparación con los fallos inyectados y las métricas |

La carga útil se modela en el **peor caso: 10 W** todo el tiempo que está encendida.

Todos los parámetros están en `config.toml`. Los que todavía no tienen valor medido van marcados como `PROVISIONAL`.

## Escenarios

Cada escenario es un fichero TOML en `escenarios/` con sus criterios de éxito, escritos antes de ejecutarlo.

| Escenario | Qué pasa |
|---|---|
| `nominal` | Dos días sin fallos, autonomía en SOMBRA (como empezaría en vuelo) |
| `orbita_sso` | Igual, con órbita heliosíncrona de 97,5º |
| `bateria_justa` | Generación baja (2,3 W) y batería al 55 %: la autonomía tiene que cerrar pases a tiempo |
| `sombra` · `autonomia_off` | Lo mismo en SOMBRA y en OFF: sin autonomía activa, el satélite acaba en modo Seguro |
| `lcl_entre_pases` | El LCL del iMTQ salta 10 s dos veces entre pases |
| `panel_degradado` | Una cara de paneles rinde al 60 % |
| `calentador_largo` | 6 h de frío extremo |
| `reinicio_obc` | Un SEU reinicia el OBC antes de un pase |
| `cm5_cae` | La CM5 se cuelga con LoRa abierto |
| `barrido_trafico` | 32 usuarios LoRa: dónde se satura el pase |
| `agente_activo` | El agente en ACTIVA prioriza la bajada de los transitorios |
| `agente_adversario` | Un cliente que intenta romperlo todo contra la guardia y el suelo |

### Escribir uno

```toml
descripcion = "Qué pasa y qué se espera"
duracion_s = 172800.0
telecomandos = [ { t = 0.0, comando = "AUTONOMIA_MODO", valor = "ACTIVA" } ]
fallos = [
  { tipo = "lcl_disparo", pase = 1, desde_aos_s = -3000.0, dur_s = 10.0 },
]

[config.eps]            # cualquier sección de config.toml se puede sobrescribir
generacion_iluminado_w = 2.3

[criterios]             # min_<métrica> o max_<métrica> sobre el resultado
max_entradas_seguro = 0
min_detectados_bordo = 1
```

- **Tipos de fallo:** `panel_degradado`, `lcl_disparo`, `seu_obc`, `frio_extremo` y `cm5_colgada`. Se sitúan por tiempo absoluto (`t`) o respecto al AOS de un pase útil (`pase` y `desde_aos_s`).
- **`requiere_agente = true`** obliga a ejecutar el escenario con el agente.

## Métricas

| Grupo | Métricas |
|---|---|
| Plataforma | Entradas y tiempo en modo Seguro, cortes por subtensión, transmisiones TTC y LoRa simultáneas, SoC mínimo |
| Energía | Wh de carga útil por pase |
| Conversaciones | Mensajes enviados, respondidos, rechazados al cerrar y perdidos |
| Ventaja a bordo | Fallos detectados a bordo y en tierra, falsos positivos, retraso, bytes generados frente a bajados |
| Informe | Entregados, incompletos, tarde y tamaño |
| Peticiones | Cierres pedidos y aceptados, avisos, ventanas priorizadas, intervenciones del suelo |
| Agente | Activaciones, llamadas al LLM, herramientas, rechazos de la guardia, activaciones fuera de plazo, latencia y tokens |

## Comandos

```bash
python -m autonomia evaluar [--decisor reglas|agente] [--llm guion|ollama|openai|adversario] [--hardware cm5|jetson_orin_nano|medido]
python -m autonomia simular --escenario escenarios/agente_activo.toml --decisor agente
python -m autonomia barrido --escenario escenarios/lcl_entre_pases.toml --param pase.t1_s --valores 60,90,120,180 --decisor agente
python -m autonomia mcp --escenario escenarios/lcl_entre_pases.toml --pase 1 --momento informe --modo ACTIVA
python -m autonomia simular --escenario escenarios/nominal.toml --exportar-volcados salida/volcados
python -m autonomia banco --volcado salida/volcados/volcado_04.json
```

- `simular` deja una traza JSONL en `salida/`, con cada pase, petición, telecomando y activación del agente: situación, llamadas a herramientas, rechazos y latencia.
- `mcp` congela la simulación en un momento de un pase y sirve las herramientas por stdio a cualquier cliente MCP.
- `banco` mide en la CM5 real cuánto tarda el detector sobre un volcado exportado.
