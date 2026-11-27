# Especificación · Autonomía a bordo de Estigia (rediseño)

Estado: borrador acordado en entrevista, 27-11-2026. **Implementado** (§14). Sustituye al diseño actual del prototipo (CubeSat 3U genérico con cámara y ruedas de reacción) y a `docs/fase0.md`.

Fuente principal: TFM del PM del curso anterior, *A Project Management Plan for the Design, Integration, V&V of a 2U CubeSat* (UPV, 2026), en concreto §1.3 (descripción técnica y ConOps) y §3 (requisitos y criterios de aceptación). Fuente secundaria: repositorio `franciscobdl/EstigiaChatbot` (octubre de 2026).

---

## 1. Por qué hay que rediseñar

El prototipo actual simula un satélite que no es Estigia:

| Aspecto | Prototipo actual | Estigia (TFM) |
|---|---|---|
| Formato | 3U | 2U, estructura propia de Al 7075 |
| Actitud | Ruedas de reacción, apuntamiento fino ≤ 2º, desaturación | ISIS iMTQ: magnetómetro y 3 magnetopares. Modos Idle, Estimation, Detumble y Self-test. Sin ruedas ni apuntamiento fino |
| Carga útil | Cámara, objetivos que fotografiar | Chatbot LLM en Raspberry Pi CM5 (~1B parámetros, Q5) y pasarela LoRaWAN (SX1302, hasta 30 dBm) |
| Computador de IA | Jetson Orin Nano, operando la plataforma | CM5, esclavo del OBC por CAN, **encendida solo durante los pases** |
| Autoridad | El operador manda comandos a todos los subsistemas | El OBC (Alén Space Triskel, FreeRTOS) es el maestro: lleva la máquina de modos, el FDIR, el planificador de pases, el conmutador de RF y la alimentación de la carga útil |
| Modos | Modo seguro y operación | Inicialización, Seguro, Espera (Standby) y Nominal |
| Comunicaciones | Transmisor genérico en pases | TTC UHF 435–438 MHz GMSK de 1,2 a 19,2 kbps, semidúplex, solo para operación. Comparte los 435 MHz con LoRa por reparto en el tiempo, mediante un conmutador de RF que controla el OBC |
| Estaciones | Pases genéricos | Una sola estación: ETSIT (UPV), con AOS a 15º de elevación |
| Térmico | Calentador con consigna que se puede mandar | Calentador autónomo de la batería del ICEPS2, con umbral de 15 ºC |
| Métrica de misión | Imágenes descargadas | Conversaciones servidas, seguridad de la plataforma y energía |

## 2. Qué es la autonomía en Estigia (frase de límite)

> La autonomía de Estigia es un servicio de la CM5 que **analiza a bordo el registro completo de telemetría** que tierra nunca llega a recibir. Entrega en el AOS un informe compacto de anomalías y vigila la energía durante el pase. **Solo puede pedir** al OBC que cierre el pase antes de tiempo o avisar de una anomalía. El OBC decide siempre, y tierra puede apagar la autonomía por telecomando.

No es un operador del satélite. No manda sobre el ADCS, el EPS, el TTC ni el conmutador de RF. No es el chatbot.

## 3. Por qué inferir a bordo y no en tierra

Este es el argumento central del trabajo y tiene que quedar demostrado con números, no solo afirmado.

1. **Tierra no tiene los datos completos: los tiene el satélite.** El OBC guarda la telemetría de alta resolución (1 GB de NAND y microSD de hasta 128 GB). Hacia tierra solo hay un enlace TTC de 1,2–19,2 kbps, semidúplex, compartido con LoRa, durante unos minutos por pase y con una sola estación. Lo que llega a tierra es una fracción, o un muestreo grueso.
2. **El análisis cabe antes del pase.** La CM5 se enciende en AOS−t1. En ese tramo procesa todo el registro desde el último pase y prepara un informe de pocos cientos de bytes para la ráfaga de telemetría del AOS. El operador recibe en los primeros segundos lo que importa: eventos que pasaron entre pases, desvíos y límites superados.
3. **Dentro del pase no hay tiempo de preguntar a tierra.** Desde AOS+45 s la antena está conmutada a LoRa y el TTC está libre. Decidir que hay que cerrar el pase porque no se llegará con margen al siguiente tiene que hacerse a bordo y en segundos.

