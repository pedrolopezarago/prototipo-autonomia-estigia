# Interfaz OBC ↔ carga útil (propuesta para FSW)

Es una **propuesta** para acordar con el equipo de software de vuelo, no una interfaz cerrada. El simulador la implementa en `autonomia/icd.py`, con el tamaño en bytes de cada mensaje para dimensionar CAN y la ráfaga del AOS. El formato concreto (CSP, campos, endianness) lo decide FSW.

## Mensajes

| Mensaje | Sentido | Cuándo | Contenido |
|---|---|---|---|
| `VOLCADO_HK` | OBC → CM5 | Al encender la CM5, en AOS − t1 | Housekeeping **a resolución completa** desde el último volcado, más el registro de eventos |
| `EFEMERIDES` | OBC → CM5 | Junto al volcado | AOS y LOS de los próximos pases útiles y fracción de eclipse |
| `TELEMETRIA_VIVA` | OBC → CM5 | Periódico durante el pase | SoC, potencias, temperatura de batería e iluminación |
| `INFORME_AOS` | CM5 → OBC | Antes del AOS | Informe estructurado, que el OBC mete en la ráfaga del AOS |
| `CERRAR_PASE` | CM5 → OBC | Durante el pase | Petición de adelantar el fin del pase, con su motivo |
| `AVISO_ANOMALIA` | CM5 → OBC | Al detectarla | Anomalía, para que el OBC la registre y la baje |
| `PRIORIZAR_BAJADA` | CM5 → OBC | Antes de la bajada | Ventana `[t_ini, t_fin]` del registro que debe bajar a resolución completa primero |
| `RESPUESTA_PETICION` | OBC → CM5 | Tras cada petición | Resultado del árbitro |
| `AUTONOMIA_MODO` | Tierra → OBC → CM5 | Por telecomando | `OFF`, `SOMBRA` o `ACTIVA` |

## Tamaños

| Elemento | Bytes | Campos |
|---|---|---|
| Muestra de housekeeping | 18 | t, SoC, tensión de batería, potencia generada y consumida, temperatura de batería, banderas (calentador, iluminación, LCL), corriente del ADCS, modo |
| Evento | 7 | t, tipo, dato |
| Anomalía | 13 | tipo, subsistema, t de inicio, duración, severidad, valor medido, referencia |
| Cabecera del informe | 7 | t, completo, cobertura, número de anomalías |
| Recomendación | 1 | código |

El informe se limita a 400 B. Si no cabe todo, van primero las anomalías más graves, después las recomendaciones y por último el resumen de texto.

Con un registro cada 5 s, un hueco de 15 h entre pases genera unos 195 KB, que por CAN a 1 Mbps tardan unos 3 s.

## Resultados del árbitro

| Resultado | Cuándo |
|---|---|
| `aceptada` | Modo ACTIVA y la petición es aplicable |
| `registrada` | Avisos en modo ACTIVA |
| `ignorada_sombra` | Modo SOMBRA: se registra pero no tiene efecto |
| `rechazada_off` | Modo OFF |
| `rechazada_sin_pase` | `CERRAR_PASE` sin pase en curso, fuera de Nominal o sin carga útil |
| `rechazada_datos` | `PRIORIZAR_BAJADA` con una ventana inválida |
| `no_entregada` | Lo marca la propia CM5 si se apaga antes de enviarla |

## Efecto de `CERRAR_PASE` aceptado

- **Con LoRa abierto:** se dejan de admitir mensajes y el pase termina t2 después. Al terminar se apaga la CM5 y el OBC vuelve de Nominal a Espera, igual que en el LOS.
- **Antes de LoRa:** el OBC apaga la CM5 y el pase sigue solo con TTC hasta el LOS.

En ningún caso cambia la bajada ni la subida por TTC.

## Preguntas abiertas para FSW

1. Periodo real de muestreo del housekeeping, que fija el tamaño del volcado.
2. Si CAN y t1 dan para el volcado completo o hace falta un resumen calculado en el OBC.
3. Si `PRIORIZAR_BAJADA` y `RESPUESTA_PETICION` entran en la interfaz.
4. Hueco reservado para el informe en la ráfaga del AOS.
