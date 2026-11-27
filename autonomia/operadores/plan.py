"""Operador determinista por reglas: el comportamiento por defecto.

Es lo que opera el satélite cuando el LLM está apagado (interruptor), no responde o
falla. También es la línea base con la que se compara al LLM: si el LLM no lo mejora en
los escenarios de evaluación, no aporta nada.
"""
from __future__ import annotations

from .base import Ejecutar

ANTELACION_OBJETIVO_S = 150


class Plan:
    nombre = "plan"

    def ciclo(self, obs: dict, ejecutar: Ejecutar) -> str:
        hechos = []

        def ej(nombre, **args):
            r = ejecutar(nombre, args)
            hechos.append(f"{nombre}{args or ''}{'' if r['ok'] else ' ✘'}")
            return r

        adcs, entorno, soc = obs["adcs"], obs["entorno"], obs["eps"]["soc_pct"] / 100
        pase = entorno["pase_activo"]
        hay_datos = obs["obdh"]["pendientes_mb"] > 0

        if obs["modo_seguro"]:
            if pase and hay_datos and not obs["comms"]["tx_on"] and obs["comms"]["operativo"]:
                ej("transmisor", encender=True)
            elif not pase and obs["comms"]["tx_on"]:
                ej("transmisor", encender=False)
            ej("solicitar_salida_modo_seguro")
            return "; ".join(hechos) or "modo seguro, sin acciones"

        if not obs["comms"]["operativo"]:
            ej("reiniciar_subsistema", subsistema="comms")
        if not obs["payload"]["operativo"]:
            ej("reiniciar_subsistema", subsistema="payload")

        proximo = next((e for e in obs["proximos_eventos"]
                        if e["evento"] == "objetivo_visible"
                        and e["objetivo"] in obs["objetivos_pendientes"]
                        and e["empieza_en_s"] <= ANTELACION_OBJETIVO_S), None)

        def modo(m):
            if adcs["modo"] != m:
                ej("fijar_modo_adcs", modo=m)

        def tx(on):
            if obs["comms"]["tx_on"] != on:
                ej("transmisor", encender=on)

        def cam(on):
            if obs["payload"]["on"] != on:
                ej("payload", encender=on)

        if proximo and soc >= 0.35 and adcs["ruedas_ok"]:
            tx(False)
            modo("target_pointing")
            cam(True)
            if entorno["objetivo_visible"] == proximo["objetivo"]:
                ej("capturar_imagen", objetivo=proximo["objetivo"])
        elif pase and hay_datos and obs["comms"]["operativo"]:
            cam(False)
            if adcs["ruedas_ok"]:
                modo("nadir")
            tx(True)
        else:
            tx(False)
            cam(False)
            modo("desaturacion" if adcs["momento_pct"] > 60 else "sun_pointing")
        return "; ".join(hechos) or "sin cambios"
