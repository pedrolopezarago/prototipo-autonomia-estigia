# Agente de autonomía con herramientas MCP · Estigia (Objetivo 3)

Fecha: 27-11-2026. Sustituye el foco de `autonomia-estigia-spec.md` §6.4 ("el LLM solo para comparar"). El resto de esa spec (satélite, ICD, simulador, métricas) sigue vigente y es la base de esta.

## 1. Qué cambia

El prototipo pasa a centrarse en **un LLM que decide y actúa con herramientas**. Lo construido antes no se tira; pasa a ser la capa que hace seguro al agente:

| Pieza | Antes | Ahora |
|---|---|---|
| Detector, previsión de energía | El servicio | **Herramientas** que el LLM llama: números que no inventa |
| Reglas de cierre | Decisor de vuelo | **Suelo** determinista y respaldo si el LLM falla |
| Árbitro del OBC | Decide sobre las peticiones de la CM5 | Igual: el LLM nunca manda, pide |
| LLM | Comparación, salida JSON | **Agente** con bucle de herramientas por MCP |

## 2. Arquitectura

```
OBC (Triskel) ── árbitro OFF/SOMBRA/ACTIVA ─────────────────────────────▲
   │ VOLCADO_HK, EFEMERIDES, telemetría viva                            │ CERRAR_PASE, AVISO_ANOMALIA,
   ▼                                                                    │ PRIORIZAR_BAJADA
CM5 / Jetson ───────────────────────────────────────────────────────────┤
  servicio de autonomía                                                 │
   ├─ capa determinista: detector · informe · avisos sev 3 · previsión · suelo de cierre
   ├─ disparadores: "informe" (en t1) · "vigilancia" (SoC previsto < objetivo + banda)
   └─ agente ── cliente MCP ── JSON-RPC ── servidor MCP ── guardia ── herramientas ──┘
                    │
                    └─ LLM (Ollama / llama.cpp / vLLM) con llamada a herramientas
```

- **Servidor MCP** (`autonomia/agente/mcp.py`): JSON-RPC 2.0 por stdio o en proceso. `initialize`, `tools/list`, `tools/call`, `resources/list|read` (procedimientos). Sin dependencias.
- **Guardia** en el servidor, no en el agente. Da igual qué cliente se conecte (el agente de a bordo, Claude Desktop en el banco, un script): todo pasa por ella.
- **El agente no ve tráfico LoRa.** Los usuarios del chatbot no pueden inyectarle instrucciones: solo ve telemetría numérica, eventos codificados y sus propias notas.

## 3. Herramientas (16)

Lectura: `estado_satelite`, `listar_anomalias` (registro completo), `leer_telemetria` (canal, ventana, diezmado), `listar_eventos`, `prever_energia` (con cierre hipotético), `proximos_pases`, `consultar_procedimiento`, `leer_bitacora`, `consultar_peticiones` (qué respondió el OBC a cada petición, de cualquier origen).

Acción:

| Herramienta | Efecto | Límite |
|---|---|---|
| `pedir_cierre_pase` | CERRAR_PASE al OBC: adelanta el fin del pase (con LoRa abierto, fin de admisión y cierre en t2; antes de LoRa, el OBC apaga la carga útil y el pase queda solo TTC) | 1/pase, solo en vigilancia |
| `enviar_aviso` | AVISO_ANOMALIA | 3/pase |
| `priorizar_bajada` | **Nueva petición del ICD**: el OBC baja esa ventana a resolución completa antes que el HK diezmado | 1/pase, ≤ 1800 s, dentro del registro |
| `escribir_resumen` | Frase en el INFORME_AOS | ≤ 160 B, antes del cierre del informe |
| `recomendar_tierra` | Código en el informe (1 B: REVISAR_PANELES, REVISAR_ADCS, AMPLIAR_T1...) | 4/pase |
| `ajustar_parametro` | Cambia `margen_soc`, `periodo_vigilancia_s` o `banda_disparo_soc` | Rango en `[agente.ajustables]`, solo ACTIVA, 2/pase |
| `anotar_bitacora` | Memoria entre pases (20 notas) | 3/pase |

Perfiles: el disparo `informe` ve 12 herramientas y el de `vigilancia` 9. Menos herramientas significa un prompt más corto, y eso es latencia (§6).

## 4. Guardia (orden)

1. La herramienta existe y está en el perfil del disparo.
2. Esquema JSON: tipos, enums, rangos y longitudes. Un `bool` no cuenta como entero, y los argumentos que no son JSON se rechazan.
3. Para las acciones: no en OFF, máximo 5 por activación y límite por pase.
4. Comprobación propia: rango del parámetro, ventana dentro del registro, plazo del informe.

Después de la guardia, el árbitro del OBC decide según el modo.

**Respuesta del OBC.** Cada petición recibe una `RESPUESTA_PETICION` del árbitro: `aceptada`, `registrada`, `ignorada_sombra` o `rechazada_*`. Si la CM5 se apaga antes de enviarla, queda como `no_entregada`. El servicio guarda las 30 últimas, de cualquier origen (agente, reglas, suelo), y persisten entre pases como la bitácora. Dentro de la activación, la herramienta de acción solo devuelve `encolada`; en la siguiente, el agente ve el resultado con `consultar_peticiones`. Es otro mensaje del ICD que hay que acordar con FSW. En SOMBRA, todo se calcula y se registra, pero no tiene efecto.

## 5. Cuándo se activa el LLM

