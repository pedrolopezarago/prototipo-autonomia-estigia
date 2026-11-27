"""L2 · FDIR determinista y modo seguro.

Corre en cada paso de simulación, antes y con independencia del operador. Si detecta una
condición de supervivencia, mete el satélite en modo seguro. El LLM no puede desactivar
el FDIR ni entrar o salir del modo seguro por su cuenta: solo puede *solicitar* la salida,
y el guardián la concede si se cumplen las condiciones.
"""
from __future__ import annotations

from dataclasses import dataclass

from .sim.planta import Planta


@dataclass
class ParamsFDIR:
    soc_critico: float = 0.15
    temp_min: float = -5.0
    temp_max: float = 42.0
    error_max_deg: float = 30.0
    pasos_error_max: int = 30


class FDIR:
    def __init__(self, planta: Planta, p: ParamsFDIR):
        self.planta = planta
        self.p = p
        self._pasos_error = 0
        self.entradas = 0

    def revisar(self) -> list[str]:
        s, p = self.planta.sat, self.p
        motivos = []
        if s.eps.soc < p.soc_critico:
            motivos.append(f"soc {s.eps.soc:.0%} < {p.soc_critico:.0%}")
        if not (p.temp_min <= s.termico.temp_bateria <= p.temp_max):
            motivos.append(f"temperatura batería {s.termico.temp_bateria:.1f} ºC")
        if s.adcs.momento >= 1.0 and s.adcs.ruedas_ok:
            motivos.append("ruedas saturadas")
        if s.adcs.modo in ("nadir", "target_pointing") and s.adcs.error_deg > p.error_max_deg:
            self._pasos_error += 1
            if self._pasos_error >= p.pasos_error_max:
                motivos.append(f"error de apuntamiento > {p.error_max_deg}º sostenido")
        else:
            self._pasos_error = 0

        if motivos and not s.modo_seguro:
            self.planta.entrar_modo_seguro()
            self.entradas += 1
            return ["entrada_modo_seguro: " + "; ".join(motivos)]
        return []
