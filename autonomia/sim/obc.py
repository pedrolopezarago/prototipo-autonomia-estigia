"""OBC simulado (Triskel): el maestro del satélite.

Reproduce lo que el ConOps de Estigia asigna al OBC y que la autonomía no toca:
  - máquina de modos: INICIALIZACION → ESPERA ↔ NOMINAL, y SEGURO ante fallos;
  - FDIR: SoC o temperatura fuera de rango → SEGURO;
  - cronograma del pase: AOS−t1 comprobación de salud y encendido de la CM5,
    AOS ráfaga TTC, +15 s subida de telecomandos, +45 s conmutador de RF a LoRa,
    LOS−t2 fin de admisión de mensajes, LOS apagado de la CM5;
  - registro de housekeeping y de eventos (tarea Storage);
  - watchdog de la CM5;
  - árbitro de las peticiones de la CM5 según el modo de autonomía (OFF/SOMBRA/ACTIVA).

El comportamiento real lo define FSW; esto es la versión mínima necesaria para medir
la autonomía. Los umbrales están en [obc] y son PROVISIONALES.
"""
from __future__ import annotations

from ..icd import BYTES_EVENTO, BYTES_MUESTRA, Evento, Informe, MensajeEfemerides, MuestraHK, Peticion, TelemetriaViva, Volcado
from ..traza import Traza
from .cm5 import CM5
from .lora import Chatbot
from .orbita import Efemerides, Pase
from .planta import Planta
from .tierra import Tierra


