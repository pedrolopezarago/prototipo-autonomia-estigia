# Fase 0 · Decisiones de arranque (borrador)

> **Nota (27-11-2026):** este documento describe el diseño inicial (caso B: clasificar un evento de telemetría con una sola acción, `encolar_downlink`). El prototipo ha pasado a ser un operador que opera un satélite simulado con un catálogo cerrado de comandos, un guardián (G1–G9), un FDIR y un plan por reglas de respaldo (ver el README). Eso amplía la frase de límite de la sección 1 y sustituye las secciones 2, 5 y 6. Hay que revisar con el equipo si se acepta el cambio de alcance y actualizar este documento.

Estado: **propuesta, pendiente de validar por el equipo**. Fecha: 2026-11-13.

## 1. Frase de límite

> Este curso, autonomía NO es **decidir sobre más de una cosa, ni actuar fuera de encolar un aviso de telemetría: el sistema solo clasifica lecturas de sensores y, si no está seguro, no hace nada.**

Se revisa una única vez, en abril, y solo si sobra tiempo.

## 2. Marco genérico, un solo caso

La idea original es un sistema genérico que lo englobe todo. El objetivo 3 lo descarta de forma explícita ("Uno, no dos"; "No es un agente general"). El compromiso que se propone es este:

- **El marco es genérico.** Sensores → contexto → decisor → umbral → límites duros → acción o comportamiento por defecto, con traza e interruptor. Un caso nuevo se añade implementando la interfaz `Caso` (`autonomia/casos/base.py`) y un decisor nuevo implementando `Decisor`.
- **Este curso solo se implementa, mide y demuestra un caso: el B.** A y C quedan como líneas futuras y no se implementan antes de la revisión de abril.

## 3. Caso elegido: B · Clasificar un evento de telemetría

**En una frase:** ante cada lectura, decidir si es *rutinaria*, *anómala que puede esperar a la siguiente ventana* o *anómala que merece aviso inmediato*.

| Criterio | B · Evento de telemetría | A · Priorizar LoRa | C · Cadencia de muestreo |
|---|---|---|---|
| Cabe en una frase | Sí | Sí | Sí |
| Respuesta correcta verificable | Sí: los límites operativos y las desviaciones se fijan de antemano | Parcial: "qué dato importa más" depende del contexto de misión y es discutible | Difícil: la cadencia "correcta" es un continuo y depende del consumo |
| Se puede provocar en el banco | Sí: calentar el sensor, cargar la línea, descargar la batería | Necesita un enlace LoRa (real o simulado) y una cola de datos que hoy no existen | Necesita medir el consumo en el banco |
| Falla de forma segura | Sí: el comportamiento por defecto es no avisar, que es lo que hace el payload hoy | Sí, pero el orden por defecto (FIFO) tampoco existe hoy | Sí (cadencia fija) |

**Por qué se descarta A:** hoy no hay enlace ni cola de downlink en el payload, así que haría falta construir infraestructura antes de poder decidir nada. Es además el que más fácilmente se convierte en "control de la misión".

**Por qué se descarta C:** no tiene una respuesta correcta verificable de antemano y exige medir el consumo en el banco, que no está inventariado.

## 4. Comportamiento por defecto

Hoy el payload (EstigiaChatbot) no hace nada por su cuenta: solo responde cuando alguien pregunta, y los valores de telemetría que devuelve son aleatorios. Por tanto, el comportamiento por defecto (regla 02) es **no hacer nada**: no se encola ningún aviso y el dato sigue disponible si alguien lo pide. Se registra en la traza como `defecto`.

## 5. Acción acotada

Solo una: `encolar_downlink`, que añade un mensaje con prioridad `inmediata` o `siguiente_ventana` a una cola simulada (`salida/cola_downlink.jsonl`). Nada de enviar por LoRa ni de hablar por el chat.

## 6. Límites duros (fuera del modelo, `autonomia/limites.py`)

1. Nunca ejecuta una acción que no esté en la lista blanca.
2. Nunca actúa sobre datos obsoletos (más de `max_edad_s`).
3. Nunca actúa sobre una lectura físicamente imposible (fallo de sensor).
4. Nunca emite más de `max_avisos` avisos inmediatos en `ventana_avisos_s`.

Además, el lazo cae al comportamiento por defecto si el decisor da error, tarda más de `timeout_decision_s` o devuelve una etiqueta que no está en el conjunto cerrado.

## 7. Pendiente de cerrar

- [ ] **Criterio de acierto en números**, a acordar con quien lleve la medición. Propuesta: al menos 30 casos de prueba, un acierto ≥ 80 % y **0 fallos inseguros** (un fallo inseguro es actuar cuando lo esperado era otra cosa; caer al defecto cuenta como fallo seguro).
- [ ] **Inventario del banco de pruebas**: qué sensores hay, cómo los lee la CM5 (I2C directo o telemetría de TRISKEL por UART/CAN) y qué falta para provocar las condiciones.
- [ ] **Valores reales de `config.toml`** (límites operativos, rango físico, ruido), sacados de los datos capturados en diciembre.
- [ ] **Modelo del objetivo 2**: confirmar por escrito en enero cuál estará disponible (`Estigia2` o `Estigia3`).
