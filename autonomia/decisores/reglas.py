"""Decisor por reglas: el de vuelo. Determinista, sin GPU y verificable."""
from __future__ import annotations

from ..icd import Informe


class Reglas:
    nombre = "reglas"

    def __init__(self, antelacion_s: float = 30.0):
        self.antelacion_s = antelacion_s   # = periodo de vigilancia: no esperar a la siguiente comprobación

    def decidir_cierre(self, prevision: dict) -> tuple[bool, str]:
        """Cierra lo más tarde posible que todavía deja el próximo pase con margen."""
        if prevision["soc_proximo_si_sigue"] >= prevision["objetivo"]:
            return False, ""
        if prevision["cerrar_en_s"] > self.antelacion_s:
            return False, ""
        return True, (f"SoC previsto en el próximo pase {prevision['soc_proximo_si_sigue']:.0%} "
                      f"< {prevision['objetivo']:.0%} si se sigue; cerrando queda en "
                      f"{prevision['soc_proximo_si_cierra']:.0%}")

    def resumen(self, informe: Informe) -> str | None:
        return None   # el informe estructurado basta; el texto es opcional