class OBC:
    def __init__(self, cfg: dict, ef: Efemerides, planta: Planta, cm5: CM5, chatbot: Chatbot,
                 tierra: Tierra, traza: Traza, telecomandos: list[dict], seu: list[float],
                 modo_inicial: str = "ESPERA"):
        self.cfg, self.ef, self.planta, self.cm5, self.chatbot, self.tierra, self.traza = \
            cfg, ef, planta, cm5, chatbot, tierra, traza
        self.p, self.pp = cfg["obc"], cfg["pase"]
        self.dt = cfg["dt_s"]
        self.modo = modo_inicial
        self.t_entrada_seguro = 0.0
        self.autonomia_modo = cfg["autonomia"]["modo_inicial"]
        self.telecomandos = sorted(telecomandos, key=lambda c: c["t"])
        self.seu = sorted(seu)
        self.hk: list[MuestraHK] = []
        self.eventos: list[Evento] = []
        self._i_cm5 = self._e_cm5 = self._i_tierra = self._e_tierra = 0
        # pase en curso
        self.pase: Pase | None = None
        self.fase: str | None = None
        self.fin_pase = 0.0
        self.carga_util_en_pase = False
        self.rf: str | None = None
        self._ultimo_aos = -1.0
        self._subida_hecha = self._bajada_hecha = False
        self._informe: Informe | None = None
        self._ventana: tuple[float, float] | None = None   # PRIORIZAR_BAJADA aceptada
        self._wh_pase = 0.0
        self._en_corte = False
        self._t_corte = 0.0
        # métricas
        self.resumen_pases: list[dict] = []
        self.peticiones: list[dict] = []
        self.entradas_seguro = 0
        self.tiempo_seguro_s = 0.0
        self.tx_simultaneas = 0
        self.cortes = 0
        self.informes_tarde = 0
        self.bytes_generados = 0
        self.bytes_informe_max = 0

    # ---------- interfaz con la CM5 (mensajes del ICD) ----------
    def volcado_para_cm5(self) -> Volcado:
        v = Volcado(self.hk[self._i_cm5:], self.eventos[self._e_cm5:])
        self._i_cm5, self._e_cm5 = len(self.hk), len(self.eventos)
        return v

    def _pase_util(self, p: Pase) -> bool:
        return p.dura_s >= self.pp["lora_s"] + self.pp["t2_s"] + 30

    def efemerides_msg(self, t: float) -> MensajeEfemerides:
        sig = [p for p in self.ef.siguientes_pases(t + 1, 8) if self._pase_util(p)][:3]
        return MensajeEfemerides(tuple((p.aos, p.los) for p in sig), self.ef.fraccion_eclipse())

    def telemetria_viva(self, t: float) -> TelemetriaViva:
        s = self.planta
        return TelemetriaViva(t, s.soc, s.p_gen, s.p_carga, s.temp_bat, s.luz)

    def recibir_informe(self, informe: Informe, t: float) -> None:
        if self.pase is not None and t <= self.pase.aos + self.pp["bajada_ttc_s"]:
            self._informe = informe
        else:
            self.informes_tarde += 1
        self.traza.escribir("informe", t, completo=informe.completo, cobertura=informe.cobertura,
                            anomalias=[a.__dict__ for a in informe.anomalias], texto=informe.texto,
                            a_tiempo=self._informe is informe)

    def peticion(self, pet: Peticion, t: float) -> str:
        """Árbitro: el OBC decide siempre."""
        if self.autonomia_modo == "OFF":
            res = "rechazada_off"
        elif self.autonomia_modo == "SOMBRA":
            res = "ignorada_sombra"
        elif pet.tipo == "AVISO_ANOMALIA":
            res = "registrada"
        elif pet.tipo == "PRIORIZAR_BAJADA":
            d = pet.datos or {}
            if "t_ini" not in d or "t_fin" not in d or d["t_fin"] <= d["t_ini"]:
                res = "rechazada_datos"
            else:
                res = "aceptada"     # se aplica en la próxima bajada TTC
                self._ventana = (d["t_ini"], d["t_fin"])
        elif pet.tipo == "CERRAR_PASE":
            if self.pase is None or self.modo != "NOMINAL" or not self.carga_util_en_pase:
                res = "rechazada_sin_pase"
            else:
                res = "aceptada"
                if self.fase == "lora":
                    self.chatbot.cerrar_admision()
                    self.fin_pase = min(self.fin_pase, t + self.pp["t2_s"])
                else:   # antes de abrir LoRa: el pase queda solo para TTC
                    self.carga_util_en_pase = False
                    self.cm5.apagar(t)
        else:
            res = "rechazada_desconocida"
        self.peticiones.append({"t": t, "tipo": pet.tipo, "motivo": pet.motivo, "resultado": res,
                                "origen": pet.origen})
        self.traza.escribir("peticion", t, peticion=pet.tipo, motivo=pet.motivo, resultado=res,
                            origen=pet.origen, datos=pet.datos,
                            prevision=self.cm5.servicio.ultima_prevision if pet.tipo == "CERRAR_PASE" else None)
        return res

    # ---------- utilidades ----------
    def _evento(self, t: float, tipo: str, dato: int = 0) -> None:
        self.eventos.append(Evento(t, tipo, dato))
        self.traza.escribir("evento", t, evento=tipo, dato=dato)

    def _entrar_seguro(self, t: float, motivo: str) -> None:
        if self.modo == "SEGURO":
            return
        self.modo, self.t_entrada_seguro = "SEGURO", t
        self.entradas_seguro += 1
        self._evento(t, "ENTRADA_SEGURO")
        self.traza.escribir("modo", t, modo="SEGURO", motivo=motivo)
        if self.pase is not None and self.carga_util_en_pase:
            self.carga_util_en_pase = False
            self.cm5.apagar(t)
            if self.fase == "lora":
                self.rf, self.fase = None, "solo_ttc"

    def _muestra(self, t: float) -> MuestraHK:
        s, eps = self.planta, self.cfg["eps"]
        return MuestraHK(t, s.soc, 6.0 + 2.4 * s.soc, max(0.0, s.medir(s.p_gen)), s.medir(s.p_carga),
                         s.temp_bat + s.rng.gauss(0, 0.2), s.calentador, s.luz, s.lcl_adcs,
                         eps["adcs_w"] / 5.0 if s.lcl_adcs else 0.0, self.modo)

    # ---------- pase ----------
    def _iniciar_pase(self, p: Pase, t: float) -> None:
        self.pase, self.fase, self.fin_pase = p, "preparacion", p.los
        self._subida_hecha = self._bajada_hecha = False
        self._informe, self._wh_pase = None, 0.0
        s, o = self.planta, self.p
        salud = s.soc >= o["soc_min_carga_util"] and o["temp_min_c"] <= s.temp_bat <= o["temp_max_c"]
        self.carga_util_en_pase = False
        motivo = ""
        if self.modo == "SEGURO":
            motivo = "en modo seguro: solo TTC"
        elif not self._pase_util(p):
            motivo = "pase corto: solo TTC"
        elif not salud:
            motivo = "comprobación de salud fallida"
            self._entrar_seguro(t, motivo)
        else:
            self.modo = "NOMINAL"
            self.carga_util_en_pase = True
            self.cm5.encender(t)
        self.traza.escribir("pase", t, fase="inicio", aos=p.aos, los=p.los, elev_max=p.elev_max_deg,
                            soc=round(s.soc, 3), carga_util=self.carga_util_en_pase, motivo=motivo)
        self._resumen = {"aos": p.aos, "los": p.los, "soc_inicio": round(s.soc, 4),
                         "carga_util": self.carga_util_en_pase, "motivo": motivo}

    def _bajada(self, t: float) -> None:
        """Fin de la ventana de bajada TTC: lo que cabe va a tierra."""
        tt = self.cfg["ttc"]
        presupuesto = int(tt["tasa_bps"] / 8 * self.pp["bajada_ttc_s"] * tt["eficiencia"]) - tt["baliza_bytes"]
        muestras, eventos = self.hk[self._i_tierra:], self.eventos[self._e_tierra:]
        self._i_tierra, self._e_tierra = len(self.hk), len(self.eventos)
        self.bytes_generados += len(muestras) * BYTES_MUESTRA + len(eventos) * BYTES_EVENTO
        inf_bytes = 0
        if self._informe is not None:
            inf_bytes = len(self._informe.a_bytes(self.cfg["autonomia"]["informe_max_bytes"]))
            self.bytes_informe_max = max(self.bytes_informe_max, inf_bytes)
        r = self.tierra.recibir(t, presupuesto, muestras, eventos, self._informe, inf_bytes, self._ventana)
        self._ventana = None
        self._resumen.update(bajada=r)
        self.traza.escribir("bajada", t, **r, informe_bytes=inf_bytes)

    def _subida(self, t: float) -> None:
        while self.telecomandos and self.telecomandos[0]["t"] <= t:
            tc = self.telecomandos.pop(0)
            if tc["comando"] == "AUTONOMIA_MODO":
                self.autonomia_modo = tc["valor"]
                self.cm5.servicio.fijar_modo(tc["valor"])
            self.traza.escribir("telecomando", t, comando=tc["comando"], valor=tc.get("valor"), enviado=tc["t"])
        s, o = self.planta, self.p
        if (self.modo == "SEGURO" and o["tierra_sale_de_seguro"] and s.soc >= o["soc_salida_seguro"]
                and o["temp_min_c"] <= s.temp_bat <= o["temp_max_c"]
                and t - self.t_entrada_seguro >= o["permanencia_seguro_s"]):
            self.modo = "ESPERA"
            self._evento(t, "SALIDA_SEGURO")
            self.traza.escribir("modo", t, modo="ESPERA", motivo="telecomando de tierra")

    def _terminar_pase(self, t: float) -> None:
        self.chatbot.cerrar()
        self.cm5.apagar(t)
        self.rf = None
        self.planta.ttc_tx = False
        if self.modo == "NOMINAL":
            self.modo = "ESPERA"
        self._resumen.update(fin=t, cerrado_antes=t < self.pase.los - 1, soc_fin=round(self.planta.soc, 4),
                             wh_carga_util=round(self._wh_pase, 4))
        self.resumen_pases.append(self._resumen)
        self.traza.escribir("pase", t, fase="fin", **{k: v for k, v in self._resumen.items() if k != "bajada"})
        self._ultimo_aos = self.pase.aos
        self.pase, self.fase = None, None

    def _avanzar_pase(self, t: float) -> None:
        pp = self.pp
        if self.pase is None:
            for p in self.ef.siguientes_pases(t - pp["t1_s"] - self.dt, 2):
                if p.aos > self._ultimo_aos and p.aos - pp["t1_s"] <= t < p.los:
                    self._iniciar_pase(p, t)
                    break
            if self.pase is None:
                return
        p = self.pase
        if self.fase == "preparacion" and t >= p.aos:
            self.fase, self.rf = "ttc", "ttc"
            self.planta.ttc_tx = True
        if self.fase == "ttc":
            if not self._subida_hecha and t >= p.aos + pp["subida_s"]:
                self._subida_hecha = True
                self._subida(t)
            if not self._bajada_hecha and t >= p.aos + pp["bajada_ttc_s"]:
                self._bajada_hecha = True
                self._bajada(t)
            if t >= p.aos + pp["lora_s"]:
                self.planta.ttc_tx = False
                if self.carga_util_en_pase and self.cm5.encendida:
                    self.fase, self.rf = "lora", "lora"
                    self.chatbot.abrir(t)
                    self._resumen["lora_abierto"] = t
                else:
                    self.fase, self.rf = "solo_ttc", None
        if self.fase == "lora" and t >= self.fin_pase - pp["t2_s"]:
            self.chatbot.cerrar_admision()
        if t >= self.fin_pase:
            self._terminar_pase(t)

    # ---------- paso ----------
    def paso(self, t: float) -> None:
        s = self.planta
        if s.corte:
            if not self._en_corte:
                self._en_corte, self._t_corte = True, t
                self.cortes += 1
                if self.pase is not None:
                    self._terminar_pase(t)
                elif self.cm5.encendida:
                    self.cm5.apagar(t)
            return
        if self._en_corte:   # vuelve la alimentación: el OBC arranca en modo seguro
            self._en_corte = False
            self._evento(t, "CORTE_SUBTENSION", int(t - self._t_corte))
            self.modo = "ESPERA"
            self._entrar_seguro(t, "arranque tras corte por subtensión")

        while self.seu and self.seu[0] <= t:
            self.seu.pop(0)
            self._evento(t, "REINICIO_OBC")
            self.modo = "ESPERA"
            self._entrar_seguro(t, "reinicio del OBC (SEU)")

        self.hk.append(self._muestra(t))

        o = self.p
        if s.soc < o["soc_seguro"]:
            self._entrar_seguro(t, f"SoC {s.soc:.0%} < {o['soc_seguro']:.0%}")
        elif not (o["temp_min_c"] <= s.temp_bat <= o["temp_max_c"]):
            self._entrar_seguro(t, f"temperatura de batería {s.temp_bat:.1f} ºC")
        if self.modo == "SEGURO":
            self.tiempo_seguro_s += self.dt

        if self.cm5.encendida and self.cm5.colgada and t - self.cm5.t_ultimo_latido >= self.cfg["carga_util"]["watchdog_cm5_s"]:
            self._evento(t, "WATCHDOG_CM5")
            self.cm5.reiniciar(t)

        self._avanzar_pase(t)
        if self.pase is not None:
            self._wh_pase += s.carga_util_w * self.dt / 3600
        if s.ttc_tx and s.lora_tx:
            self.tx_simultaneas += 1
