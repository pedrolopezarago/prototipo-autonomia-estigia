"""Modelo simple del satélite: estado de los subsistemas y su evolución paso a paso.

Incluye la capa L1 (controladores deterministas que el LLM nunca toca directamente):
control de actitud hacia el modo pedido, termostato del calentador y corte por subtensión.
Los números son de orden de magnitud de un CubeSat 3U, no de Estigia: se ajustan cuando
haya presupuestos reales de potencia y térmicos.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .orbita import Efemerides

MODOS_ADCS = ("sun_pointing", "nadir", "target_pointing", "desaturacion")

# Fracción de la potencia solar máxima según hacia dónde apunta el satélite
FACTOR_SOLAR_MODO = {"sun_pointing": 1.0, "desaturacion": 0.7, "nadir": 0.45, "target_pointing": 0.5}
MB_IMAGEN = 20.0


@dataclass
class EPS:
    capacidad_wh: float = 30.0
    carga_wh: float = 21.0
    potencia_solar_w: float = 18.0
    factor_solar: float = 1.0      # <1 si un panel se degrada
    corte_subtension: bool = False
    balance_w: float = 0.0

    @property
    def soc(self) -> float:
        return self.carga_wh / self.capacidad_wh


@dataclass
class ADCS:
    modo: str = "sun_pointing"
    error_deg: float = 5.0
    momento: float = 0.1           # momento de las ruedas, 1.0 = saturadas
    ruedas_ok: bool = True


@dataclass
class Comms:
    tx_on: bool = False
    operativo: bool = True
    recuperable: bool = True


@dataclass
class Imagen:
    objetivo: str
    t: float
    buena: bool
    mb_pendientes: float = MB_IMAGEN


@dataclass
class OBDH:
    capacidad_mb: float = 512.0
    cola: list[Imagen] = field(default_factory=list)  # pendientes de descargar
    reinicios: int = 0

    @property
    def usado_mb(self) -> float:
        return sum(i.mb_pendientes for i in self.cola)


@dataclass
class Termico:
    temp_bateria: float = 15.0
    consigna: float = 5.0
    calentador_on: bool = False
    calentador_ok: bool = True


@dataclass
class Payload:
    on: bool = False
    operativo: bool = True
    recuperable: bool = True


@dataclass
class Satelite:
    t: float = 0.0
    eps: EPS = field(default_factory=EPS)
    adcs: ADCS = field(default_factory=ADCS)
    comms: Comms = field(default_factory=Comms)
    obdh: OBDH = field(default_factory=OBDH)
    termico: Termico = field(default_factory=Termico)
    payload: Payload = field(default_factory=Payload)
    modo_seguro: bool = False
    t_entrada_modo_seguro: float = 0.0
    imagenes: list[Imagen] = field(default_factory=list)       # todas las capturadas
    descargadas: list[Imagen] = field(default_factory=list)
    descargado_mb: float = 0.0


@dataclass
class Fallo:
    t: float
    tipo: str
    valor: float = 0.0
    recuperable: bool = True


class Planta:
    def __init__(self, ef: Efemerides, fallos: list[Fallo] | None = None, dt: float = 10.0,
                 tasa_downlink_mb_s: float = 0.2, carga_inicial: float = 0.7):
        self.ef = ef
        self.dt = dt
        self.tasa = tasa_downlink_mb_s
        self.fallos = sorted(fallos or [], key=lambda f: f.t)
        self.sat = Satelite()
        self.sat.eps.carga_wh = self.sat.eps.capacidad_wh * carga_inicial
        self._energia_extra_wh = 0.0

    # --- consumo externo (el computador del operador) ---
    def consumir(self, wh: float) -> None:
        self._energia_extra_wh += wh

    def cargas_w(self) -> float:
        s = self.sat
        w = 1.0 + 1.0 + 0.3 + 2.0  # OBC, ADCS, receptor, computador de IA en reposo
        w += 0.5 if s.adcs.modo == "desaturacion" else 0.0
        w += 5.0 if s.comms.tx_on else 0.0
        w += 4.0 if s.payload.on else 0.0
        w += 3.0 if s.termico.calentador_on else 0.0
        return w

    def _aplicar_fallos(self) -> list[str]:
        eventos = []
        while self.fallos and self.fallos[0].t <= self.sat.t:
            f = self.fallos.pop(0)
            s = self.sat
            if f.tipo == "rueda_bloqueada":
                s.adcs.ruedas_ok = False
            elif f.tipo == "panel_degradado":
                s.eps.factor_solar = f.valor
            elif f.tipo == "bateria_degradada":
                s.eps.capacidad_wh *= f.valor
                s.eps.carga_wh = min(s.eps.carga_wh, s.eps.capacidad_wh)
            elif f.tipo == "transmisor_caido":
                s.comms.operativo, s.comms.recuperable, s.comms.tx_on = False, f.recuperable, False
            elif f.tipo == "payload_colgado":
                s.payload.operativo, s.payload.recuperable, s.payload.on = False, f.recuperable, False
            elif f.tipo == "calentador_caido":
                s.termico.calentador_ok = False
            elif f.tipo == "seu_obc":
                # Reinicio del OBC: arranca en modo seguro con todo lo no esencial apagado
                s.obdh.reinicios += 1
                self.entrar_modo_seguro()
            else:
                raise ValueError(f"fallo desconocido: {f.tipo}")
            eventos.append(f"fallo:{f.tipo}")
        return eventos

    def entrar_modo_seguro(self) -> None:
        s = self.sat
        if not s.modo_seguro:
            s.t_entrada_modo_seguro = s.t
        s.modo_seguro = True
        s.adcs.modo = "sun_pointing"
        s.payload.on = False
        s.comms.tx_on = False
        s.termico.consigna = 5.0

    def paso(self) -> list[str]:
        s, dt, ef = self.sat, self.dt, self.ef
        k = dt / 10.0  # las constantes están pensadas para pasos de 10 s
        eventos = self._aplicar_fallos()
        eclipse = ef.en_eclipse(s.t)

        # ADCS (L1): converge hacia el error propio del modo pedido
        a = s.adcs
        if a.ruedas_ok and a.momento < 1.0:
            objetivo = {"sun_pointing": 1.0, "nadir": 0.5, "target_pointing": 0.3, "desaturacion": 5.0}[a.modo]
        else:
            objetivo = 10.0 if a.modo in ("sun_pointing", "desaturacion") else 25.0  # solo magnetopares
        a.error_deg += (objetivo - a.error_deg) * min(1.0, 0.3 * k)
        a.momento += {"sun_pointing": 0.001, "nadir": 0.004, "target_pointing": 0.004,
                      "desaturacion": -0.03}[a.modo] * k
        a.momento = max(0.0, a.momento)
        if a.ruedas_ok and a.momento >= 1.0:
            a.error_deg = min(90.0, a.error_deg + 3.0 * k)

        # Térmico (L1): termostato con histéresis de 1 ºC
        t_ = s.termico
        if t_.calentador_ok and not s.eps.corte_subtension:
            if t_.temp_bateria < t_.consigna:
                t_.calentador_on = True
            elif t_.temp_bateria > t_.consigna + 1.0:
                t_.calentador_on = False
        else:
            t_.calentador_on = False
        dT = (-0.08 if eclipse else 0.05) + (0.12 if t_.calentador_on else 0.0)
        dT += (0.02 if s.payload.on else 0.0) + (0.01 if s.comms.tx_on else 0.0)
        dT -= 0.002 * (t_.temp_bateria - 10.0)
        t_.temp_bateria += dT * k

        # EPS
        e = s.eps
        gen = 0.0 if eclipse else e.potencia_solar_w * e.factor_solar * FACTOR_SOLAR_MODO[a.modo]
        if a.error_deg > 20:
            gen *= 0.5
        e.balance_w = gen - self.cargas_w()
        e.carga_wh += e.balance_w * dt / 3600.0 - self._energia_extra_wh
        self._energia_extra_wh = 0.0
        e.carga_wh = max(0.0, min(e.capacidad_wh, e.carga_wh))
        if not e.corte_subtension and e.soc < 0.05:
            e.corte_subtension = True
            s.payload.on = s.comms.tx_on = False
            eventos.append("corte_subtension")
        elif e.corte_subtension and e.soc > 0.20:
            e.corte_subtension = False
            eventos.append("fin_corte_subtension")

        # Comunicaciones: descarga FIFO durante el pase
        c = s.comms
        if c.tx_on and c.operativo and ef.pase_activo(s.t) and a.error_deg < 30:
            presupuesto = self.tasa * dt
            while presupuesto > 0 and s.obdh.cola:
                img = s.obdh.cola[0]
                bajado = min(presupuesto, img.mb_pendientes)
                img.mb_pendientes -= bajado
                presupuesto -= bajado
                s.descargado_mb += bajado
                if img.mb_pendientes <= 1e-9:
                    s.descargadas.append(s.obdh.cola.pop(0))
                    eventos.append(f"imagen_descargada:{img.objetivo}")

        s.t += dt
        return eventos

    def capturar(self, objetivo: str) -> Imagen:
        s = self.sat
        img = Imagen(objetivo, s.t, buena=s.adcs.error_deg <= 2.0)
        s.imagenes.append(img)
        s.obdh.cola.append(img)
        return img