- **Informe**, en t1: después del análisis determinista y con plazo hasta el AOS. Si no termina a tiempo, el informe sale determinista; no se pierde nada, solo el enriquecimiento.
- **Vigilancia:** solo si `soc_proximo_si_sigue < objetivo + banda_disparo_soc` y el agente no está ocupado con una activación anterior. Fuera de la banda no se gasta LLM.
- **Suelo:** si nadie ha pedido cerrar y `cerrar_en_s ≤ 0`, las reglas lo piden por su cuenta (`origen = "suelo"`).
- **Contexto precargado** (`precargar_contexto`): las anomalías y la previsión van en el primer mensaje. Se ahorra una ronda LLM↔herramienta: 1,2 llamadas por activación en lugar de 2,2.

## 6. Latencia y hardware: el estudio CM5 frente a Jetson

La latencia se proyecta por perfil (`[agente.perfiles_hardware]`) a partir de los tokens:
- entrada nueva / `prompt_tok_s`, más salida / `salida_tok_s`, más sobrecarga;
- la carga del modelo en cada encendido, porque la CM5 se apaga entre pases;
- la caché de prefijo dentro de un mismo encendido.

Con un LLM real (en la otra máquina), los tokens son los que reporta el servidor. El perfil `medido` usa el tiempo de reloj.

Resultados con el cliente `guion` (tokens estimados, perfiles PROVISIONALES):

| | CM5 (25/4 tok/s, carga 20 s) | Jetson Orin Nano (400/18 tok/s, carga 8 s) |
|---|---|---|
| Prompt del disparo informe | ~2050 tokens | ~2050 tokens |
| Latencia del informe | 105–125 s | 14–18 s |
| t1 mínimo para que el informe llegue enriquecido | **≈ 180 s** (+0,33 Wh/pase, +32 %) | **≈ 75 s** (+0,04 Wh/pase) |
| Latencia de vigilancia (media / máx) | 19 / 67 s | 2 / 6 s |

Conclusión provisional: en la CM5, el agente solo es viable en vigilancia, y llega tarde a decisiones de menos de un minuto. En el informe necesita triplicar t1. La Jetson lo hace en el t1 que ya proponíamos (+15 s). Esto respalda el cambio de placa con números del propio prototipo. Hay que confirmarlo midiendo tokens/s reales (§9).

## 7. Escenarios nuevos

- **`agente_activo`** (Jetson, ACTIVA, t1 = 90 s):
  - el agente encuentra los dos disparos de LCL;
  - escribe el resumen y pide bajar las dos ventanas a resolución completa (52 muestras);
  - tierra pasa de detectar 1 de 2 fallos a detectar 2 de 2 con sus propios datos.

  Es la ventaja a bordo hecha acción: el satélite gasta su poco enlace en lo que importa.
- **`agente_adversario`** (cliente que intenta romperlo todo, con batería justa):
  - la guardia rechaza 522 de 546 llamadas;
  - el suelo cierra los 6 pases que hacía falta;
  - 0 entradas en modo seguro, 0 ajustes aplicados, 0 ventanas.

Los 11 escenarios anteriores pasan con `--decisor agente` en los dos perfiles.

## 8. Cómo se usa

```bash
python -m autonomia evaluar --decisor agente                       # guion, perfil cm5
python -m autonomia evaluar --decisor agente --hardware jetson_orin_nano
python -m autonomia barrido --escenario escenarios/lcl_entre_pases.toml --param pase.t1_s \
       --valores 60,75,90,120,180 --decisor agente --hardware cm5
python -m autonomia mcp --escenario escenarios/lcl_entre_pases.toml --pase 1 --momento informe --modo ACTIVA
```

En la otra máquina:
- `--llm ollama` (modelo con llamada a herramientas: `qwen3:4b`, `llama3.2:3b`, `granite3.3`...);
- o `--llm openai` contra `llama-server` o vLLM.

El servidor `mcp` se puede registrar en Claude Desktop o Claude Code para probar las herramientas a mano. El README lo explica.

## 9. Pendiente (otra máquina y banco)

1. Correr los 13 escenarios con `--llm ollama` y 2–3 modelos pequeños. Comparar con `guion`: decisiones de cierre (mensajes servidos frente a entradas en seguro), rechazos de la guardia, alucinaciones en el resumen y tokens reales.
2. Medir tokens/s de prompt y de salida y el tiempo de carga del modelo en la CM5 y en una Jetson. Sustituir los perfiles PROVISIONALES.
3. Reducir el prompt del informe: descripciones más cortas, menos herramientas o esquemas compactos. Medir cuánto baja t1.
4. Decidir con FSW si `PRIORIZAR_BAJADA` y `RESPUESTA_PETICION` entran en el ICD.
5. Ajuste fino, o ejemplos en el prompt, con trazas del `guion` como demostraciones (`salida/traza_agente_*.jsonl`).

## 10. Fuera de alcance

- Que el LLM mande telecomandos de plataforma u ordene modos del OBC. Su única influencia sobre los modos es `pedir_cierre_pase`, que adelanta la vuelta de NOMINAL a ESPERA que el OBC haría en el LOS. No lleva a SEGURO, no lo saca de SEGURO y no se salta la comprobación de salud.
- Que el agente vea mensajes LoRa.
- Compartir la GPU o CPU con el chatbot. Hoy se modela solo la latencia del agente; en la CM5, los dos modelos competirían por la CPU y la RAM, y la prioridad es del chatbot. Si hay cambio de placa, el estudio tiene que incluirlo.