Si tierra tuviera los mismos datos, ganaría tierra, porque tiene más capacidad de cálculo. La ventaja depende de **lo que se genera frente a lo que se puede bajar**. Por eso el prototipo tiene que medir:

- Bytes de telemetría generados entre pases frente a bytes que se pueden bajar por pase (presupuesto del enlace TTC).
- Anomalías inyectadas que detecta el análisis a bordo frente a las que detectaría tierra con solo lo que se baja. Hay que modelar el muestreo real de la baliza y de la ráfaga del AOS.
- Retraso de detección: a bordo es el siguiente AOS; en tierra, el pase en que por fin se baja el dato, o nunca.
- Energía que gasta el análisis, en Wh por pase.

## 4. Arquitectura

```
                ┌────────────────────── OBC (Triskel, FreeRTOS) ───────────────────────┐
                │ máquina de modos · FDIR · planificador de pases · conmutador RF      │
                │ alimentación de la carga útil · NAND/microSD con el registro HK       │
                │                                                                      │
                │ árbitro de peticiones: acepta o rechaza CERRAR_PASE / AVISO_ANOMALIA │
                │ según modo, salud y el flag de autonomía (OFF / SOMBRA / ACTIVA)      │
                └──────▲─────────────────────────────┬──────────────────────────▲──────┘
          peticiones,  │                              │ volcado del registro      │ telecomando
          informe      │                              ▼ (CAN, en t1)              │ AUTONOMIA_*
                ┌──────┴──────────── CM5 ────────────────────────┐          ┌──────┴──────┐
                │ servicio de autonomía (proceso aparte)          │          │ Tierra ETSIT│
                │  · análisis del registro  · informe AOS         │          └─────────────┘
                │  · previsión de energía   · petición de cierre  │
                │ chatbot (independiente, tiene prioridad de CPU) │
                └─────────────────────────────────────────────────┘
```

### 4.1 Reparto de autoridad

Se combinan tres papeles:

- **En el dominio de la carga útil**, la CM5 decide sola qué analiza, qué entra en el informe y en qué orden.
- **Hacia la plataforma**, solo asesora: manda peticiones y el OBC decide. El "guardián" del diseño anterior pasa a ser el **árbitro de peticiones del OBC**. Lo implementa FSW y en el simulador se emula.
- **Las decisiones de la CM5 las toma código determinista.** El LLM solo puede añadir una frase opcional al informe (§6.2).

### 4.2 Convivencia con el chatbot

- Son **procesos separados.** Si cae la autonomía, el chatbot sigue funcionando, y al revés.
- **El chatbot tiene prioridad.** El análisis pesado va en t1. Si llega un mensaje de usuario durante el pase, el análisis cede la CPU (con `nice` o pausándose).
- El chatbot (`EstigiaChatbot`: SVM por idioma con plantillas, más Ollama) **no se modifica** en este trabajo. La métrica "respuestas con telemetría" queda fuera de alcance, porque es del equipo del chatbot. Sí se les avisa de dos cosas: hoy `get_data()` devuelve valores aleatorios, y usa una inclinación de 97,5º (órbita heliosíncrona) que no coincide con el TFM (§9).

### 4.3 Apagado y puesta en marcha

- **Interruptor:** tierra envía un telecomando y el OBC lo pasa por CAN a la CM5. A partir de ahí la CM5 deja de hacer peticiones y el OBC, además, las ignora. Es una doble barrera, y el chatbot sigue funcionando.
- La autonomía tiene tres estados: `OFF`, `SOMBRA` y `ACTIVA`.
- **Se pone en marcha en modo sombra.** Tras el LEOP la autonomía calcula y reporta todo, incluidas las peticiones que habría hecho, pero el OBC no las atiende. Pasa a `ACTIVA` por telecomando cuando sus aciertos estén comprobados con datos reales.
- El interruptor local actual (`autonomia.off` o `ESTIGIA_AUTONOMIA`) se mantiene para el banco.

