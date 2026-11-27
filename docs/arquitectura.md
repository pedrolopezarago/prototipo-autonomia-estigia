# Arquitectura del servicio de autonomía

El servicio de autonomía es un proceso de la carga útil, aparte del chatbot. Tiene dos capas:

- **El agente:** un LLM que decide con herramientas servidas por MCP.
- **La capa determinista:** calcula los números que usa el agente, valida lo que pide y actúa por su cuenta si el agente falla o llega tarde.

El agente nunca manda. Todo lo que hace es una petición que el OBC acepta, ignora o rechaza.

```mermaid
flowchart LR
    subgraph OBC["OBC · Triskel"]
        ARB["Árbitro de peticiones<br/>OFF · SOMBRA · ACTIVA"]
    end
    subgraph CU["Carga útil · CM5 / Jetson"]
        DET["Capa determinista<br/>detector · informe · previsión · suelo"]
        AG["Agente LLM"]
        subgraph SRV["Servidor MCP"]
            G["Guardia"]
            L["9 herramientas de lectura"]
            A["7 herramientas de acción"]
        end
        CB["Chatbot<br/>(independiente)"]
    end
    EXT["Claude Desktop<br/>u otro cliente MCP"]
    T["Tierra · ETSIT"]
    U["Usuarios LoRa"]

    OBC -- "VOLCADO_HK, efemérides" --> DET
    DET -- "disparo" --> AG
    AG <-->|"MCP · JSON-RPC"| G
    EXT -. "misma guardia" .-> G
    G --> L
    G --> A
    L -- "lee" --> DET
    A -- "peticiones" --> DET
    DET -- "INFORME_AOS, peticiones" --> ARB
    ARB -- "RESPUESTA_PETICION" --> DET
    OBC <-->|TTC| T
    CB <-.->|LoRa| U
```

## La capa determinista

Es código sin LLM, verificable, y es lo que garantiza la seguridad:

- **Detector de anomalías** (`analisis.py`) sobre el registro completo. Busca tres tipos:
  - límites fijos: SoC bajo, temperatura de batería, disparos de LCL;
  - desvíos respecto al modelo: generación baja en iluminación, calentador trabajando de más en eclipse;
  - eventos entre pases: reinicios del OBC, entradas en modo Seguro, watchdog, cortes de alimentación.
- **Informe del AOS** estructurado, de menos de 400 B, y un aviso automático por cada anomalía de severidad alta.
- **Previsión de energía** (`energia.py`): el SoC con el que se llegará al próximo pase si se sigue o si se cierra ya, y el último instante útil para cerrar.
- **Suelo de cierre:** si llega ese último instante y nadie ha pedido cerrar el pase, lo pide esta capa.
- **Cola de peticiones:** las peticiones del agente salen hacia el OBC con el retraso que el LLM ha tardado en pensar. El servicio guarda la respuesta del OBC a cada una.

## Cuándo se activa el agente

| Disparo | Cuándo | Qué hace |
|---|---|---|
| `informe` | En t1, tras el análisis determinista. Plazo: el AOS | Resume para tierra, recomienda revisiones, avisa y elige qué ventana del registro bajar a resolución completa |
| `vigilancia` | Durante el pase, solo si el SoC previsto para el próximo pase cae a menos de 5 puntos del objetivo | Decide cuándo pedir el cierre del pase o si subir el margen |

Fuera de esos dos momentos no se llama al LLM. Si el agente no termina el informe a tiempo, el informe sale igualmente con lo determinista.

## El bucle del agente

1. Pide la lista de herramientas del perfil del disparo con `tools/list`.
2. Manda al LLM el prompt de sistema, la situación y las herramientas. Por defecto, la situación lleva ya las anomalías o la previsión, para ahorrar una ronda.
3. Ejecuta por MCP (`tools/call`) cada herramienta que pida el LLM y le devuelve el resultado.
4. Termina cuando el LLM responde sin pedir herramientas, cuando agota las rondas (4) o cuando vence el plazo.

```mermaid
sequenceDiagram
    participant S as Capa determinista
    participant A as Agente LLM
    participant M as Servidor MCP + guardia
    participant O as OBC
    S->>A: disparo "vigilancia" + previsión
    A->>M: tools/list
    M-->>A: 9 herramientas con su esquema
    A->>M: tools/call pedir_cierre_pase {motivo}
    M->>M: guardia: perfil, esquema, presupuesto
    M->>S: petición CERRAR_PASE
    M-->>A: "encolada: el OBC decide"
    S->>O: CERRAR_PASE (con el retraso del LLM)
    O-->>S: RESPUESTA_PETICION: aceptada
    Note over A,S: En la siguiente activación, consultar_peticiones devuelve "aceptada"
```

## Herramientas

Las herramientas de lectura devuelven números calculados por la capa determinista, así que el LLM no tiene que inventarlos.

