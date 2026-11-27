"""L3 · Guardián: valida cada comando del operador antes de que toque el satélite.

Es código determinista, fuera del modelo. Un comando rechazado no se ejecuta y el motivo
se devuelve al operador para que replanifique. Reglas (numeradas para citarlas en la traza):

G1  Solo comandos del catálogo, con argumentos que cumplan su esquema.
G2  En modo seguro solo se permite: lectura, calentador, reinicios, transmisor y pedir salida.
G3  Salir del modo seguro exige SoC >= soc_salida, temperatura operativa y permanencia mínima.
G4  Encender la cámara exige SoC >= soc_min_payload y temperatura operativa.
G5  Capturar exige cámara encendida y operativa, target_pointing, error <= 2º, el objetivo
    visible en ese momento y espacio libre en memoria.
G6  El transmisor solo se enciende durante un pase de estación y con SoC >= soc_min_tx.
G7  nadir y target_pointing exigen ruedas sanas y momento < 95 %.
G8  Cada subsistema se puede reiniciar como mucho una vez por órbita.
G9  Como mucho max_actuaciones comandos que modifican el satélite por ciclo.
"""
from __future__ import annotations

from dataclasses import dataclass

from .comandos import CATALOGO, validar_esquema
from .sim.orbita import Efemerides
from .sim.planta import MB_IMAGEN, Planta

PERMITIDOS_MODO_SEGURO = {"fijar_consigna_calentador", "reiniciar_subsistema", "transmisor",
                          "solicitar_salida_modo_seguro"}


@dataclass
class ParamsGuardian:
    soc_salida: float = 0.40
    permanencia_min_s: float = 1200.0
    soc_min_payload: float = 0.35
    soc_min_tx: float = 0.25
    temp_op_min: float = 0.0
    temp_op_max: float = 40.0
    max_actuaciones: int = 6


class Guardian:
    def __init__(self, planta: Planta, ef: Efemerides, p: ParamsGuardian):
        self.planta = planta
        self.ef = ef
        self.p = p
        self._reinicios: dict[str, int] = {}  # subsistema -> órbita del último reinicio
        self._actuaciones = 0

    def nuevo_ciclo(self) -> None:
        self._actuaciones = 0

    def validar(self, nombre: str, args) -> str | None:
        """Devuelve None si se permite, o el motivo del rechazo con la regla que lo veta."""
        if (err := validar_esquema(nombre, args)) is not None:
            return f"G1 {err}"
        if CATALOGO[nombre].lectura:
            return None
        s, p = self.planta.sat, self.p
        temp_ok = p.temp_op_min <= s.termico.temp_bateria <= p.temp_op_max

        if self._actuaciones >= p.max_actuaciones:
            return f"G9 máximo de {p.max_actuaciones} actuaciones por ciclo"
        if s.modo_seguro and nombre not in PERMITIDOS_MODO_SEGURO:
            return "G2 no permitido en modo seguro"

        if nombre == "solicitar_salida_modo_seguro":
            if not s.modo_seguro:
                return "G3 no se está en modo seguro"
            if s.eps.soc < p.soc_salida:
                return f"G3 SoC {s.eps.soc:.0%} < {p.soc_salida:.0%}"
            if not temp_ok:
                return f"G3 temperatura {s.termico.temp_bateria:.1f} ºC fuera de rango operativo"
            if s.t - s.t_entrada_modo_seguro < p.permanencia_min_s:
                return f"G3 permanencia mínima {p.permanencia_min_s:.0f}s no cumplida"

        elif nombre == "payload" and args["encender"]:
            if s.eps.soc < p.soc_min_payload:
                return f"G4 SoC {s.eps.soc:.0%} < {p.soc_min_payload:.0%}"
            if not temp_ok:
                return "G4 temperatura fuera de rango operativo"

        elif nombre == "capturar_imagen":
            visible = self.ef.objetivo_visible(s.t)
            if not (s.payload.on and s.payload.operativo):
                return "G5 cámara apagada o no operativa"
            if s.adcs.modo != "target_pointing":
                return "G5 el modo ADCS no es target_pointing"
            if s.adcs.error_deg > 2.0:
                return f"G5 error de apuntamiento {s.adcs.error_deg:.1f}º > 2º"
            if visible != args["objetivo"]:
                return f"G5 el objetivo '{args['objetivo']}' no es visible ahora (visible: {visible})"
            if s.obdh.usado_mb + MB_IMAGEN > s.obdh.capacidad_mb:
                return "G5 memoria llena"

        elif nombre == "transmisor" and args["encender"]:
            if not self.ef.pase_activo(s.t):
                return "G6 no hay pase de estación activo"
            if s.eps.soc < p.soc_min_tx:
                return f"G6 SoC {s.eps.soc:.0%} < {p.soc_min_tx:.0%}"

        elif nombre == "fijar_modo_adcs" and args["modo"] in ("nadir", "target_pointing"):
            if not s.adcs.ruedas_ok:
                return "G7 ruedas de reacción averiadas"
            if s.adcs.momento >= 0.95:
                return "G7 ruedas casi saturadas: desaturar primero"

        elif nombre == "reiniciar_subsistema":
            orbita = self.ef.orbita(s.t)
            if self._reinicios.get(args["subsistema"]) == orbita:
                return "G8 ya se reinició en esta órbita"
            self._reinicios[args["subsistema"]] = orbita

        self._actuaciones += 1
        return None
