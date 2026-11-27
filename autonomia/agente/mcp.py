"""Servidor y cliente MCP (Model Context Protocol), solo con la biblioteca estándar.

JSON-RPC 2.0, un mensaje por línea. El servidor implementa lo que usa el agente:
initialize, ping, tools/list, tools/call, resources/list y resources/read.

  ServidorMCP   expone el catálogo de herramientas con la guardia delante.
  ClienteMCP    lo que usa el agente. Dos transportes:
                  EnProceso: en la simulación (mismo proceso, pero serializando a JSON
                             como por el cable, para que el protocolo sea el real);
                  Stdio:     contra `python -m autonomia mcp ...` en otro proceso.

En vuelo, servidor y agente correrían en la carga útil (CM5 o Jetson): el servidor
como fachada del ICD con el OBC y el agente como cliente. Cualquier otro cliente MCP
(Claude Desktop, Claude Code, un banco de pruebas) ve exactamente las mismas
herramientas con la misma guardia.
"""
from __future__ import annotations

import json
import subprocess
import sys

from .contexto import Contexto
from .guardia import Guardia
from .herramientas import PROCEDIMIENTOS, Herramienta

VERSIONES = ("2025-06-18", "2025-03-26", "2024-11-05")
INFO = {"name": "estigia-autonomia", "version": "0.2.0"}
INSTRUCCIONES = ("Herramientas del agente de autonomía de Estigia. Las de lectura consultan el registro "
                 "completo de a bordo; las de acción son peticiones al OBC, que decide siempre. "
                 "Todas pasan por una guardia que valida argumentos, presupuesto y plazos.")


class ErrorMCP(Exception):
    def __init__(self, codigo: int, mensaje: str):
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo, self.mensaje = codigo, mensaje


class ServidorMCP:
    def __init__(self, herramientas: list[Herramienta], guardia: Guardia, ctx: Contexto | None = None):
        self.herramientas = {h.nombre: h for h in herramientas}
        self.guardia = guardia
        self.ctx = ctx
        self.perfil: set[str] | None = None        # herramientas visibles en el disparo actual
        self.llamadas: list[dict] = []             # registro de auditoría de esta activación

    # ---------- herramientas ----------
    def _visibles(self) -> list[Herramienta]:
        return [h for h in self.herramientas.values() if self.perfil is None or h.nombre in self.perfil]

    def describir(self, h: Herramienta) -> dict:
        return {"name": h.nombre, "description": h.descripcion, "inputSchema": h.esquema,
                "annotations": {"readOnlyHint": not h.accion, "destructiveHint": False,
                                "idempotentHint": not h.accion, "openWorldHint": False}}

    def llamar(self, nombre: str, args) -> dict:
        h = self.herramientas.get(nombre)
        args = args if isinstance(args, dict) else {"_argumentos": args}
        t = self.ctx.ahora if self.ctx else 0.0
        motivo = self.guardia.comprobar(h, nombre, args, self.ctx, self.perfil)
        if motivo:
            self.guardia.rechazar(t, nombre, args, motivo)
            self.llamadas.append({"t": t, "herramienta": nombre, "args": args, "rechazo": motivo})
            return _resultado({"rechazada": motivo}, error=True)
        try:
            datos = h.fn(self.ctx, args)
        except Exception as e:      # un fallo de la herramienta no tumba al servidor
            self.llamadas.append({"t": t, "herramienta": nombre, "args": args, "error": repr(e)})
            return _resultado({"error": repr(e)}, error=True)
        self.guardia.registrar(h)
        self.llamadas.append({"t": t, "herramienta": nombre, "args": args, "resultado": datos})
        return _resultado(datos, error="error" in datos)

    # ---------- JSON-RPC ----------
    def manejar(self, msg: dict) -> dict | None:
        mid, metodo, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:            # notificación (p. ej. notifications/initialized): sin respuesta
            return None
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": self._despachar(metodo, params)}
        except ErrorMCP as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.codigo, "message": e.mensaje}}

    def _despachar(self, metodo: str, params: dict) -> dict:
        if metodo == "initialize":
            v = params.get("protocolVersion")
            return {"protocolVersion": v if v in VERSIONES else VERSIONES[0],
                    "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                    "serverInfo": INFO, "instructions": INSTRUCCIONES}
        if metodo == "ping":
            return {}
        if metodo == "tools/list":
            return {"tools": [self.describir(h) for h in self._visibles()]}
        if metodo == "tools/call":
            if "name" not in params:
                raise ErrorMCP(-32602, "falta 'name'")
            return self.llamar(params["name"], params.get("arguments") or {})
        if metodo == "resources/list":
            return {"resources": [{"uri": f"estigia://procedimientos/{k}", "name": k, "mimeType": "text/markdown"}
                                  for k in PROCEDIMIENTOS]}
        if metodo == "resources/read":
            tema = str(params.get("uri", "")).removeprefix("estigia://procedimientos/")
            if tema not in PROCEDIMIENTOS:
                raise ErrorMCP(-32002, f"recurso desconocido: {params.get('uri')}")
            return {"contents": [{"uri": params["uri"], "mimeType": "text/markdown", "text": PROCEDIMIENTOS[tema]}]}
        raise ErrorMCP(-32601, f"método desconocido: {metodo}")


def _resultado(datos: dict, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(datos, ensure_ascii=False)}],
            "structuredContent": datos, "isError": error}


