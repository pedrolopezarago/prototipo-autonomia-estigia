"""Modelo de la CM5 como hardware: alimentación, arranque, cuelgues y procesos.

Aloja dos procesos independientes: el servicio de autonomía (código de vuelo real,
autonomia/servicio.py) y el chatbot (modelo de tiempos, sim/lora.py). El chatbot
tiene prioridad: el análisis se hace en t1, antes de que se abra LoRa.
"""
from __future__ import annotations

from ..icd import Informe
from ..servicio import ServicioAutonomia
from .lora import Chatbot
from .planta import Planta


class CM5:
    def __init__(self, cu: dict, can: dict, servicio: ServicioAutonomia, chatbot: Chatbot, planta: Planta):
        self.cu, self.can = cu, can
        self.servicio, self.chatbot, self.planta = servicio, chatbot, planta
        self.encendida = False
        self.colgada = False
        self.t_listo = 0.0
        self.t_ultimo_latido = 0.0
        self._volcado_recibido = False
        self._informe: Informe | None = None
        self._t_entrega: float | None = None
        self.volcados: list = []          # para exportar al banco
        self.analisis_s: list[float] = []
        self.can_s: list[float] = []
        self._cola: list = []             # peticiones que todavía no han llegado al OBC (latencia del agente)

    def encender(self, t: float) -> None:
        self.encendida, self.colgada = True, False
        self.t_listo = t + self.cu["arranque_cm5_s"]
        self.t_ultimo_latido = t
        self._volcado_recibido = False
        self._informe, self._t_entrega = None, None
        self._cola = []
        self.servicio.nuevo_encendido()
        self.planta.cm5_encendida = True

    def apagar(self, t: float) -> None:
        self.chatbot.cerrar()
        self.encendida = self.colgada = False
        self._informe, self._t_entrega = None, None
        for pet in self._cola:            # lo que no llegó a salir se pierde con la alimentación
            self.servicio.resolver(pet, "no_entregada", t)
        self._cola = []
        self.planta.cm5_encendida = False
        self.planta.carga_util_w = 0.0
        self.planta.lora_tx = False

    def colgar(self, t: float) -> None:
        if self.encendida and not self.colgada:
            self.colgada = True
            self.chatbot.fallo()

    def reiniciar(self, t: float) -> None:
        """Ciclo de alimentación que manda el OBC tras saltar el watchdog."""
        self.colgada = False
        self.t_listo = t + self.cu["arranque_cm5_s"]
        self.t_ultimo_latido = t

    def lista(self, t: float) -> bool:
        return self.encendida and not self.colgada and t >= self.t_listo

    def _potencia(self, generando: bool) -> float:
        cu = self.cu
        if cu["modo_potencia"] == "peor_caso":
            return cu["peor_caso_w"]
        w = cu["cm5_reposo_w"] + (cu["cm5_inferencia_w"] if generando else 0.0)
        if self.chatbot.activo:
            w += cu["lora_rx_w"] + (cu["lora_tx_w"] if generando else 0.0)
        return min(w, cu["peor_caso_w"])

    def _entorno(self, t: float, obc) -> dict:
        return {"efemerides": self._efem, "aos": obc.pase.aos if obc.pase else None, "fase": obc.fase,
                "modo_obc": obc.modo, "tv": obc.telemetria_viva(t), "fin_pase": obc.fin_pase}

    def _encolar(self, peticiones) -> None:
        self._cola = sorted(self._cola + list(peticiones), key=lambda p: p.t)

    def paso(self, t: float, obc) -> None:
        if not self.encendida:
            self.planta.carga_util_w = 0.0
            self.planta.lora_tx = False
            return
        if self.colgada:
            self.chatbot.paso(t, puede_servir=False)   # lo que llega mientras está colgada se pierde
            self.chatbot.fallo()
            self.planta.carga_util_w = self._potencia(False)
            self.planta.lora_tx = False
            return
        self.t_ultimo_latido = t
        if t < self.t_listo:
            self.planta.carga_util_w = self._potencia(False)
            return

        if not self._volcado_recibido and obc.pase is not None:
            self._volcado_recibido = True
            volcado = obc.volcado_para_cm5()
            self._efem = obc.efemerides_msg(t)
            self.servicio.fijar_modo(obc.autonomia_modo)
            t_can = volcado.bytes * 8 / (self.can["tasa_bps"] * self.can["eficiencia"])
            disponible = obc.pase.aos - t - t_can
            informe, dur = self.servicio.preparar_informe(t + t_can, volcado, disponible, self._entorno(t, obc))
            self._encolar(self.servicio.sacar_salida())
            self._informe, self._t_entrega = informe, t + t_can + dur
            self.volcados.append(volcado)
            self.can_s.append(t_can)
            self.analisis_s.append(self.servicio.tiempo_analisis_s(volcado))

        if self._t_entrega is not None and t >= self._t_entrega:
            if self._informe is not None:
                obc.recibir_informe(self._informe, t)
                self._encolar(self.servicio.avisos(self._informe))
            self._informe, self._t_entrega = None, None

        if obc.pase is not None and obc.carga_util_en_pase and self._volcado_recibido:
            sig = self._efem.pases[0][0] if self._efem.pases else None
            self._encolar(self.servicio.vigilar(t, obc.telemetria_viva(t), obc.fin_pase, sig,
                                                self._efem.fraccion_eclipse, self._entorno(t, obc)))

        while self._cola and self._cola[0].t <= t and self.encendida:
            pet = self._cola.pop(0)
            self.servicio.resolver(pet, obc.peticion(pet, t), t)     # RESPUESTA_PETICION
        if not self.encendida:
            return

        generando = self.chatbot.paso(t, puede_servir=obc.rf == "lora")
        self.planta.lora_tx = generando and obc.rf == "lora"
        self.planta.carga_util_w = self._potencia(generando)