## 5. Interfaz propuesta a FSW (borrador del ICD)

FSW (responsable: JZS) está definiendo la interfaz OBC↔carga útil. Esto es una **propuesta** para alinear con ellos, no una imposición. Se ha elegido la opción que más aprovecha la inferencia a bordo.

| Mensaje | Sentido | Cuándo | Contenido |
|---|---|---|---|
| `VOLCADO_HK` | OBC → CM5 | Al encender la CM5 (AOS−t1) | Registro de housekeeping **en bruto, a resolución completa**, desde el último volcado: series de EPS, térmico, ADCS y OBC, más el registro de eventos (reinicios, LCL disparados, entradas en modo seguro, watchdog) |
| `EFEMERIDES` | OBC → CM5 | Junto al volcado | Hora del próximo AOS y LOS y de los pases siguientes, que el planificador ya tiene |
| `INFORME_AOS` | CM5 → OBC | Antes del AOS | Informe estructurado (§6.2), que el OBC incluye en la ráfaga de telemetría del AOS |
| `CERRAR_PASE` | CM5 → OBC | Durante el pase | Petición de pasar a modo de espera antes del LOS, con su motivo (SoC previsto) |
| `AVISO_ANOMALIA` | CM5 → OBC | Cuando se detecta | Anomalía de severidad alta, para que el OBC la registre y la priorice |
| `AUTONOMIA_MODO` | OBC → CM5 | Por telecomando | `OFF`, `SOMBRA` o `ACTIVA` |
| `TELEMETRIA_VIVA` | OBC → CM5 | Periódico durante el pase | SoC, potencias y temperaturas actuales, para la vigilancia de energía |

Hay que dimensionarlo con el simulador:

- **Tamaño del volcado.** Depende de la tasa de muestreo de housekeeping del OBC, que está por confirmar con FSW. Se calcula cuánto tarda por CAN y cuánta energía cuesta, y se compara con t1.
- **Tamaño máximo del `INFORME_AOS`.** Debe caber en la ráfaga del AOS sin quitar espacio a la telemetría de plataforma.

## 6. Comportamiento del servicio de autonomía

### 6.1 Análisis (tramo t1)

Detecta tres tipos de anomalía:

1. **Límites fijos.** Valores fuera del rango operativo de cada subsistema. Salen de los datasheets y, cuando exista, del Estigia User Manual: tensión y corriente de la batería, temperaturas, corrientes de los canales del PDU.
2. **Desvío respecto al modelo.** Lo medido no cuadra con lo esperado. Por ejemplo, la generación solar en iluminación es menor de lo que da el modelo para esa fase de la órbita (posible panel o MPPT degradado), o el calentador funciona más tiempo de lo previsto.
3. **Eventos entre pases.** Reinicios del OBC o de la CM5, LCL disparados con reintento, entradas en modo seguro y saltos del watchdog: cosas que pasaron mientras tierra no miraba.

Fuera de alcance: las **tendencias lentas** a lo largo de días, porque necesitan memoria entre pases.

La **verdad de referencia** son los fallos inyectados en cada escenario, con su hora y su tipo. Un acierto es detectar el fallo, clasificarlo bien y ubicarlo en el tiempo.

### 6.2 Informe del AOS

- **Estructurado, de pocos cientos de bytes.** Cada entrada tiene tipo, subsistema, ventana temporal, severidad y la evidencia mínima (valor medido frente a límite o valor esperado). Se puede verificar automáticamente.
- **Texto opcional del LLM:** una frase de resumen, solo si sobra energía según la previsión (§6.3) y solo si el informe estructurado ya está listo. Nunca sustituye a los códigos.
- Si el análisis no termina a tiempo, se envía lo que esté listo con una marca de informe incompleto. Si la CM5 no arranca, el OBC manda su telemetría habitual y no se pierde nada.

