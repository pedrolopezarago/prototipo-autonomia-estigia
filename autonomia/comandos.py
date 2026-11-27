"""Catálogo cerrado de comandos (herramientas del operador) y su ejecución sobre la planta.

Es la ÚNICA superficie de control del operador. Lo que no está aquí no se puede hacer:
no hay comando para apagar el OBC, tocar el FDIR, borrar datos ni apagar el computador.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .sim.planta import MODOS_ADCS, Planta


@dataclass(frozen=True)
class Comando:
    descripcion: str
    parametros: dict[str, dict] = field(default_factory=dict)  # JSON schema de cada parámetro
    lectura: bool = False  # no modifica el satélite


CATALOGO: dict[str, Comando] = {
    "consultar_telemetria": Comando(
        "Devuelve el estado completo y actualizado del satélite.", lectura=True),
    "fijar_modo_adcs": Comando(
        "Cambia el modo de apuntamiento. sun_pointing maximiza la generación; nadir es necesario "
        "para transmitir bien; target_pointing es necesario para fotografiar; desaturacion "
        "descarga el momento de las ruedas. Cambiar de modo provoca un giro de ~1 min.",
        {"modo": {"type": "string", "enum": list(MODOS_ADCS)}}),
    "payload": Comando(
        "Enciende o apaga la cámara (consume 4 W).",
        {"encender": {"type": "boolean"}}),
    "capturar_imagen": Comando(
        "Toma una imagen del objetivo visible. Requiere cámara encendida, modo target_pointing "
        "y error de apuntamiento <= 2º.",
        {"objetivo": {"type": "string"}}),
    "transmisor": Comando(
        "Enciende o apaga el transmisor (consume 5 W). Solo se permite encender durante un pase.",
        {"encender": {"type": "boolean"}}),
    "fijar_consigna_calentador": Comando(
        "Fija la temperatura mínima de la batería que mantiene el calentador (0-20 ºC).",
        {"celsius": {"type": "number", "minimum": 0, "maximum": 20}}),
    "reiniciar_subsistema": Comando(
        "Reinicia un subsistema que ha dejado de funcionar.",
        {"subsistema": {"type": "string", "enum": ["payload", "comms"]}}),
    "solicitar_salida_modo_seguro": Comando(
        "Pide salir del modo seguro. Solo se concede si la batería y la temperatura están en "
        "rango y ha pasado el tiempo mínimo."),
    "terminar_ciclo": Comando(
        "Cierra el ciclo de decisión. El resumen se guarda en la bitácora para el siguiente ciclo.",
        {"resumen": {"type": "string"}}, lectura=True),
}


def esquema_herramientas() -> list[dict]:
    """Catálogo en formato de herramientas de Ollama / OpenAI."""
    return [{
        "type": "function",
        "function": {
            "name": nombre,
            "description": c.descripcion,
            "parameters": {"type": "object", "properties": c.parametros,
                           "required": list(c.parametros)},
        },
    } for nombre, c in CATALOGO.items()]


_TIPOS = {"string": str, "boolean": bool, "number": (int, float)}


def validar_esquema(nombre: str, args: Any) -> str | None:
    if nombre not in CATALOGO:
        return f"comando desconocido: {nombre}"
    if not isinstance(args, dict):
        return "los argumentos deben ser un objeto"
    for p, sch in CATALOGO[nombre].parametros.items():
        if p not in args:
            return f"falta el parámetro '{p}'"
        v = args[p]
        tipo = _TIPOS[sch["type"]]
        if not isinstance(v, tipo) or (sch["type"] == "number" and isinstance(v, bool)):
            return f"'{p}' debe ser {sch['type']}"
        if "enum" in sch and v not in sch["enum"]:
            return f"'{p}' debe ser uno de {sch['enum']}"
        if "minimum" in sch and v < sch["minimum"] or "maximum" in sch and v > sch["maximum"]:
            return f"'{p}' fuera de rango [{sch.get('minimum')}, {sch.get('maximum')}]"
    extra = set(args) - set(CATALOGO[nombre].parametros)
    if extra:
        return f"parámetros no esperados: {sorted(extra)}"
    return None


def ejecutar(planta: Planta, nombre: str, args: dict) -> Any:
    """Aplica un comando YA validado por el guardián."""
    s = planta.sat
    if nombre == "fijar_modo_adcs":
        if args["modo"] != s.adcs.modo:
            s.adcs.modo = args["modo"]
            s.adcs.error_deg = max(s.adcs.error_deg, 20.0)  # giro
        return {"modo": s.adcs.modo}
    if nombre == "payload":
        s.payload.on = args["encender"]
        return {"payload_on": s.payload.on}
    if nombre == "capturar_imagen":
        img = planta.capturar(args["objetivo"])
        return {"imagen": img.objetivo, "buena": img.buena}
    if nombre == "transmisor":
        s.comms.tx_on = args["encender"]
        return {"tx_on": s.comms.tx_on}
    if nombre == "fijar_consigna_calentador":
        s.termico.consigna = float(args["celsius"])
        return {"consigna": s.termico.consigna}
    if nombre == "reiniciar_subsistema":
        sub = s.payload if args["subsistema"] == "payload" else s.comms
        if sub.recuperable:
            sub.operativo = True
        return {"operativo": sub.operativo}
    if nombre == "solicitar_salida_modo_seguro":
        s.modo_seguro = False
        return {"modo_seguro": False}
    raise ValueError(f"comando sin ejecutor: {nombre}")
