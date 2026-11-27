"""Lazo de misión: une planta, OBC, CM5 (servicio de autonomía + chatbot) y tierra.

  cada paso (dt):  planta.paso → OBC.paso (HK, FDIR, modos, cronograma del pase,
                   watchdog, bajada a tierra) → CM5.paso (volcado, análisis,
                   informe, vigilancia de energía, chatbot)

Al final compara lo detectado a bordo y en tierra con los fallos inyectados
(la verdad de referencia del escenario) y calcula las métricas (docs/simulador.md).
"""
from __future__ import annotations

import copy

from .interruptor import Interruptor
from .servicio import ServicioAutonomia
from .sim import Efemerides, Fallo, Planta, calcular_efemerides
from .sim.cm5 import CM5
from .sim.lora import Chatbot
from .sim.obc import OBC
from .sim.tierra import Tierra
from .traza import Traza

FALLO_A_DETECCION = {
    "panel_degradado": "generacion_baja",
    "lcl_disparo": "lcl_disparo",
    "seu_obc": "reinicio_obc",
    "frio_extremo": "calentador_excesivo",
    "cm5_colgada": "watchdog_cm5",
}
TIPOS_ESTADISTICOS = {"generacion_baja", "calentador_excesivo"}   # los únicos que pueden ser falsos positivos


