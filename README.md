# Autonomía de Estigia

**Un agente LLM con herramientas MCP para la carga útil de Estigia, el CubeSat 2U de Pluton UPV, encerrado en una capa de seguridad determinista. Incluye un simulador de la misión para medirlo.**

El agente lee a bordo el registro completo de telemetría, que tierra nunca recibe entero. Con él prepara el informe de cada pase, decide qué datos merece la pena bajar y, durante el pase, si hay que cerrarlo antes para llegar con batería al siguiente. **El agente nunca manda:** pide, el ordenador de a bordo (OBC) decide, una guardia valida cada llamada y unas reglas deterministas actúan si el LLM falla o llega tarde.

```mermaid
flowchart LR
    OBC["OBC<br/>decide siempre"]
    DET["Capa determinista<br/>números · informe · suelo"]
    AG["Agente LLM"]
    MCP["Servidor MCP<br/>guardia + 16 herramientas"]

    OBC -- "telemetría" --> DET
    DET -- "lo activa" --> AG
    AG <-->|MCP| MCP
    MCP -- "lee / pide" --> DET
    DET -- "informe y peticiones" --> OBC
```

## Por qué a bordo

Por el enlace de telemetría (TTC) bajan unos 25 KB por pase. En simulación, eso es el **60 %** de la telemetría que genera el satélite, o el **19 %** con una órbita heliosíncrona. Un fallo de 10 s entre pases desaparece al diezmar los datos para que quepan; a bordo está entero. Y dentro del pase la antena está ocupada con los usuarios, así que no se le puede preguntar nada a tierra.

## Qué hace el agente

| Cuándo | Qué hace |
|---|---|
| **Antes de cada pase** | Revisa las anomalías del registro completo, escribe un resumen para tierra, recomienda revisiones y pide bajar a resolución completa la ventana que tierra no podría reconstruir |
| **Durante el pase**, solo si la batería se acerca al límite | Decide cuándo pedir el cierre del pase o si subir el margen |

Dispone de 16 herramientas: 9 para leer (anomalías, telemetría, previsión de energía, procedimientos, respuestas del OBC…) y 7 para pedir o cambiar (cerrar el pase, avisar, priorizar la bajada, el resumen…). No puede mandar telecomandos, ordenar modos del OBC ni leer los mensajes de los usuarios.

## Resultados destacados

| | |
|---|---|
| **1 → 2 de 2** | Fallos que tierra detecta con sus propios datos cuando el agente prioriza qué baja |
| **522 / 546** | Llamadas rechazadas por la guardia a un cliente adversario, con 0 entradas en modo Seguro |
| **75 s frente a 180 s** | Tiempo antes del pase que necesita el agente en una Jetson Orin Nano y en la Raspberry Pi CM5 |
| **13 / 13 · 76** | Escenarios superados y tests automáticos |

Todavía no hay un LLM real en estos resultados: se ha usado `guion`, un sustituto escrito a mano con el mismo protocolo. Más detalle en [resultados](docs/resultados.md).

## Empezar

Requiere Python 3.11 o posterior y no tiene dependencias externas.

```bash
python -m unittest discover tests                    # 76 tests
python -m autonomia evaluar                          # 13 escenarios, solo la capa determinista
python -m autonomia evaluar --decisor agente         # con el agente (cliente guion, perfil CM5)
python -m autonomia simular --escenario escenarios/agente_activo.toml   # traza en salida/traza.jsonl
```

Con un LLM real, en una máquina con Ollama y un modelo que llame herramientas:

```bash
ollama pull qwen3:4b
python -m autonomia evaluar --decisor agente --llm ollama --hardware medido
```

Para probar las herramientas a mano desde Claude Desktop o Claude Code, el simulador se congela en un momento de un pase y se sirve por MCP:

```json
{ "mcpServers": { "estigia": {
    "command": "python3",
    "args": ["-m", "autonomia", "mcp", "--escenario", "escenarios/lcl_entre_pases.toml",
             "--pase", "1", "--momento", "informe", "--modo", "ACTIVA"],
    "cwd": "/ruta/al/repositorio" } } }
```

## Documentación

| Documento | Contenido |
|---|---|
| [La misión](docs/mision.md) | Estigia, el pase y por qué pensar a bordo |
| [Arquitectura](docs/arquitectura.md) | Capa determinista, agente, MCP, herramientas y seguridad |
| [Interfaz OBC ↔ carga útil](docs/icd.md) | Mensajes y tamaños propuestos a FSW |
| [Simulador](docs/simulador.md) | Qué se modela, escenarios, métricas y comandos |
| [Resultados](docs/resultados.md) | Lo medido, CM5 frente a Jetson y siguientes pasos |

## Estructura

```
autonomia/
├── servicio.py          servicio de autonomía de la carga útil (capa determinista + disparos)
├── analisis.py          detector de anomalías
├── energia.py           previsión de SoC
├── icd.py               mensajes OBC ↔ carga útil
├── agente/              agente LLM, servidor y cliente MCP, herramientas, guardia, clientes LLM
├── decisores/           reglas (respaldo) y decisor LLM de primera generación
├── sim/                 órbita, planta, OBC, CM5, chatbot y tierra
├── mision.py            lazo de simulación y métricas
└── __main__.py          línea de comandos
escenarios/              13 escenarios con sus criterios de éxito
tests/                   76 tests
config.toml              parámetros; los no medidos van marcados PROVISIONAL
```

## Estado

Prototipo en desarrollo del equipo de IA de Pluton UPV, curso 2026-27. Los valores físicos y los perfiles de hardware son provisionales hasta medirlos en banco. El código anterior, para un CubeSat 3U genérico, está en el tag `v0-generico-3u`.