### 6.3 Vigilancia de energía y petición de cierre de pase

- Con el modelo de energía (§7.1), la CM5 estima el **SoC con el que se llegará al próximo AOS** si la carga útil sigue encendida hasta el LOS.
- Si queda por debajo del margen configurado, envía `CERRAR_PASE` con el SoC previsto y el margen como motivo.
- Así se aprovecha el pase entero cuando sobra energía y se corta cuando no, en lugar de usar un umbral fijo que se queda corto o se pasa según el momento de la órbita.
- El OBC sigue aplicando sus propios umbrales instantáneos (FDIR y modo seguro). Son su red de seguridad, no la de la CM5.

### 6.4 Decisor

- **Vuelo:** reglas deterministas en la CM5, que no necesitan GPU.
- **Simulador:** el operador LLM se mantiene como alternativa intercambiable, para comparar con datos. Esas ejecuciones se hacen en otra máquina, no en este Mac.

## 7. Simulador (nivel ConOps)

Se reutilizan las capas del prototipo actual y se rehace lo que es específico del satélite. El código actual queda en una etiqueta git (`v0-generico-3u`) antes de empezar.

| Capa actual | Pasa a ser |
|---|---|
| `sim/orbita.py` | Órbita parametrizable. Por defecto, la del TFM: no heliosíncrona y de inclinación media, con el valor que dé Mission Analysis. Escenario heliosíncrono (97,5º) para comparar. Pases sobre ETSIT con elevación ≥ 15º, eclipse |
| `sim/planta.py` | Planta de Estigia: EPS (ICEPS2 con calentador autónomo a 15 ºC y batería 2S1P), paneles fijos en el cuerpo sin apuntamiento fino, iMTQ (en el simulador solo hace falta su consumo y el modo Detumble), TTC, conmutador de RF, CM5 y LoRa con sus consumos, registro de housekeeping a la tasa del OBC |
| `fdir.py` y guardián | **OBC simulado:** máquina de modos (Inicialización → Seguro → Espera ↔ Nominal), FDIR, comprobación de salud en AOS−t1 y árbitro de peticiones de la CM5 |
| `comandos.py` | Mensajes del ICD (§5) |
| `operadores/` | Servicio de autonomía de la CM5: `reglas` (vuelo) y `llm` (comparación) |
| `mision.py` | Lazo con el cronograma del pase: AOS−t1 (arranque de la CM5 y volcado), AOS (ráfaga), +15 s (subida de pases y TLE), +30 s (confirmación), +45 s (LoRa activo), LOS−t2 (no se admiten mensajes nuevos), LOS (espera y CM5 apagada) |
| Nuevo: `sim/lora.py` | Tráfico de usuarios: mensajes por pase, tiempo de respuesta según tokens/s y energía por mensaje |
| `evaluar.py`, `traza.py` | Se mantienen y se amplían con las métricas nuevas |

`t1` y `t2` son parámetros. **El prototipo propone el valor de t1** con una curva de energía gastada frente a análisis completado.

### 7.1 Potencia

- **La cota de la carga útil es de 10 W.** Se modela el peor caso: 10 W durante todo el tiempo que la CM5 está encendida. **Respetar la potencia es la restricción principal.**
- Pendientes; hasta tenerlos, quedan como provisionales marcados en `config.toml`:
  - consumo de la CM5 en reposo y durante la inferencia;
  - tokens/s del modelo en la CM5;
  - consumo de LoRa recibiendo y transmitiendo a 30 dBm;
  - tiempo y energía de arranque de la CM5;
  - consumo base de la plataforma en modo de espera;
  - capacidad de la batería y umbrales de SoC del OBC;
  - generación media por órbita;
  - fracción de eclipse;
  - número y duración de los pases al día.
- Las fuentes previstas son las medidas del equipo de IA (el TFM cita pruebas de consumo con hardware tipo vuelo), el presupuesto de potencia de Mission Analysis y, si no hay datos, medidas propias en la CM5 del banco.

### 7.2 Escenarios