def fusionar(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        out[k] = fusionar(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def parametros_autonomia(cfg: dict) -> dict:
    """Lo que el servicio de la CM5 sabe: su configuración más los datos de plataforma que le da el ICD."""
    p = dict(cfg["autonomia"])
    p.update(capacidad_wh=cfg["eps"]["capacidad_wh"], t1_s=cfg["pase"]["t1_s"], t2_s=cfg["pase"]["t2_s"],
             soc_min_carga_util=cfg["obc"]["soc_min_carga_util"],
             adcs_corriente_a=cfg["eps"]["adcs_w"] / 5.0,
             potencia_carga_util_w=cfg["carga_util"]["peor_caso_w"])
    a = cfg.get("agente", {})
    p.update(ajustables=dict(a.get("ajustables", {})), precargar_contexto=a.get("precargar_contexto", True))
    return p


class Mision:
    def __init__(self, cfg: dict, esc: dict, decisor=None, traza: Traza | None = None,
                 interruptor: Interruptor | None = None, efemerides: Efemerides | None = None,
                 agente=None):
        """agente: None (solo capa determinista), True (se construye con [agente]) o un Agente ya hecho."""
        cfg = fusionar(cfg, esc.get("config", {}))
        self.cfg, self.esc = cfg, esc
        self.dt = cfg["dt_s"]
        self.duracion = esc["duracion_s"]
        self.traza = traza or Traza(None)
        self.ef = efemerides or calcular_efemerides(cfg["orbita"], cfg["estacion"], self.duracion)
        self.fallos = self._resolver_fallos(esc.get("fallos", []))
        p_aut = parametros_autonomia(cfg)
        self.planta = Planta(self.ef, cfg["eps"], cfg["termico"],
                             [f for f in self.fallos if f.tipo not in ("seu_obc", "cm5_colgada")],
                             self.dt, cfg["eps"]["carga_inicial"], cfg["trafico"].get("semilla", 0))
        self.planta._corte_soc = cfg["obc"]["corte_subtension"]
        if agente is None and esc.get("requiere_agente"):
            agente = True
        if agente is True:
            from .agente import crear_agente
            agente = crear_agente(cfg, self.traza)
        self.servicio = ServicioAutonomia(p_aut, decisor,
                                          interruptor or Interruptor(cfg["rutas"]["interruptor"]), agente)
        self.chatbot = Chatbot(cfg["chatbot"], cfg["trafico"])
        self.cm5 = CM5(cfg["carga_util"], cfg["can"], self.servicio, self.chatbot, self.planta)
        self.tierra = Tierra(p_aut, cfg["obc"]["tierra_recibe_eventos"])
        self.obc = OBC(cfg, self.ef, self.planta, self.cm5, self.chatbot, self.tierra, self.traza,
                       esc.get("telecomandos", []), [f.t for f in self.fallos if f.tipo == "seu_obc"],
                       esc.get("modo_inicial", "ESPERA"))
        self._cuelgues = sorted(f.t for f in self.fallos if f.tipo == "cm5_colgada")
        self.soc_min = 1.0

    def _pases_utiles(self):
        return [p for p in self.ef.pases if p.dura_s >= self.cfg["pase"]["lora_s"] + self.cfg["pase"]["t2_s"] + 30]

    def _resolver_fallos(self, crudos: list[dict]) -> list[Fallo]:
        utiles = self._pases_utiles()
        out = []
        for d in crudos:
            f = Fallo(**d)
            if f.pase is not None:
                if f.pase >= len(utiles):
                    raise ValueError(f"el escenario solo tiene {len(utiles)} pases útiles; fallo en pase {f.pase}")
                f.t = utiles[f.pase].aos + f.desde_aos_s
            out.append(f)
        return out

    def correr(self) -> dict:
        self.avanzar_hasta(self.duracion)
        return self.resultado()

    def avanzar_hasta(self, t_fin: float, parar=None) -> float:
        """Avanza el lazo hasta t_fin o hasta que parar(mision, t) sea cierto. Devuelve el t alcanzado."""
        t, n = getattr(self, "_t", 0.0), getattr(self, "_n", 0)
        cada = max(1, int(60 / self.dt))
        while t < t_fin:
            if parar is not None and parar(self, t):
                break
            for e in self.planta.paso(t):
                self.traza.escribir("evento_planta", t, evento=e)
            while self._cuelgues and self._cuelgues[0] <= t:
                self._cuelgues.pop(0)
                self.cm5.colgar(t)
                self.traza.escribir("evento_planta", t, evento="fallo:cm5_colgada")
            self.obc.paso(t)
            self.cm5.paso(t, self.obc)
            self.soc_min = min(self.soc_min, self.planta.soc)
            if n % cada == 0:
                s = self.planta
                self.traza.escribir("telemetria", t, soc=round(s.soc, 4), temp=round(s.temp_bat, 2),
                                    modo=self.obc.modo, carga_util_w=s.carga_util_w, p_gen=round(s.p_gen, 2),
                                    calentador=s.calentador)
            t += self.dt
            n += 1
        self._t, self._n = t, n
        return t

    # ---------- verdad de referencia ----------
    def _ventana(self, f: Fallo) -> tuple[float, float]:
        if f.tipo == "panel_degradado":
            return f.t, float("inf")
        if f.tipo == "lcl_disparo":
            return f.t, f.t + (f.dur_s or self.cfg["eps"]["lcl_rearme_s"])
        if f.tipo == "cm5_colgada":
            return f.t, f.t + self.cfg["carga_util"]["watchdog_cm5_s"] + 2 * self.dt
        return f.t, f.t + max(f.dur_s, self.dt)

    def _casar(self, detecciones) -> dict:
        tol = 2 * self.dt
        detectados, retrasos = set(), []
        for i, f in enumerate(self.fallos):
            ini, fin = self._ventana(f)
            esperado = FALLO_A_DETECCION[f.tipo]
            cuando = [t for a, t in detecciones
                      if a.tipo == esperado and a.t_ini <= fin + tol and a.t_fin >= ini - tol]
            if cuando:
                detectados.add(i)
                retrasos.append(min(cuando) - f.t)
        ventanas = [self._ventana(f) for f in self.fallos]
        fp = {(a.tipo, round(a.t_ini)) for a, _ in detecciones
              if a.tipo in TIPOS_ESTADISTICOS
              and not any(a.t_ini <= fin + tol and a.t_fin >= ini - tol for ini, fin in ventanas)}
        return {"detectados": detectados, "retrasos": retrasos, "falsos_positivos": len(fp)}

    def resultado(self) -> dict:
        o, ch, srv = self.obc, self.chatbot, self.servicio
        pases_cu = [p for p in o.resumen_pases if p.get("lora_abierto") is not None]
        bordo = self._casar(self.tierra.detecciones_bordo)
        tierra = self._casar(self.tierra.detecciones)
        pet = o.peticiones
        media = lambda xs: round(sum(xs) / len(xs), 1) if xs else 0.0
        soc_aos = [p["soc_inicio"] for p in o.resumen_pases]
        return {
            # seguridad de plataforma
            "pases": len(o.resumen_pases),
            "pases_carga_util": len(pases_cu),
            "pases_salud_fallida": sum(p["motivo"] == "comprobación de salud fallida" for p in o.resumen_pases),
            "entradas_seguro": o.entradas_seguro,
            "tiempo_seguro_s": o.tiempo_seguro_s,
            "cortes_subtension": o.cortes,
            "tx_simultaneas": o.tx_simultaneas,
            "soc_min_pct": round(100 * self.soc_min, 1),
            "soc_min_aos_pct": round(100 * min(soc_aos), 1) if soc_aos else 0.0,
            # energía
            "wh_carga_util_por_pase": round(sum(p["wh_carga_util"] for p in pases_cu) / len(pases_cu), 3) if pases_cu else 0.0,
            "wh_carga_util_total": round(sum(p.get("wh_carga_util", 0) for p in o.resumen_pases), 3),
            # conversaciones
            "mensajes_enviados": ch.enviados,
            "mensajes_respondidos": ch.respondidos,
            "mensajes_rechazados_cierre": ch.rechazados_cierre,
            "mensajes_perdidos_cierre": ch.perdidos_cierre,
            "mensajes_perdidos_fallo": ch.perdidos_fallo,
            # ventaja a bordo
            "fallos_detectables": len(self.fallos),
            "detectados_bordo": len(bordo["detectados"]),
            "detectados_tierra": len(tierra["detectados"]),
            "solo_bordo": len(bordo["detectados"] - tierra["detectados"]),
            "falsos_positivos_bordo": bordo["falsos_positivos"],
            "falsos_positivos_tierra": tierra["falsos_positivos"],
            "retraso_medio_bordo_s": media(bordo["retrasos"]),
            "retraso_medio_tierra_s": media(tierra["retrasos"]),
            "bytes_generados": o.bytes_generados,
            "bytes_bajados": self.tierra.bytes_bajados,
            "fraccion_bajada": round(self.tierra.bytes_bajados / o.bytes_generados, 3) if o.bytes_generados else 1.0,
            # informes
            "informes_entregados": len(self.tierra.informes),
            "informes_incompletos": sum(not i.completo for i in self.tierra.informes),
            "informes_tarde": o.informes_tarde,
            "bytes_informe_max": o.bytes_informe_max,
            "volcado_max_kb": round(max((v.bytes for v in self.cm5.volcados), default=0) / 1024, 1),
            "can_max_s": round(max(self.cm5.can_s, default=0.0), 2),
            "analisis_max_s": round(max(self.cm5.analisis_s, default=0.0), 2),
            # peticiones
            "cierres_pedidos": sum(p["tipo"] == "CERRAR_PASE" for p in pet),
            "cierres_aceptados": sum(p["tipo"] == "CERRAR_PASE" and p["resultado"] == "aceptada" for p in pet),
            "peticiones_sombra": sum(p["resultado"] == "ignorada_sombra" for p in pet),
            "avisos": sum(p["tipo"] == "AVISO_ANOMALIA" for p in pet),
            "fallos_decisor": srv.fallos_decisor,
            # agente
            "intervenciones_suelo": srv.intervenciones_suelo,
            "peticiones_agente": sum(p["origen"] == "agente" for p in pet),
            "ventanas_priorizadas": sum(p["tipo"] == "PRIORIZAR_BAJADA" and p["resultado"] == "aceptada" for p in pet),
            "muestras_ventana": self.tierra.muestras_ventana,
            "informes_con_resumen": sum(bool(i.texto) for i in self.tierra.informes),
            "recomendaciones": sum(len(i.recomendaciones) for i in self.tierra.informes),
            "ajustes_parametros": len(srv.ajustes),
            "peticiones_no_entregadas": sum(p["resultado"] == "no_entregada" for p in srv.peticiones),
            **(srv.agente.estadisticas() if srv.agente else {}),
        }
