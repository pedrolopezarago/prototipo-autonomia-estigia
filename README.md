# Prototipo de autonomía · Estigia (Objetivo 3)

Servicio de autonomía para la CM5 de Estigia (CubeSat 2U de Pluton UPV) y un simulador del satélite a nivel ConOps para medirlo. La especificación está en [.plans/autonomia-estigia-spec.md](.plans/autonomia-estigia-spec.md).

> La autonomía **analiza a bordo el registro completo de telemetría** que tierra nunca llega a recibir. Entrega en el AOS un informe compacto de anomalías y vigila la energía durante el pase. **Solo puede pedir** al OBC que cierre el pase antes o avisar de una anomalía. El OBC decide siempre y tierra la puede apagar por telecomando.

## Por qué a bordo

Tierra no tiene los datos completos: los tiene el satélite. El OBC guarda todo el housekeeping, pero el TTC (de 1,2 a 19,2 kbps, semidúplex, compartido con LoRa y con una sola estación) solo baja una parte en cada pase. La CM5 se enciende en AOS−t1, analiza el volcado completo y entrega un informe de pocos bytes que cabe en la ráfaga del AOS. Dentro del pase, decidir cerrar antes para llegar con batería al siguiente pase tiene que hacerse a bordo, porque desde AOS+45 s la antena está en LoRa.

Si tierra tuviera los mismos datos, ganaría tierra. El simulador mide esa diferencia: bytes generados frente a bajados, y fallos que se detectan a bordo frente a los que detectaría tierra con lo que le llega, usando el mismo algoritmo.

## Arquitectura

```
OBC (Triskel): modos · FDIR · cronograma del pase · conmutador RF · registro HK · árbitro de peticiones
   │ VOLCADO_HK + EFEMERIDES (CAN, en t1)              ▲ INFORME_AOS · CERRAR_PASE · AVISO_ANOMALIA
   ▼                                                   │
CM5: servicio de autonomía (proceso propio, reglas) ───┘      chatbot (independiente, tiene prioridad)
```

Cronograma del pase (TFM §1.3.4.3), implementado en el OBC simulado:

| Momento | Qué pasa |
|---|---|
| AOS−t1 | Comprobación de salud. Si es correcta, el OBC enciende la CM5, que recibe el volcado, lo analiza y prepara el informe. Si falla, el satélite pasa a SEGURO |
| AOS | Ráfaga TTC: baliza, informe, eventos y housekeeping que quepa |
| +15 s | Subida de telecomandos, entre ellos `AUTONOMIA_MODO` |
| +45 s | El conmutador de RF pasa a LoRa y el chatbot atiende. La CM5 vigila la energía |
| LOS−t2 | Dejan de admitirse mensajes nuevos |
| LOS | Se apaga la CM5 y el satélite vuelve a ESPERA |

Estados de la autonomía: `OFF`, `SOMBRA` (calcula y pide, pero el OBC no le hace caso; así empieza en vuelo) y `ACTIVA`.

## Uso

Requiere Python ≥ 3.11 y no tiene dependencias externas.

```bash
python -m autonomia evaluar                                   # todos los escenarios
python -m autonomia simular --escenario escenarios/lcl_entre_pases.toml
python -m autonomia barrido --escenario escenarios/nominal.toml --param pase.t1_s --valores 30,45,60,120
python -m autonomia barrido --escenario escenarios/barrido_trafico.toml --param trafico.usuarios --valores 1,2,4,8,16,32
python -m autonomia simular --escenario escenarios/nominal.toml --exportar-volcados salida/volcados
python -m autonomia banco --volcado salida/volcados/volcado_04.json     # en la CM5: mide el coste del análisis
python -m unittest discover tests
```

`--decisor llm` usa Ollama solo para comparar con las reglas. Las ejecuciones con LLM se hacen en otra máquina.

Interruptor local, para el banco: `touch autonomia.off` o `ESTIGIA_AUTONOMIA=off`.

## Código

| Fichero | Qué es |
|---|---|
| `autonomia/servicio.py` | **Código de vuelo** de la CM5: informe, avisos, vigilancia y petición de cierre |
| `autonomia/analisis.py` | Detectores: límites fijos, desvío respecto al modelo y eventos entre pases. Tierra usa el mismo |
| `autonomia/energia.py` | Previsión del SoC en el próximo pase y último instante en que conviene cerrar |
| `autonomia/icd.py` | Mensajes OBC↔CM5 con su tamaño en bytes. Es el borrador del ICD para FSW |
| `autonomia/decisores/` | `reglas.py` (vuelo) y `llm.py` (solo para comparar) |
| `autonomia/sim/orbita.py` | Órbita circular con J2, pases sobre ETSIT con elevación ≥ 15º y eclipses |
| `autonomia/sim/planta.py` | EPS (ICEPS2), calentador autónomo a 15 ºC, LCL, paneles e inyección de fallos |
| `autonomia/sim/obc.py` | OBC simulado: modos, FDIR, cronograma, registro, watchdog y árbitro |
| `autonomia/sim/cm5.py`, `lora.py` | La CM5 como hardware (alimentación, arranque, cuelgues) y modelo de tiempos del chatbot |
| `autonomia/sim/tierra.py` | Lo que baja por el TTC y lo que tierra detecta con ello |
| `autonomia/mision.py` | El lazo, la comparación con los fallos inyectados y las métricas |

## Estado actual

Los 11 escenarios pasan con el decisor por reglas (`python -m autonomia evaluar`):

| Escenario | Resultado |
|---|---|
| `nominal` | 8 de 12 pases con carga útil (los otros duran menos de 2 min y son solo TTC), 1,04 Wh por pase y cero falsos positivos |
| `orbita_sso` | Con la órbita heliosíncrona del chatbot, tierra solo recibe el **19 %** de la telemetría generada. Con la del TFM, el 60 % |
| `lcl_entre_pases` | Dos disparos de LCL de 10 s: a bordo se detectan los 2, tierra solo 1 |
| `bateria_justa`, `sombra`, `autonomia_off` | Con 2,3 W de generación, sin autonomía activa una comprobación de salud fallida deja el satélite **15,4 h en modo seguro**. Con ella activa no hay entradas en seguro, a cambio de servir 33 mensajes en lugar de 49 |
| `panel_degradado` | Se detecta, y la previsión de energía se corrige con la generación medida |
| `reinicio_obc`, `cm5_cae`, `calentador_largo` | Se detectan a bordo. Tierra también los detecta, porque los eventos y los desvíos persistentes caben en el enlace |
| `barrido_trafico` | A partir de **4 usuarios** se pierden mensajes en el LOS. Con 5 tokens/s cada respuesta tarda 14 s y t2 = 30 s no basta. Es un aviso para el equipo del chatbot |

Propuesta para FSW: **t1 = 60 s**. Por debajo de 50 s el informe sale incompleto: el arranque de la CM5 (40 s, provisional) domina sobre el volcado por CAN (~3 s para 195 KB) y el análisis. Cada 30 s de t1 cuestan unos 0,08 Wh por pase.

**Todos los números físicos son provisionales**, marcados así en `config.toml`. La carga útil se modela en el peor caso, a 10 W todo el tiempo que está encendida. Faltan los consumos reales de la CM5 y de LoRa, los tokens/s, la batería, la generación y la inclinación de la órbita (ver la spec, §12).
