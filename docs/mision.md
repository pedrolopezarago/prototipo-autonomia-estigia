# La misión: Estigia y por qué pensar a bordo

## Estigia en una página

Estigia es un CubeSat 2U de Pluton UPV. Su carga útil es un chatbot con un LLM pequeño, al que los usuarios en tierra escriben por LoRa durante los pases sobre Valencia.

| Subsistema | Diseño |
|---|---|
| Estructura | 2U, estructura propia de aluminio 7075 |
| OBC | Alén Space Triskel con FreeRTOS. Es el maestro: modos, FDIR, planificador de pases, conmutador de RF y alimentación de la carga útil. Guarda el housekeeping en NAND y microSD |
| EPS | ISIS ICEPS2, batería 2S1P y paneles fijos en el cuerpo. Calentador de batería autónomo con umbral de 15 ºC |
| ADCS | ISIS iMTQ: magnetómetro y tres magnetopares. Sin ruedas de reacción ni apuntamiento fino |
| TTC | UHF a 435 MHz, GMSK, de 1,2 a 19,2 kbps, semidúplex. Solo para operación |
| Carga útil | Raspberry Pi CM5 con el chatbot y pasarela LoRaWAN SX1302, de hasta 30 dBm. Esclava del OBC por CAN. **Solo se enciende durante los pases**, con un máximo de **10 W** |
| Segmento de tierra | Una sola estación: ETSIT (UPV), con AOS a 15º de elevación |
| Órbita | LEO de inclinación media, no heliosíncrona; el valor exacto lo cierra Mission Analysis |

TTC y LoRa comparten la antena de 435 MHz y se reparten el tiempo mediante un conmutador de RF que controla el OBC. Nunca transmiten a la vez.

**Modos del OBC:** Inicialización → Espera ↔ Nominal, y Seguro ante cualquier fallo. La carga útil solo funciona en Nominal, durante un pase.

## El pase

Todo lo que hace la carga útil ocurre dentro de un pase. El cronograma lo fija el ConOps y la autonomía no lo cambia:

| Momento | Qué pasa |
|---|---|
| AOS − t1 | El OBC comprueba la salud (SoC y temperatura). Si es correcta, enciende la CM5 y le envía el registro de housekeeping. Si no, el satélite pasa a modo Seguro |
| AOS | Ráfaga TTC: baliza, informe de a bordo, eventos y el housekeeping que quepa |
| AOS + 15 s | Subida de telecomandos |
| AOS + 45 s | El conmutador pasa a LoRa y el chatbot empieza a atender |
| LOS − t2 | Se dejan de admitir mensajes nuevos, para cerrar sin perder los que están en cola |
| LOS | Se apaga la CM5 y el OBC vuelve a Espera |

Valores actuales: t1 = 60 s (propuesto por este prototipo; con agente sube según la placa) y t2 = 30 s.

## Por qué pensar a bordo

Tierra no tiene los datos completos; los tiene el satélite.

- El OBC guarda todo el housekeeping a resolución completa.
- Por el TTC solo bajan unos **25 KB por pase**, en unos 30 s, compartiendo enlace con LoRa y con una sola estación.

En simulación, a tierra llega el **60 %** de la telemetría generada con la órbita de referencia y solo el **19 %** con una órbita heliosíncrona.

De ahí salen tres ventajas de analizar a bordo:

1. **Ver lo que tierra no ve.** Un transitorio de 10 s entre pases desaparece cuando el housekeeping se diezma para caber en el enlace. A bordo está entero.
2. **Decidir qué baja.** El satélite sabe dónde está lo interesante y puede gastar su poco enlace en eso.
3. **Decidir dentro del pase.** Desde AOS + 45 s la antena está en LoRa y no hay forma de preguntar a tierra. Si hay que cerrar el pase para llegar con batería al siguiente, se decide a bordo.

Si tierra tuviera los mismos datos, ganaría tierra, porque tiene más capacidad de cálculo. Por eso el simulador mide esa diferencia: aplica el mismo detector a bordo y en tierra, cada uno con los datos que tiene.

## La restricción que manda: la energía

La carga útil puede consumir hasta 10 W, y el simulador la modela siempre en ese peor caso mientras está encendida. Cada segundo de CM5 encendida son 10 J de una batería pequeña que tiene que llegar al siguiente pase con margen. Si no llega, la comprobación de salud falla y el satélite pasa horas en modo Seguro.

Por eso el agente se activa solo en momentos concretos y su tiempo de pensar se mide y se paga en el simulador.