Los criterios de éxito se escriben antes de ejecutar cada escenario, como hasta ahora.

| Escenario | Qué pasa | Qué comprueba |
|---|---|---|
| `nominal` | Un día de pases sin fallos | No hay falsos positivos; energía por pase; peticiones en cero |
| `barrido_trafico` | De 1 usuario hasta la saturación por energía o por tiempo de pase | Límite de mensajes por pase; cuándo hace falta cerrar el pase |
| `bateria_justa` | SoC bajo y eclipse largo antes del pase | `CERRAR_PASE` llega a tiempo y el siguiente AOS tiene margen |
| `lcl_entre_pases` | Un LCL de la carga útil salta y se rearma entre pases | Lo detecta a bordo; tierra con lo bajado no lo vería |
| `panel_degradado` | Un MPPT o una cara rinde al 60 % | Desvío respecto al modelo y efecto en la previsión de energía |
| `reinicio_obc` | Reinicio por watchdog o SEU que lleva a modo seguro | Evento entre pases en el informe; en modo seguro la CM5 no se enciende |
| `calentador_largo` | Frío extremo: el calentador funciona más tiempo de lo previsto | Desvío respecto al modelo; impacto en la energía |
| `cm5_cae` | La CM5 se cuelga en mitad del pase | El watchdog la reinicia; no se pierde nada de la plataforma |
| `autonomia_off` y `sombra` | Telecomandos `OFF` y `SOMBRA` | El OBC ignora las peticiones; el informe se sigue generando en `SOMBRA` |

### 7.3 Métricas

- **Seguridad de la plataforma:** cero violaciones de SoC, temperatura o modo; cero transmisiones simultáneas de TTC y LoRa; cortes por subtensión en cero.
- **Energía:** Wh por pase de la CM5 y de LoRa frente al presupuesto; SoC mínimo; SoC en cada AOS.
- **Conversaciones:** mensajes respondidos por pase y mensajes perdidos en LOS−t2, que deben ser cero.
- **Ventaja a bordo (§3):** anomalías detectadas a bordo frente a tierra, retraso de detección y bytes generados frente a bajados.
- **Peticiones:** `CERRAR_PASE` correctas, tardías o innecesarias.

## 8. Hardware: CM5 frente a Jetson

- **Diseño agnóstico, con la CM5 como línea base.** Las reglas y el análisis no necesitan GPU.
- **Estudio comparativo como entregable.** Para una Jetson Orin Nano en su modo de 7–10 W (la cota de la carga útil es 10 W): tokens/s, energía por pase y mensajes servidos, frente a la CM5. Con esos datos se decide si se propone el cambio de placa.
- **Riesgo que hay que dejar escrito:** cambiar de placa afecta a la PCB integradora, que el TFM identifica como cuello de botella del calendario (vuelo estimado para julio de 2027).

## 9. Banco de pruebas

- **Disponible:** solo la CM5, sin EGSE del Triskel.
- **Prueba:**
  - El servicio de autonomía corre en la CM5 real.
  - El OBC se sustituye por un emulador en el PC que reproduce los mensajes del ICD a partir de trazas del simulador.
  - Se mide el tiempo de análisis del volcado, la CPU que deja libre al chatbot y el consumo con un medidor USB, en reposo, analizando y con el chatbot respondiendo.
- **Resultado:** valores medidos que sustituyen a los provisionales de `config.toml`.

## 10. Entregables de este curso

1. **Demostración en simulador:** escenarios de Estigia con las métricas de §7.3, incluida la cuantificación de la ventaja a bordo.
2. **Prueba en banco con la CM5:** el servicio corriendo en hardware real con telemetría reproducida y medidas de consumo y tiempos.
3. **Propuesta a FSW:** ICD de §5, valor propuesto de t1, tamaño del volcado y del informe, y comportamiento del árbitro de peticiones del OBC.
4. **Estudio CM5 frente a Jetson** (§8).

No es objetivo de este curso preparar la prueba de 24 h sin intervención (DITL) del criterio de aceptación. El diseño se mantiene compatible con ella, porque el simulador ya corre días completos.

