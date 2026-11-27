"""Gemelo congelado: corre la simulación hasta un momento de un pase y expone ese
estado por MCP, para conectar cualquier cliente (Claude Desktop, Claude Code, un
agente con Ollama en una máquina con GPU) y probar las herramientas a mano.

  python -m autonomia mcp --escenario escenarios/lcl_entre_pases.toml --pase 1 --momento informe

Momentos:
  informe     la CM5 acaba de arrancar en AOS−t1 y tiene el volcado completo;
  vigilancia  30 s después de abrir LoRa, con la previsión de energía en marcha.

Las acciones van al árbitro del OBC simulado al momento y devuelven su resultado.
El reloj no avanza: es una foto para probar herramientas, no una simulación en vivo.
"""
from __future__ import annotations

from ..analisis import detectar, factor_generacion
from ..evaluar import cargar_escenario
from ..icd import Informe, Volcado
from ..mision import Mision
from ..traza import Traza
from .fabrica import crear_servidor


def congelar(cfg: dict, esc: dict, pase: int, momento: str, modo: str | None = None):
    m = Mision(cfg, esc, traza=Traza(None))
    utiles = m._pases_utiles()
    if pase >= len(utiles):
        raise ValueError(f"el escenario tiene {len(utiles)} pases útiles")
    aos = utiles[pase].aos

    def parar(mi: Mision, t: float) -> bool:
        o = mi.obc
        if o.pase is None or o.pase.aos != aos:
            return False
        if momento == "informe":
            return mi.cm5.encendida and t >= mi.cm5.t_listo
        return o.fase == "lora" and t >= mi.obc._resumen.get("lora_abierto", 1e18) + 30

    t = m.avanzar_hasta(m.duracion, parar)
    o, srv = m.obc, m.servicio
    if o.pase is None or o.pase.aos != aos:
        raise RuntimeError("no se llegó al momento pedido (¿pase sin carga útil o en modo seguro?)")
    if modo:
        o.autonomia_modo = modo
        srv.fijar_modo(modo)
    efem = o.efemerides_msg(t)
    entorno = {"efemerides": efem, "aos": o.pase.aos, "fase": o.fase, "modo_obc": o.modo,
               "tv": o.telemetria_viva(t), "fin_pase": o.fin_pase}
    extra = {}
    if momento == "informe":
        v = Volcado(o.hk[o._i_cm5:], o.eventos[o._e_cm5:])      # sin consumirlo
        srv._volcado, srv._anomalias = v, detectar(v.muestras, v.eventos, srv.p)
        f = factor_generacion(v.muestras, srv.p)
        srv.factor_gen = f if f is not None else srv.factor_gen
        extra = {"informe": Informe(t, True, 1.0, list(srv._anomalias)), "limite": o.pase.aos}
    else:
        srv._volcado = m.cm5.volcados[-1] if m.cm5.volcados else None
        srv._anomalias = detectar(srv._volcado.muestras, srv._volcado.eventos, srv.p) if srv._volcado else []
    ctx = srv.contexto(t, momento, entorno, **extra)
    def emitir(pet):
        srv.registrar(pet)
        res = o.peticion(pet, t)
        srv.resolver(pet, res, t)
        return res
    ctx.emitir = emitir
    servidor = crear_servidor(cfg["agente"])
    servidor.ctx = ctx
    return m, servidor


def gemelo(cfg: dict, ruta_escenario: str, pase: int, momento: str, modo: str | None = None):
    return congelar(cfg, cargar_escenario(ruta_escenario), pase, momento, modo)
