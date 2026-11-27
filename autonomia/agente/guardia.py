"""Guardia: la envolvente de seguridad de las herramientas. Vive en el servidor MCP.

Da igual qué LLM o qué cliente MCP se conecte (el agente de a bordo, Claude Desktop en
el banco, un script de pruebas): ninguna llamada llega a ejecutarse sin pasar por aquí.
Comprueba, en este orden:
  1. que la herramienta exista y esté en el perfil del disparo actual;
  2. que los argumentos cumplan el esquema JSON (tipos, enums, rangos, longitudes);
  3. para acciones: autonomía no en OFF, presupuesto por activación y por pase;
  4. la comprobación propia de la herramienta (rango del parámetro, ventana dentro
     del registro, plazo del informe...).

Después de la guardia sigue estando el árbitro del OBC, que decide según el modo de
autonomía. La guardia evita que el agente pida tonterías; el OBC, que se las acepten.
"""
from __future__ import annotations

from collections import Counter

from .contexto import Contexto
from .herramientas import Herramienta

_TIPOS = {"object": dict, "string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list}


def validar(esquema: dict, valor, ruta: str = "") -> str | None:
    """Subconjunto de JSON Schema suficiente para las herramientas. Devuelve el error o None."""
    tipo = esquema.get("type")
    if tipo:
        py = _TIPOS[tipo]
        if isinstance(valor, bool) and tipo in ("integer", "number"):
            return f"{ruta or 'argumentos'}: se esperaba {tipo}"
        if not isinstance(valor, py):
            return f"{ruta or 'argumentos'}: se esperaba {tipo}"
    if "enum" in esquema and valor not in esquema["enum"]:
        return f"{ruta}: '{valor}' no es uno de {esquema['enum']}"
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        if "minimum" in esquema and valor < esquema["minimum"]:
            return f"{ruta}: {valor} < {esquema['minimum']}"
        if "maximum" in esquema and valor > esquema["maximum"]:
            return f"{ruta}: {valor} > {esquema['maximum']}"
    if isinstance(valor, str) and "maxLength" in esquema and len(valor) > esquema["maxLength"]:
        return f"{ruta}: {len(valor)} caracteres > {esquema['maxLength']}"
    if tipo == "object":
        props = esquema.get("properties", {})
        for k in esquema.get("required", []):
            if k not in valor:
                return f"falta el argumento '{k}'"
        if esquema.get("additionalProperties") is False:
            sobra = sorted(set(valor) - set(props))
            if sobra:
                return f"argumentos no admitidos: {sobra}"
        for k, v in valor.items():
            if k in props:
                err = validar(props[k], v, k)
                if err:
                    return err
    return None


class Guardia:
    def __init__(self, limites: dict):
        self.max_activacion = limites.get("max_acciones_activacion", 5)
        self.por_pase = dict(limites.get("por_pase", {}))
        self.usos: Counter = Counter()
        self.acciones_activacion = 0
        self.rechazos: list[dict] = []

    def nuevo_pase(self) -> None:
        self.usos.clear()

    def nueva_activacion(self) -> None:
        self.acciones_activacion = 0

    def comprobar(self, h: Herramienta | None, nombre: str, args, ctx: Contexto | None,
                  perfil: set[str] | None) -> str | None:
        if h is None:
            return f"herramienta desconocida: {nombre}"
        if perfil is not None and nombre not in perfil:
            return f"{nombre} no está disponible en el disparo '{ctx.disparo if ctx else '?'}'"
        if ctx is None:
            return "no hay contexto de a bordo"
        err = validar(h.esquema, args)
        if err:
            return err
        if h.accion:
            if ctx.modo == "OFF":
                return "autonomía en OFF"
            if self.acciones_activacion >= self.max_activacion:
                return f"máximo de {self.max_activacion} acciones por activación"
            lim = self.por_pase.get(nombre)
            if lim is not None and self.usos[nombre] >= lim:
                return f"máximo de {lim} usos de {nombre} por pase"
        if h.comprobar:
            return h.comprobar(ctx, args)
        return None

    def registrar(self, h: Herramienta) -> None:
        if h.accion:
            self.acciones_activacion += 1
            self.usos[h.nombre] += 1

    def rechazar(self, t: float, nombre: str, args, motivo: str) -> None:
        self.rechazos.append({"t": t, "herramienta": nombre, "args": args, "motivo": motivo})