| Lectura | Qué devuelve |
|---|---|
| `estado_satelite` | Modo del OBC, fase del pase, SoC, potencias, temperatura y tiempos hasta AOS o fin de pase |
| `listar_anomalias` | Lo que encontró el detector en el registro completo |
| `leer_telemetria` | Un canal en una ventana: mínimo, máximo, media y puntos diezmados |
| `listar_eventos` | Reinicios, entradas en modo Seguro, watchdog y cortes |
| `prever_energia` | SoC previsto en el próximo pase y último instante útil para cerrar. Admite un cierre hipotético |
| `proximos_pases` | Pases útiles siguientes y fracción de eclipse |
| `consultar_procedimiento` | Reglas de vuelo y procedimientos (`agente/procedimientos.md`) |
| `leer_bitacora` | Notas propias de activaciones anteriores |
| `consultar_peticiones` | Qué respondió el OBC a las últimas peticiones |

| Acción | Efecto | Límite |
|---|---|---|
| `pedir_cierre_pase` | Adelanta el fin del pase: con LoRa abierto, deja de admitir mensajes y cierra en t2; antes de LoRa, el OBC apaga la carga útil | 1 por pase |
| `enviar_aviso` | Aviso de anomalía al OBC | 3 por pase |
| `priorizar_bajada` | Esa ventana del registro baja a tierra a resolución completa antes que el resto | 1 por pase, máximo 1800 s |
| `escribir_resumen` | Frase para tierra en el informe | 160 caracteres, antes del AOS |
| `recomendar_tierra` | Código de recomendación en el informe | 4 por pase |
| `ajustar_parametro` | `margen_soc`, `periodo_vigilancia_s` o `banda_disparo_soc`, dentro de su rango | 2 por pase, solo en ACTIVA |
| `anotar_bitacora` | Nota para las siguientes activaciones | 3 por pase |

Cada disparo ve solo su perfil: `informe` ve 12 herramientas y `vigilancia`, 9. Menos herramientas significa un prompt más corto y menos latencia.

## Seguridad: tres frenos

1. **Guardia**, dentro del servidor MCP. Comprueba cada llamada antes de ejecutarla:
   - que la herramienta exista y esté en el perfil del disparo;
   - que los argumentos cumplan el esquema JSON;
   - que no se pase de 5 acciones por activación ni del límite por pase;
   - los rangos, las ventanas y los plazos de cada herramienta.

   Como vive en el servidor, se aplica a cualquier cliente que se conecte.
2. **Árbitro del OBC.** Decide siempre según el modo de autonomía:
   - `OFF` rechaza todo;
   - `SOMBRA` registra e ignora (así empieza en vuelo);
   - `ACTIVA` aplica.

   Tierra cambia el modo con el telecomando `AUTONOMIA_MODO`.
3. **Suelo determinista.** Si nadie pide cerrar el pase a tiempo, lo piden las reglas.

**Lo que el agente no puede hacer:**
- Mandar telecomandos de plataforma ni ordenar modos del OBC. Su única influencia sobre los modos es `pedir_cierre_pase`, que adelanta la vuelta de Nominal a Espera que el OBC haría de todos modos en el LOS. No puede llevar el satélite a Seguro ni sacarlo de Seguro.
- Tocar el EPS, el ADCS, el TTC ni el conmutador de RF.
- Cambiar parámetros que no estén en su lista, ni salirse de los rangos.
- Ver los mensajes LoRa: ningún usuario puede colarle instrucciones.

Para el banco hay además un interruptor local: el fichero `autonomia.off` o la variable `ESTIGIA_AUTONOMIA=off`.

## Convivencia con el chatbot

El chatbot es otro proceso, no se modifica y tiene prioridad. Si cae uno, el otro sigue funcionando. El informe se prepara en t1, antes de abrir LoRa. Durante la fase LoRa, el agente solo se activa cuando la energía lo requiere.

## Clientes de LLM y hardware

El agente funciona con cualquier LLM que sepa llamar herramientas:

| Cliente | Para qué |
|---|---|
| `ollama` | Ollama, con `qwen3:4b` por defecto. El modelo del chatbot no sirve porque no llama herramientas |
| `openai` | Cualquier API compatible con OpenAI: `llama-server` de llama.cpp, vLLM… |
| `guion` | **No es un LLM.** Política escrita a mano que habla el mismo protocolo. Sirve para probar todo sin modelo |
| `adversario` | Intenta todo lo que la guardia debe parar |

La latencia se proyecta con un perfil de hardware (`[agente.perfiles_hardware]` en `config.toml`). Cada perfil da los tokens/s de lectura del prompt y de respuesta, el tiempo de carga del modelo y si conserva caché entre activaciones. Con un LLM real se usan los tokens que este reporta, así que se puede ejecutar en un portátil y proyectar a la CM5 o a una Jetson. El perfil `medido` usa el tiempo real.
