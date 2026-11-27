# Prototipo de autonomía · Estigia (Objetivo 3)

Agente de autonomía para la carga útil de Estigia (CubeSat 2U de Pluton UPV): **un LLM que decide y actúa con herramientas MCP**, encima de una capa determinista que lo hace seguro. Incluye un simulador del satélite a nivel ConOps para medirlo.

Especificaciones:
- [.plans/agente-mcp-spec.md](.plans/agente-mcp-spec.md): el agente, las herramientas, la guardia y el estudio de hardware;
- [.plans/autonomia-estigia-spec.md](.plans/autonomia-estigia-spec.md): el satélite, el ICD y el simulador.

> El agente lee a bordo el **registro completo** de telemetría que tierra nunca recibe. Con él, escribe y prioriza el informe del AOS y decide durante el pase si cerrar antes para llegar con batería al siguiente. **Solo pide**: el OBC decide siempre, una guardia valida cada llamada y un suelo determinista actúa si el LLM falla o llega tarde. Tierra lo apaga por telecomando.

## Por qué a bordo

Tierra no tiene los datos completos; los tiene el satélite. El TTC (de 1,2 a 19,2 kbps, semidúplex, compartido con LoRa y con una sola estación) baja en cada pase:
- el 60 % del housekeeping con la órbita del TFM;
- el 19 % con la heliosíncrona.

El agente analiza el registro entero en t1. Después gasta ese poco enlace en lo que importa: con `priorizar_bajada`, tierra recibe a resolución completa la ventana de un transitorio que diezmado no vería. Dentro del pase, la decisión de cerrar tiene que tomarse a bordo, porque desde AOS+45 s la antena está en LoRa.

## Arquitectura

```
OBC (Triskel): modos · FDIR · cronograma · conmutador RF · registro HK · ÁRBITRO (OFF/SOMBRA/ACTIVA)
   │ VOLCADO_HK · EFEMERIDES · telemetría viva          ▲ CERRAR_PASE · AVISO_ANOMALIA · PRIORIZAR_BAJADA
   ▼                                                    │
CM5 / Jetson · servicio de autonomía ───────────────────┤
   ├─ capa determinista: detector · informe · avisos · previsión de energía · suelo de cierre
   └─ agente LLM ── cliente MCP ══ JSON-RPC ══ servidor MCP ── GUARDIA ── 16 herramientas
                                                     ▲
                       Claude Desktop / Claude Code / banco (mismo servidor, misma guardia)
```

| Disparo | Cuándo | Qué hace el agente |
|---|---|---|
| `informe` | En t1, tras el análisis determinista y hasta el AOS | Resume para tierra, recomienda, avisa, prioriza la ventana de bajada y anota en la bitácora |
| `vigilancia` | En el pase, solo si el SoC previsto entra en la banda de decisión | Decide si pedir el cierre del pase o ajustar el margen |

Las herramientas de lectura son cálculos deterministas: el LLM decide con números que no inventa. Las de acción pasan por la guardia, que comprueba:
- el perfil del disparo;
- el esquema JSON;
- el presupuesto por activación y por pase;
- los rangos, la ventana y el plazo.

Después decide el árbitro del OBC, que devuelve una respuesta por cada petición; el agente la consulta en la siguiente activación con `consultar_peticiones`. El agente no ordena modos del OBC: `pedir_cierre_pase` solo adelanta el fin del pase y, con él, la vuelta de NOMINAL a ESPERA. El agente no ve tráfico LoRa, así que los usuarios del chatbot no pueden inyectarle instrucciones.

Cronograma del pase (TFM §1.3.4.3), implementado en el OBC simulado:

| Momento | Qué pasa |
|---|---|
| AOS−t1 | Comprobación de salud. Si es correcta, se enciende la CM5, que recibe el volcado: primero lo analiza la capa determinista y después el agente prepara el informe |
| AOS | Ráfaga TTC: baliza, informe, eventos, ventana priorizada y housekeeping diezmado |
| +15 s | Subida de telecomandos, entre ellos `AUTONOMIA_MODO` |
| +45 s | Fase LoRa: el chatbot atiende y el servicio vigila la energía |
| LOS−t2 | Dejan de admitirse mensajes nuevos |
| LOS | Se apaga la CM5 |

## Uso

Requiere Python ≥ 3.11 y no tiene dependencias externas.

```bash
python -m autonomia evaluar                                          # capa determinista sola
python -m autonomia evaluar --decisor agente                         # agente (cliente guion, perfil CM5)
python -m autonomia evaluar --decisor agente --hardware jetson_orin_nano
python -m autonomia barrido --escenario escenarios/lcl_entre_pases.toml --param pase.t1_s \
       --valores 60,75,90,120,180 --decisor agente --hardware cm5
python -m autonomia simular --escenario escenarios/agente_activo.toml     # traza en salida/traza.jsonl
python -m unittest discover tests
```

