"""Lo que el agente puede ver y tocar en una activación.

El servicio de autonomía construye un Contexto cada vez que activa el agente: en t1,
para preparar el informe (disparo "informe"), y durante el pase, cuando la previsión
de energía entra en la banda de decisión (disparo "vigilancia"). Las herramientas MCP
solo leen de aquí y solo actúan a través de `emitir`, que lleva las peticiones al OBC.

`reloj` son los segundos que el agente lleva pensando en esta activación. Las
peticiones salen con t = t_disparo + reloj, así que un LLM lento llega tarde de
verdad en la simulación.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..icd import Anomalia, Informe, MensajeEfemerides, Peticion, TelemetriaViva, Volcado

DISPAROS = ("informe", "vigilancia", "manual")


@dataclass
class Contexto:
    t: float
    disparo: str
    p: dict                                   # parámetros del servicio (los ajustables se cambian aquí)
    modo: str                                 # modo de autonomía: OFF | SOMBRA | ACTIVA
    volcado: Volcado | None = None
    anomalias: list[Anomalia] = field(default_factory=list)
    efemerides: MensajeEfemerides | None = None
    tv: TelemetriaViva | None = None
    fin_pase: float | None = None
    aos: float | None = None
    fase: str | None = None
    modo_obc: str | None = None
    factor_gen: float = 1.0
    informe: Informe | None = None            # borrador; solo en el disparo "informe"
    limite: float | None = None               # hasta cuándo se puede tocar el informe
    prevision: dict | None = None
    bitacora: list[str] = field(default_factory=list)
    ajustes: list[dict] = field(default_factory=list)
    peticiones: list[dict] = field(default_factory=list)   # historial con la respuesta del OBC
    emitir: Callable[[Peticion], str] = lambda pet: "sin_salida"
    reloj: float = 0.0

    @property
    def ahora(self) -> float:
        return self.t + self.reloj

    def proximo_inicio(self) -> float | None:
        """AOS−t1 del siguiente pase útil (cuando el OBC volverá a encender la CM5)."""
        if not self.efemerides or not self.efemerides.pases:
            return None
        return self.efemerides.pases[0][0] - self.p["t1_s"]
