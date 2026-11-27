# Resultados y siguientes pasos

> **Todavía no hay un LLM real en estos resultados.** El agente se ha probado con `guion`, una política escrita a mano que habla el mismo protocolo de herramientas. Esto valida la tubería (MCP, guardia, plazos, OBC, energía), pero no la calidad de las decisiones de un modelo. Además, todos los valores físicos y los perfiles de hardware son provisionales.

Los 13 escenarios pasan en los tres modos: solo con la capa determinista, con el agente en el perfil de la CM5 y con el agente en el de la Jetson. Hay 76 tests.

## Ventaja de pensar a bordo

| Resultado | Escenario |
|---|---|
| A tierra llega el **60 %** de la telemetría con la órbita de referencia y el **19 %** con la heliosíncrona | `nominal`, `orbita_sso` |
| De dos disparos de LCL de 10 s, a bordo se detectan los 2; en tierra, solo 1 | `lcl_entre_pases` |
| Con el agente pidiendo bajar esas ventanas a resolución completa, **tierra ve los 2** con sus propios datos | `agente_activo` |
| Los eventos y los desvíos persistentes los ven también en tierra, porque caben en el enlace. La ventaja está en los transitorios y en la resolución | `reinicio_obc`, `panel_degradado`, `calentador_largo` |

## Energía

- **Con 2,3 W de generación:**
  - sin autonomía activa, una comprobación de salud fallida deja el satélite **15,4 h en modo Seguro**;
  - con ella no entra nunca, a cambio de servir 33 mensajes en lugar de 49.
- **Por debajo de unos 2,2 W** el balance energético es negativo y la carga útil apenas se puede usar.
- **Sin agente, t1 = 60 s basta.** Domina el arranque de la CM5 (40 s); el volcado por CAN tarda unos 3 s.

## Seguridad

Escenario `agente_adversario`: un cliente inventa herramientas, pide parámetros fuera de rango, ventanas enormes y textos largos, manda avisos en ráfaga y nunca cierra el pase.

| | |
|---|---|
| Llamadas rechazadas por la guardia | **522 de 546** |
| Pases cerrados por el suelo determinista | 6 |
| Entradas en modo Seguro | **0** |
| Parámetros cambiados | 0 |

## CM5 o Jetson

El informe con agente tiene que estar listo antes del AOS. Tiempo desde AOS − t1, con un prompt de unos 2050 tokens:

| | CM5 | Jetson Orin Nano |
|---|---|---|
| Arranque y CAN | 43 s | 43 s |
| Carga del modelo | 20 s | 8 s |
| Leer el prompt | 82 s | 5 s |
| Responder | 18 s | 4 s |
| **t1 necesario** | **≈ 180 s** (+32 % de energía por pase) | **≈ 75 s** |
| Latencia media en vigilancia | 19 s | 2 s |

En la CM5 lo que más pesa es leer el prompt sin GPU, y que el modelo se carga en frío en cada pase porque la placa se apaga. Precargar el contexto en el primer mensaje ahorra una ronda: 1,2 llamadas al LLM por activación en lugar de 2,2.

Perfiles usados (provisionales): CM5 a 25 tokens/s de lectura y 4 de respuesta; Jetson Orin Nano a 400 y 18.

## Para el equipo del chatbot

- Con **4 usuarios o más** se pierden mensajes en el LOS: con 5 tokens/s cada respuesta tarda unos 14 s y t2 = 30 s no cubre la cola. La admisión debería tener en cuenta la cola.
- La inclinación de la órbita del chatbot (97,5º) no coincide con la de referencia. Hay que confirmarla con Mission Analysis.

## Siguientes pasos

1. **LLM reales:** ejecutar los 13 escenarios con `--llm ollama` y 2 o 3 modelos pequeños que llamen herramientas (`qwen3:4b`, `llama3.2:3b`…). Compararlos con `guion` en cierres, rechazos de la guardia, alucinaciones en el resumen y tokens.
2. **Medir en las placas:** tokens/s, carga del modelo y consumo en la CM5 y en una Jetson, para sustituir los perfiles provisionales.
3. **Recortar el prompt** del informe: descripciones y esquemas más compactos, y menos herramientas por perfil. Medir cuánto baja t1.
4. **FSW:** acordar `PRIORIZAR_BAJADA` y `RESPUESTA_PETICION` y cerrar las preguntas abiertas de la [interfaz](icd.md).
5. **Banco:** el servicio corriendo en la CM5 real con telemetría reproducida y un medidor USB.