Clientes del agente (`--llm`):

| Cliente | Qué es |
|---|---|
| `guion` | **No es un LLM.** Política escrita a mano con el mismo protocolo de herramientas, para probar la tubería en este Mac |
| `adversario` | Intenta todo lo que la guardia debe parar |
| `ollama` | `/api/chat` con herramientas (`qwen3:4b` por defecto; el modelo del chatbot no sirve porque no llama herramientas) |
| `openai` | `llama-server` de llama.cpp o vLLM, por ejemplo en una Jetson |

**Las ejecuciones con LLM real se hacen en otra máquina**:

```bash
python -m autonomia evaluar --decisor agente --llm ollama --hardware medido    # latencia real de esa máquina
python -m autonomia evaluar --decisor agente --llm ollama --hardware cm5       # tokens reales proyectados a la CM5
```

### Servidor MCP para probar a mano

`mcp` congela la simulación en un momento de un pase y expone ese estado por stdio. Las acciones van al árbitro del OBC simulado:

```bash
python -m autonomia mcp --escenario escenarios/lcl_entre_pases.toml --pase 1 --momento informe --modo ACTIVA
```

Para registrarlo en Claude Code o Claude Desktop (`.mcp.json` o `claude_desktop_config.json`):

```json
{ "mcpServers": { "estigia": {
    "command": "python3",
    "args": ["-m", "autonomia", "mcp", "--escenario", "escenarios/lcl_entre_pases.toml", "--pase", "1", "--momento", "informe", "--modo", "ACTIVA"],
    "cwd": "/ruta/a/Prototipo de Autonomia" } } }
```

Interruptor local, para el banco: `touch autonomia.off` o `ESTIGIA_AUTONOMIA=off`.

## Código

| Fichero | Qué es |
|---|---|
| `autonomia/agente/agente.py` | Bucle LLM↔herramientas, prompt de sistema y modelo de latencia por hardware |
| `autonomia/agente/mcp.py` | Servidor y cliente MCP (JSON-RPC 2.0; transportes en proceso y stdio) |
| `autonomia/agente/herramientas.py` | Las 16 herramientas con su esquema JSON |
| `autonomia/agente/guardia.py` | Validación de esquema, perfiles, presupuestos y plazos |
| `autonomia/agente/llm.py` | Clientes Ollama y OpenAI-compatible; sustitutos `guion` y `adversario` |
| `autonomia/agente/procedimientos.md` | Reglas de vuelo y procedimientos (herramienta y recurso MCP) |
| `autonomia/agente/gemelo.py` | Estado congelado de la simulación para el servidor `mcp` |
| `autonomia/servicio.py` | **Código de vuelo** de la CM5: capa determinista, disparadores del agente y suelo |
| `autonomia/analisis.py`, `energia.py` | Detector de anomalías y previsión de SoC. Tierra usa el mismo detector |
| `autonomia/icd.py` | Mensajes OBC↔CM5 con su tamaño en bytes: borrador del ICD para FSW |
| `autonomia/decisores/` | `reglas.py` (respaldo) y `llm.py` (decisor JSON antiguo) |
| `autonomia/sim/` | Órbita, planta (EPS, térmico, fallos), OBC, CM5, chatbot y tierra |
| `autonomia/mision.py`, `evaluar.py` | Lazo, comparación con los fallos inyectados y métricas |

## Estado actual

Los 13 escenarios pasan con la capa determinista y con el agente en los dos perfiles. Hay 76 tests. Con el agente:

| Resultado | |
|---|---|
| `agente_activo` | El agente prioriza la bajada de los dos disparos de LCL que solo se veían a bordo. **Tierra pasa de detectar 1 de 2 a 2 de 2** con sus propios datos |
| `agente_adversario` | La guardia rechaza 522 de 546 llamadas y el suelo cierra los 6 pases que hacía falta: **0 entradas en modo seguro** |
| **CM5 frente a Jetson** | El prompt del informe ocupa ~2050 tokens. En la CM5 tarda ~120 s y necesita **t1 ≈ 180 s** (+32 % de energía de carga útil por pase). En la Jetson tarda ~15 s y basta **t1 ≈ 75 s** |
| Contexto precargado | Una ronda LLM↔herramienta menos por activación (1,2 llamadas en lugar de 2,2) |

Hallazgos de la capa determinista, que siguen vigentes:
- Con batería justa, la autonomía evita 15,4 h en modo seguro.
- Con 4 usuarios o más, el chatbot pierde mensajes en el LOS.
- t1 = 60 s basta si no hay agente.

**Todos los números físicos y los perfiles de hardware son provisionales**, marcados así en `config.toml`. Faltan:
- tokens/s y tiempo de carga del modelo medidos en la CM5 y en una Jetson;
- consumos reales;
- inclinación de la órbita;
- comparar varios LLM reales con el `guion` (spec del agente, §9).
