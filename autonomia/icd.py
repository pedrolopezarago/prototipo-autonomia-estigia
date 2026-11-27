"""Mensajes entre el OBC y la CM5: borrador del ICD propuesto a FSW (docs/icd.md).

Cada mensaje tiene un tamaño en bytes calculado con struct, para dimensionar el
volcado por CAN y el informe que va en la ráfaga del AOS. El formato concreto lo
cierra FSW; lo que importa aquí son los campos y el orden de magnitud del tamaño.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# Muestra de housekeeping: t, soc, v_bat, p_gen, p_carga, t_bat, flags, i_adcs, modo
FMT_MUESTRA = "<IHHHHhBHB"
BYTES_MUESTRA = struct.calcsize(FMT_MUESTRA)
FMT_EVENTO = "<IBH"
BYTES_EVENTO = struct.calcsize(FMT_EVENTO)
FMT_ANOMALIA = "<BBIHBhh"
BYTES_ANOMALIA = struct.calcsize(FMT_ANOMALIA)
FMT_CABECERA_INFORME = "<IBBB"
BYTES_CABECERA_INFORME = struct.calcsize(FMT_CABECERA_INFORME)

MODOS = ("INICIALIZACION", "SEGURO", "ESPERA", "NOMINAL")
MODOS_AUTONOMIA = ("OFF", "SOMBRA", "ACTIVA")
EVENTOS = ("REINICIO_OBC", "ENTRADA_SEGURO", "SALIDA_SEGURO", "WATCHDOG_CM5", "CORTE_SUBTENSION")
TIPOS_ANOMALIA = ("soc_bajo", "temperatura_bateria", "lcl_disparo", "generacion_baja",
                  "calentador_excesivo", "reinicio_obc", "entrada_seguro", "watchdog_cm5",
                  "corte_subtension")
SUBSISTEMAS = ("EPS", "TCS", "ADCS", "OBC", "PL")
PETICIONES = ("CERRAR_PASE", "AVISO_ANOMALIA", "PRIORIZAR_BAJADA")
# RESPUESTA_PETICION (OBC → CM5): el árbitro devuelve uno de estos por cada petición.
# "no_entregada" lo pone la CM5 si se apaga antes de poder enviarla.
RESULTADOS = ("aceptada", "registrada", "ignorada_sombra", "rechazada_off", "rechazada_sin_pase",
              "rechazada_datos", "rechazada_desconocida", "no_entregada")
# Recomendaciones del agente a tierra: 1 B cada una en el informe
RECOMENDACIONES = ("REVISAR_PANELES", "REVISAR_TERMICO", "REVISAR_ADCS", "REVISAR_OBC", "REVISAR_CM5",
                   "DESCARGAR_HK_COMPLETO", "REDUCIR_TRAFICO_LORA", "AMPLIAR_T1")


@dataclass(frozen=True)
class MuestraHK:
    t: float
    soc: float
    v_bat: float
    p_gen: float
    p_carga: float
    t_bat: float
    calentador: bool
    luz: bool            # fotodiodos de los paneles
    lcl_adcs: bool
    i_adcs: float
    modo: str


@dataclass(frozen=True)
class Evento:
    t: float
    tipo: str
    dato: int = 0


@dataclass
class Volcado:
    """VOLCADO_HK: registro completo desde el último volcado a la CM5."""
    muestras: list[MuestraHK]
    eventos: list[Evento]

    @property
    def bytes(self) -> int:
        return len(self.muestras) * BYTES_MUESTRA + len(self.eventos) * BYTES_EVENTO


@dataclass(frozen=True)
class MensajeEfemerides:
    """EFEMERIDES: lo que ya tiene el planificador de pases del OBC."""
    pases: tuple[tuple[float, float], ...]    # (aos, los) de los pases siguientes
    fraccion_eclipse: float


@dataclass(frozen=True)
class TelemetriaViva:
    t: float
    soc: float
    p_gen: float
    p_carga: float
    t_bat: float
    luz: bool


@dataclass(frozen=True)
class Anomalia:
    tipo: str
    subsistema: str
    t_ini: float
    t_fin: float
    severidad: int        # 1 informativa, 2 aviso, 3 alta
    valor: float          # medido
    referencia: float     # límite o valor esperado

    def a_bytes(self) -> bytes:
        dur = int(min(65535, max(0, self.t_fin - self.t_ini)))
        return struct.pack(FMT_ANOMALIA, TIPOS_ANOMALIA.index(self.tipo), SUBSISTEMAS.index(self.subsistema),
                           int(self.t_ini), dur, self.severidad,
                           int(max(-32768, min(32767, round(self.valor * 100)))),
                           int(max(-32768, min(32767, round(self.referencia * 100)))))


@dataclass
class Informe:
    """INFORME_AOS: estructurado y compacto; el texto es opcional."""
    t: float
    completo: bool
    cobertura: float                  # fracción del volcado analizada
    anomalias: list[Anomalia] = field(default_factory=list)
    texto: str | None = None
    recomendaciones: list[str] = field(default_factory=list)   # códigos de RECOMENDACIONES

    def a_bytes(self, max_bytes: int | None = None) -> bytes:
        ordenadas = sorted(self.anomalias, key=lambda a: (-a.severidad, a.t_ini))
        cuerpo = b"".join(a.a_bytes() for a in ordenadas)
        recs = bytes(RECOMENDACIONES.index(r) for r in self.recomendaciones)
        texto = (self.texto or "").encode()
        if max_bytes is not None:
            libre = max_bytes - BYTES_CABECERA_INFORME - 1
            n = max(0, min(len(ordenadas), libre // BYTES_ANOMALIA))
            cuerpo = cuerpo[:n * BYTES_ANOMALIA]
            recs = recs[:max(0, libre - len(cuerpo))]
            texto = texto[:max(0, libre - len(cuerpo) - len(recs))]
        cab = struct.pack(FMT_CABECERA_INFORME, int(self.t), int(self.completo),
                          int(round(self.cobertura * 100)), len(cuerpo) // BYTES_ANOMALIA)
        return cab + cuerpo + bytes([len(recs)]) + recs + texto


@dataclass(frozen=True)
class Peticion:
    tipo: str             # uno de PETICIONES
    t: float              # cuándo llega al OBC
    motivo: str
    datos: dict | None = None      # PRIORIZAR_BAJADA: {"t_ini", "t_fin"}
    origen: str = "reglas"         # reglas | agente | suelo
