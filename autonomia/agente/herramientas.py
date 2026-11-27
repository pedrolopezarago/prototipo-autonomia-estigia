"""Catálogo de herramientas del agente. Es lo que expone el servidor MCP.

Dos clases:
  - lectura: consultan el registro completo de a bordo, la previsión de energía, las
    efemérides, los procedimientos y la bitácora. No cambian nada.
  - acción: piden algo al OBC (cerrar el pase, avisar, priorizar la bajada) o cambian
    lo que la CM5 controla (resumen y recomendaciones del informe, parámetros
    ajustables, bitácora). Todas pasan por la guardia antes de ejecutarse.

Los cálculos los hace código determinista (analisis.py, energia.py): el LLM decide con
números que no inventa. Cada herramienta lleva su esquema JSON, que valida la guardia.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..energia import prever_soc
from ..icd import RECOMENDACIONES, TIPOS_ANOMALIA, Peticion
from .contexto import Contexto

CANALES = ("soc", "v_bat", "p_gen", "p_carga", "t_bat", "calentador", "luz", "i_adcs")
RUTA_PROCEDIMIENTOS = Path(__file__).with_name("procedimientos.md")


def _leer_procedimientos() -> dict[str, str]:
    temas, actual = {}, None
    for linea in RUTA_PROCEDIMIENTOS.read_text(encoding="utf-8").splitlines():
        if linea.startswith("# "):
            actual = linea[2:].strip()
            temas[actual] = ""
        elif actual:
            temas[actual] += linea + "\n"
    return {k: v.strip() for k, v in temas.items()}


PROCEDIMIENTOS = _leer_procedimientos()
MAX_BITACORA = 20


@dataclass(frozen=True)
class Herramienta:
    nombre: str
    descripcion: str
    esquema: dict
    accion: bool
    fn: Callable[[Contexto, dict], dict]
    comprobar: Callable[[Contexto, dict], str | None] | None = None


def _obj(props: dict | None = None, req: tuple = ()) -> dict:
    return {"type": "object", "properties": props or {}, "required": list(req), "additionalProperties": False}


def _texto(n: int, desc: str) -> dict:
    return {"type": "string", "maxLength": n, "description": desc}


def _r(x, n=3):
    return round(x, n) if isinstance(x, float) else x


# ---------------- lectura ----------------
def estado_satelite(ctx: Contexto, a: dict) -> dict:
    tv = ctx.tv
    out = {"t": round(ctx.ahora), "disparo": ctx.disparo, "modo_obc": ctx.modo_obc, "fase_pase": ctx.fase,
           "modo_autonomia": ctx.modo}
    if tv:
        out.update(soc=_r(tv.soc), p_gen_w=_r(tv.p_gen, 2), p_carga_w=_r(tv.p_carga, 2),
                   t_bateria_c=_r(tv.t_bat, 1), iluminado=tv.luz)
    if ctx.aos is not None:
        out["s_hasta_aos"] = round(ctx.aos - ctx.ahora)
    if ctx.fin_pase is not None:
        out["s_hasta_fin_pase"] = round(ctx.fin_pase - ctx.ahora)
    if ctx.limite is not None:
        out["s_para_cerrar_informe"] = round(ctx.limite - ctx.ahora)
    return out


def leer_telemetria(ctx: Contexto, a: dict) -> dict:
    if not ctx.volcado or not ctx.volcado.muestras:
        return {"error": "no hay volcado de housekeeping en esta activación"}
    canal = a["canal"]
    ms = [m for m in ctx.volcado.muestras
          if a.get("t_ini", -1e18) <= m.t <= a.get("t_fin", 1e18)]
    if not ms:
        return {"canal": canal, "n": 0}
    vals = [float(getattr(m, canal)) for m in ms]
    paso = max(1, -(-len(ms) // a.get("max_puntos", 30)))
    return {"canal": canal, "n": len(ms), "t_ini": round(ms[0].t), "t_fin": round(ms[-1].t),
            "min": _r(min(vals)), "max": _r(max(vals)), "media": _r(sum(vals) / len(vals)),
            "puntos": [[round(ms[i].t), _r(vals[i])] for i in range(0, len(ms), paso)]}


def listar_anomalias(ctx: Contexto, a: dict) -> dict:
    out = {"anomalias": [{"id": i, "tipo": x.tipo, "subsistema": x.subsistema, "t_ini": round(x.t_ini),
                          "dur_s": round(x.t_fin - x.t_ini), "severidad": x.severidad,
                          "valor": _r(x.valor), "referencia": _r(x.referencia)}
                         for i, x in enumerate(ctx.anomalias)]}
    if ctx.volcado:
        ms = ctx.volcado.muestras
        out["registro"] = {"muestras": len(ms), "eventos": len(ctx.volcado.eventos),
                           "t_ini": round(ms[0].t) if ms else None, "t_fin": round(ms[-1].t) if ms else None}
    if ctx.informe:
        out["cobertura_analisis"] = ctx.informe.cobertura
    return out


def listar_eventos(ctx: Contexto, a: dict) -> dict:
    ev = ctx.volcado.eventos if ctx.volcado else []
    return {"eventos": [{"t": round(e.t), "tipo": e.tipo, "dato": e.dato} for e in ev]}


def prever_energia(ctx: Contexto, a: dict) -> dict:
    prox = ctx.proximo_inicio()
    if ctx.tv is None or ctx.fin_pase is None or prox is None:
        return {"error": "faltan telemetría viva, fin de pase o efemérides"}
    prev = prever_soc(ctx.p, ctx.tv.soc, ctx.ahora, ctx.fin_pase, prox,
                      ctx.efemerides.fraccion_eclipse, ctx.factor_gen)
    if "cerrar_en_s" in a:
        coste = ctx.p["potencia_carga_util_w"] * a["cerrar_en_s"] / 3600 / ctx.p["capacidad_wh"]
        prev["soc_proximo_si_cierra_en"] = round(prev["soc_proximo_si_cierra"] - coste, 4)
    return prev


def proximos_pases(ctx: Contexto, a: dict) -> dict:
    if not ctx.efemerides:
        return {"pases": []}
    return {"pases": [{"aos_en_s": round(aos - ctx.ahora), "dura_s": round(los - aos)}
                      for aos, los in ctx.efemerides.pases],
            "fraccion_eclipse": round(ctx.efemerides.fraccion_eclipse, 3)}


def consultar_procedimiento(ctx: Contexto, a: dict) -> dict:
    return {"tema": a["tema"], "texto": PROCEDIMIENTOS[a["tema"]]}


def leer_bitacora(ctx: Contexto, a: dict) -> dict:
    return {"entradas": list(ctx.bitacora)}


def consultar_peticiones(ctx: Contexto, a: dict) -> dict:
    ultimas = ctx.peticiones[-a.get("ultimas", 10):]
    if a.get("solo_mias"):
        ultimas = [p for p in ctx.peticiones if p["origen"] == "agente"][-a.get("ultimas", 10):]
    return {"peticiones": [dict(p, hace_s=round(ctx.ahora - p["t"])) for p in ultimas],
            "nota": "pendiente = aún no ha llegado al OBC; no_entregada = la CM5 se apagó antes"}


# ---------------- acción ----------------
def _pedir(ctx: Contexto, tipo: str, motivo: str, datos: dict | None = None) -> dict:
    res = ctx.emitir(Peticion(tipo, ctx.ahora, motivo[:120], datos, origen="agente"))
    return {"estado": res, "nota": "petición al OBC; el OBC decide"}


def pedir_cierre_pase(ctx: Contexto, a: dict) -> dict:
    return _pedir(ctx, "CERRAR_PASE", a["motivo"])


def enviar_aviso(ctx: Contexto, a: dict) -> dict:
    return _pedir(ctx, "AVISO_ANOMALIA", f"{a['tipo']}/s{a['severidad']}: {a['motivo']}")


def priorizar_bajada(ctx: Contexto, a: dict) -> dict:
    return _pedir(ctx, "PRIORIZAR_BAJADA", a["motivo"], {"t_ini": a["t_ini"], "t_fin": a["t_fin"]})


def _comprobar_ventana(ctx: Contexto, a: dict) -> str | None:
    if a["t_fin"] <= a["t_ini"]:
        return "t_fin debe ser mayor que t_ini"
    if a["t_fin"] - a["t_ini"] > ctx.p["ventana_max_s"]:
        return f"ventana de {a['t_fin'] - a['t_ini']:.0f} s > ventana_max_s={ctx.p['ventana_max_s']:.0f}"
    ms = ctx.volcado.muestras if ctx.volcado else []
    if not ms or a["t_fin"] < ms[0].t or a["t_ini"] > ms[-1].t:
        return "la ventana no está en el registro de a bordo"
    return None


def _comprobar_informe(ctx: Contexto, a: dict) -> str | None:
    if ctx.informe is None:
        return "solo se puede tocar el informe al prepararlo, antes del AOS"
    if ctx.limite is not None and ctx.ahora > ctx.limite:
        return f"fuera de plazo: el informe cerró hace {ctx.ahora - ctx.limite:.0f} s"
    return None


def escribir_resumen(ctx: Contexto, a: dict) -> dict:
    ctx.informe.texto = a["texto"]
    return {"estado": "escrito", "bytes": len(a["texto"].encode())}


def recomendar_tierra(ctx: Contexto, a: dict) -> dict:
    if a["codigo"] not in ctx.informe.recomendaciones:
        ctx.informe.recomendaciones.append(a["codigo"])
    return {"estado": "añadida", "recomendaciones": list(ctx.informe.recomendaciones)}


def _comprobar_ajuste(ctx: Contexto, a: dict) -> str | None:
    lo, hi = ctx.p["ajustables"][a["nombre"]]
    if not lo <= a["valor"] <= hi:
        return f"{a['nombre']}={a['valor']} fuera del rango permitido [{lo}, {hi}]"
    return None


def ajustar_parametro(ctx: Contexto, a: dict) -> dict:
    anterior = ctx.p[a["nombre"]]
    if ctx.modo != "ACTIVA":
        return {"estado": "no_aplicado_sombra", "valor_actual": anterior}
    ctx.p[a["nombre"]] = a["valor"]
    ctx.ajustes.append({"t": ctx.ahora, "nombre": a["nombre"], "de": anterior, "a": a["valor"],
                        "motivo": a["motivo"]})
    return {"estado": "aplicado", "de": anterior, "a": a["valor"]}


def anotar_bitacora(ctx: Contexto, a: dict) -> dict:
    ctx.bitacora.append(f"t={round(ctx.ahora)} {a['texto']}")
    del ctx.bitacora[:-MAX_BITACORA]
    return {"estado": "anotada", "entradas": len(ctx.bitacora)}


def catalogo(ajustables: dict | None = None) -> list[Herramienta]:
    nombres_ajustables = sorted(ajustables or {"margen_soc": None})
    t_abs = {"type": "number", "description": "tiempo de misión en s (como en las anomalías)"}
    return [
        Herramienta("estado_satelite", "Estado actual: modo del OBC, fase del pase, SoC, potencias, "
                    "temperatura de batería y segundos hasta AOS o fin de pase.", _obj(), False, estado_satelite),
        Herramienta("listar_anomalias", "Anomalías que el detector determinista encontró en el registro "
                    "COMPLETO de a bordo (tierra solo recibe una parte).", _obj(), False, listar_anomalias),
        Herramienta("leer_telemetria", "Serie de un canal de housekeeping del registro completo, con min, "
                    "max, media y puntos diezmados.",
                    _obj({"canal": {"type": "string", "enum": list(CANALES)}, "t_ini": t_abs, "t_fin": t_abs,
                          "max_puntos": {"type": "integer", "minimum": 2, "maximum": 100}}, ("canal",)),
                    False, leer_telemetria),
        Herramienta("listar_eventos", "Eventos del OBC desde el último pase (reinicios, modo seguro, "
                    "watchdog, cortes).", _obj(), False, listar_eventos),
        Herramienta("prever_energia", "Previsión del SoC al inicio del próximo pase si se sigue y si se cierra "
                    "ya; cerrar_en_s es el último instante útil para cerrar. Opcional: cerrar_en_s hipotético.",
                    _obj({"cerrar_en_s": {"type": "number", "minimum": 0, "maximum": 3600}}), False, prever_energia),
        Herramienta("proximos_pases", "Próximos pases útiles sobre ETSIT y fracción de eclipse.",
                    _obj(), False, proximos_pases),
        Herramienta("consultar_procedimiento", "Procedimientos y reglas de vuelo del agente.",
                    _obj({"tema": {"type": "string", "enum": list(PROCEDIMIENTOS)}}, ("tema",)),
                    False, consultar_procedimiento),
        Herramienta("leer_bitacora", "Notas que dejaste en activaciones anteriores (persisten entre pases).",
                    _obj(), False, leer_bitacora),
        Herramienta("consultar_peticiones", "Qué respondió el OBC a las últimas peticiones (tuyas, de las "
                    "reglas y del suelo): aceptada, ignorada en sombra, rechazada o no entregada. Persiste entre pases.",
                    _obj({"ultimas": {"type": "integer", "minimum": 1, "maximum": 30},
                          "solo_mias": {"type": "boolean"}}), False, consultar_peticiones),
        Herramienta("pedir_cierre_pase", "Pide al OBC adelantar el fin del pase para llegar con batería al "
                    "siguiente. Con LoRa abierto: deja de admitir mensajes y cierra en t2. Antes de LoRa: el OBC "
                    "apaga la carga útil y el pase queda solo para TTC (sin chatbot). Una vez por pase.",
                    _obj({"motivo": _texto(120, "por qué, con los números de prever_energia")}, ("motivo",)),
                    True, pedir_cierre_pase),
        Herramienta("enviar_aviso", "Aviso de anomalía al OBC, que lo registra y lo baja a tierra.",
                    _obj({"tipo": {"type": "string", "enum": list(TIPOS_ANOMALIA)},
                          "severidad": {"type": "integer", "minimum": 1, "maximum": 3},
                          "motivo": _texto(120, "explicación breve")}, ("tipo", "severidad", "motivo")),
                    True, enviar_aviso),
        Herramienta("priorizar_bajada", "Pide al OBC que baje a resolución completa esta ventana del registro "
                    "antes que el housekeeping diezmado. Una vez por pase.",
                    _obj({"t_ini": t_abs, "t_fin": t_abs, "motivo": _texto(120, "qué hay en la ventana")},
                         ("t_ini", "t_fin", "motivo")), True, priorizar_bajada, _comprobar_ventana),
        Herramienta("escribir_resumen", "Frase para el operador de tierra que va en el informe del AOS.",
                    _obj({"texto": _texto(160, "una frase, en español, sin inventar datos")}, ("texto",)),
                    True, escribir_resumen, _comprobar_informe),
        Herramienta("recomendar_tierra", "Añade una recomendación codificada al informe del AOS.",
                    _obj({"codigo": {"type": "string", "enum": list(RECOMENDACIONES)},
                          "motivo": _texto(120, "por qué")}, ("codigo", "motivo")),
                    True, recomendar_tierra, _comprobar_informe),
        Herramienta("ajustar_parametro", "Cambia un parámetro del servicio de autonomía dentro de su rango "
                    "permitido (solo en modo ACTIVA).",
                    _obj({"nombre": {"type": "string", "enum": nombres_ajustables}, "valor": {"type": "number"},
                          "motivo": _texto(120, "por qué")}, ("nombre", "valor", "motivo")),
                    True, ajustar_parametro, _comprobar_ajuste),
        Herramienta("anotar_bitacora", "Deja una nota para tus próximas activaciones.",
                    _obj({"texto": _texto(160, "nota breve")}, ("texto",)), True, anotar_bitacora),
    ]