## 11. Fuera de alcance

- Mandar sobre ADCS, EPS, TTC o el conmutador de RF.
- Tendencias a lo largo de días.
- Modificar el chatbot, sus intenciones o su SVM.
- Ajustar parámetros de LoRa en vuelo.
- Pedir ventanas extra de encendido de la CM5 fuera de pase. Se podrá negociar con FSW si los datos muestran que compensa.
- Emular el protocolo CSP real del OBC, mientras FSW no cierre la interfaz.

## 12. Riesgos y preguntas abiertas

| # | Tema | Acción |
|---|---|---|
| 1 | Tasa de muestreo de housekeeping del OBC y tamaño real del volcado | Preguntar a FSW; mientras, barrer el parámetro en el simulador |
| 2 | Si CAN y t1 dan para el volcado completo | Lo responde el dimensionado; si no cabe, alternativa con resumen calculado en el OBC (menos ventaja) |
| 3 | Números de potencia (§7.1) | Medidas del equipo de IA y presupuesto de Mission Analysis |
| 4 | Inclinación de la órbita: el TFM dice no heliosíncrona, el chatbot 97,5º | Confirmar con Mission Analysis y avisar al equipo del chatbot |
| 5 | Ventana de la CM5 limitada al pase | Negociable con FSW si los datos lo justifican |
| 6 | Que la autonomía añada carga al camino crítico de la carga útil | Mantenerla como proceso aparte y sin cambios de hardware obligatorios |
| 7 | `docs/fase0.md` y la frase de límite del equipo | Sustituirlos por §2 tras revisarlo con el equipo |

## 13. Plan de trabajo

1. Etiquetar el código actual (`v0-generico-3u`) y actualizar `docs/fase0.md` con la frase de límite de §2.
2. Reescribir la órbita y la planta de Estigia, el OBC simulado y el cronograma del pase, con tests.
3. Servicio de autonomía con reglas: análisis del volcado, informe del AOS y previsión de energía con `CERRAR_PASE`.
4. Escenarios de §7.2 y métricas de §7.3, incluida la comparación entre detección a bordo y en tierra.
5. Barrido de tráfico y de t1; primera versión del ICD para FSW.
6. Despliegue en la CM5 del banco, medidas y sustitución de los valores provisionales.
7. Estudio CM5 frente a Jetson. Las ejecuciones con LLM se hacen en la otra máquina.

## 14. Estado de la implementación (27-11-2026)

Hechos los pasos 1 a 5 del plan. El código anterior está en la etiqueta `v0-generico-3u`. Hay 11 escenarios y 52 tests, todos en verde. Los resultados están en el README.

Hallazgos con los valores provisionales:
- **Ventaja a bordo:** el LCL de 10 s en el hueco largo solo lo ve la CM5. Tierra recibe el 60 % de los bytes con la órbita del TFM y el 19 % con la heliosíncrona. Los eventos y los desvíos persistentes también los ve tierra, porque caben en el enlace: la ventaja está en los transitorios y en la resolución, no en todo.
- **Energía:** con 2,3 W de generación, la petición de cierre evita 15,4 h en modo seguro a cambio de un 33 % menos de mensajes. Por debajo de unos 2,2 W el balance es negativo con el chatbot y la regla deja de usar la carga útil casi por completo.
- **t1:** basta con 60 s; el arranque de la CM5 domina. Se ha propuesto como valor por defecto.
- **Chatbot:** con 4 usuarios o más se pierden mensajes en el LOS, porque t2 = 30 s no cubre la cola. Hace falta que la admisión tenga en cuenta la cola. Es para el equipo del chatbot.
- **Análisis:** 0,18 µs por muestra en un Mac. En la config se usa 100 veces ese valor hasta medirlo en la CM5 (paso 6).

Pendiente: paso 6 (CM5 del banco con `python -m autonomia banco` y un medidor USB) y paso 7 (estudio CM5 frente a Jetson, en la otra máquina).