def servir_stdio(servidor: ServidorMCP, entrada=None, salida=None) -> None:
    entrada, salida = entrada or sys.stdin, salida or sys.stdout
    for linea in entrada:
        if not linea.strip():
            continue
        try:
            msg = json.loads(linea)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON inválido"}}
        else:
            resp = servidor.manejar(msg)
        if resp is not None:
            salida.write(json.dumps(resp, ensure_ascii=False) + "\n")
            salida.flush()


# ---------------- cliente ----------------
class EnProceso:
    def __init__(self, servidor: ServidorMCP):
        self.servidor = servidor

    def enviar(self, msg: dict) -> dict | None:
        resp = self.servidor.manejar(json.loads(json.dumps(msg)))
        return json.loads(json.dumps(resp)) if resp is not None else None

    def cerrar(self) -> None:
        pass


class Stdio:
    def __init__(self, comando: list[str], cwd=None, stderr=None):
        self.proc = subprocess.Popen(comando, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                     text=True, encoding="utf-8", cwd=cwd)

    def enviar(self, msg: dict) -> dict | None:
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        if "id" not in msg:
            return None
        while True:
            linea = self.proc.stdout.readline()
            if not linea:
                raise ErrorMCP(-32000, "el servidor MCP terminó")
            resp = json.loads(linea)
            if resp.get("id") == msg["id"]:
                return resp

    def cerrar(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()


class ClienteMCP:
    def __init__(self, transporte):
        self.transporte = transporte
        self._id = 0
        self.servidor_info: dict | None = None

    def _rpc(self, metodo: str, params: dict | None = None) -> dict:
        self._id += 1
        resp = self.transporte.enviar({"jsonrpc": "2.0", "id": self._id, "method": metodo, "params": params or {}})
        if "error" in resp:
            raise ErrorMCP(resp["error"]["code"], resp["error"]["message"])
        return resp["result"]

    def inicializar(self) -> dict:
        r = self._rpc("initialize", {"protocolVersion": VERSIONES[0], "capabilities": {},
                                     "clientInfo": {"name": "agente-estigia", "version": INFO["version"]}})
        self.transporte.enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.servidor_info = r
        return r

    def listar_herramientas(self) -> list[dict]:
        return self._rpc("tools/list")["tools"]

    def llamar(self, nombre: str, args: dict) -> dict:
        return self._rpc("tools/call", {"name": nombre, "arguments": args})

    def cerrar(self) -> None:
        self.transporte.cerrar()
