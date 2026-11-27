"""Usuarios LoRa y modelo del chatbot, solo para tiempo y energía.

El chatbot real (EstigiaChatbot) es independiente de la autonomía y aquí no se
reproduce su contenido. Solo interesa cuánto tarda cada respuesta, cuánta energía
gasta y si el protocolo del ConOps (no admitir mensajes nuevos desde LOS−t2) basta
para no perder mensajes con el tráfico dado.
"""
from __future__ import annotations

import random
from collections import deque


class Chatbot:
    def __init__(self, chat: dict, trafico: dict):
        self.tiempo_respuesta_s = chat["ttft_s"] + chat["tokens_respuesta"] / chat["tokens_s"]
        self.usuarios = int(trafico["usuarios"])
        self.intervalo = trafico["intervalo_s"]
        self.rng = random.Random(trafico.get("semilla", 0))
        self.cola: deque[float] = deque()
        self.en_curso_hasta: float | None = None
        self._proximos: list[float] = []
        self.activo = False
        self.admite = False
        self.enviados = self.respondidos = self.rechazados_cierre = 0
        self.perdidos_cierre = self.perdidos_fallo = 0

    def abrir(self, t: float) -> None:
        """Empieza la fase LoRa: cada usuario manda su primer mensaje en algún momento del primer intervalo."""
        self.activo, self.admite = True, True
        self._proximos = [t + self.rng.uniform(0, self.intervalo) for _ in range(self.usuarios)]

    def cerrar_admision(self) -> None:
        self.admite = False

    def cerrar(self) -> None:
        """Fin de la fase LoRa (LOS o cierre anticipado): lo pendiente se pierde."""
        if self.activo:
            self.perdidos_cierre += len(self.cola) + (1 if self.en_curso_hasta is not None else 0)
        self._vaciar()

    def fallo(self) -> None:
        """La CM5 se cuelga: se pierde lo que estaba en cola."""
        self.perdidos_fallo += len(self.cola) + (1 if self.en_curso_hasta is not None else 0)
        self._vaciar(mantener_activo=True)

    def _vaciar(self, mantener_activo: bool = False) -> None:
        self.cola.clear()
        self.en_curso_hasta = None
        if not mantener_activo:
            self.activo = self.admite = False
            self._proximos = []

    def paso(self, t: float, puede_servir: bool) -> bool:
        """Avanza hasta t. Devuelve True si en este paso se está generando una respuesta."""
        if not self.activo:
            return False
        for i, tp in enumerate(self._proximos):
            while tp <= t:
                self.enviados += 1
                if self.admite:
                    self.cola.append(tp)
                else:
                    self.rechazados_cierre += 1
                tp += self.intervalo * self.rng.uniform(0.8, 1.2)
            self._proximos[i] = tp
        if not puede_servir:
            return False
        if self.en_curso_hasta is not None and t >= self.en_curso_hasta:
            self.respondidos += 1
            self.en_curso_hasta = None
        if self.en_curso_hasta is None and self.cola:
            self.cola.popleft()
            self.en_curso_hasta = t + self.tiempo_respuesta_s
        return self.en_curso_hasta is not None
