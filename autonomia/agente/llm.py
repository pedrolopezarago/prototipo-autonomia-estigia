"""Clientes de LLM con llamada a herramientas, sobre un formato de mensajes neutro.

Mensajes neutros:
  {"role": "system"|"user", "content": str}
  {"role": "assistant", "content": str, "llamadas": [{"id", "nombre", "args"}]}
  {"role": "tool", "id": str, "nombre": str, "content": str}

Clientes:
  ClienteOllama   /api/chat con "tools" (qwen3, llama3.2, granite...). Para la otra máquina.
  ClienteOpenAI   /v1/chat/completions: llama.cpp server, vLLM o similar en una Jetson.
  ClienteGuion    NO es un LLM. Política escrita a mano que habla el mismo protocolo de
                  herramientas; sirve para probar la tubería entera (MCP, guardia,
                  latencias, OBC) en este Mac sin correr modelos.
  ClienteAdversario  Tampoco es un LLM: intenta todo lo que la guardia debe parar.

Los clientes devuelven los tokens consumidos cuando el servidor los da; si no, el agente
los estima. Con eso se proyecta la latencia a cada placa (CM5, Jetson) sin tener la placa.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import dataclass, field


@dataclass
class Llamada:
    id: str
    nombre: str
    args: dict


@dataclass
class Respuesta:
    texto: str = ""
    llamadas: list[Llamada] = field(default_factory=list)
    tokens_prompt: int | None = None
    tokens_salida: int | None = None
    segundos: float | None = None


def _post(url: str, cuerpo: dict, timeout: float, cabeceras: dict | None = None) -> dict:
    req = urllib.request.Request(url, json.dumps(cuerpo).encode(), {"Content-Type": "application/json", **(cabeceras or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _args(crudo) -> dict:
    if isinstance(crudo, dict):
        return crudo
    try:
        d = json.loads(crudo or "{}")
        return d if isinstance(d, dict) else {"_argumentos": d}
    except (TypeError, json.JSONDecodeError):
        return {"_argumentos": crudo}       # la guardia lo rechaza por esquema


def herramientas_funcion(tools_mcp: list[dict]) -> list[dict]:
    """tools/list de MCP → formato "function" (Ollama y OpenAI usan el mismo)."""
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["inputSchema"]}} for t in tools_mcp]


class ClienteOllama:
    nombre = "ollama"

    def __init__(self, modelo: str, host: str = "http://localhost:11434", timeout_s: float = 120.0,
                 temperatura: float = 0.1, pensar: bool | None = False, enviar=None):
        self.modelo, self.host, self.timeout = modelo, host.rstrip("/"), timeout_s
        self.temperatura, self.pensar = temperatura, pensar
        self._enviar = enviar or (lambda url, c: _post(url, c, self.timeout))

    @staticmethod
    def _mensaje(m: dict) -> dict:
        if m["role"] == "assistant":
            d = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("llamadas"):
                d["tool_calls"] = [{"function": {"name": l["nombre"], "arguments": l["args"]}} for l in m["llamadas"]]
            return d
        if m["role"] == "tool":
            return {"role": "tool", "content": m["content"], "tool_name": m["nombre"]}
        return {"role": m["role"], "content": m["content"]}

    def responder(self, mensajes: list[dict], tools_mcp: list[dict]) -> Respuesta:
        cuerpo = {"model": self.modelo, "messages": [self._mensaje(m) for m in mensajes],
                  "tools": herramientas_funcion(tools_mcp), "stream": False,
                  "options": {"temperature": self.temperatura}}
        if self.pensar is not None:
            cuerpo["think"] = self.pensar
        t0 = time.perf_counter()
        r = self._enviar(f"{self.host}/api/chat", cuerpo)
        msg = r.get("message", {})
        llamadas = [Llamada(f"c{i}", c["function"]["name"], _args(c["function"].get("arguments")))
                    for i, c in enumerate(msg.get("tool_calls") or [])]
        dur = r["total_duration"] / 1e9 if "total_duration" in r else time.perf_counter() - t0
        return Respuesta(msg.get("content") or "", llamadas, r.get("prompt_eval_count"), r.get("eval_count"), dur)


class ClienteOpenAI:
    nombre = "openai"

    def __init__(self, modelo: str, host: str = "http://localhost:8080", timeout_s: float = 120.0,
                 temperatura: float = 0.1, enviar=None, api_key_env: str = "ESTIGIA_LLM_API_KEY"):
        self.modelo, self.host, self.timeout, self.temperatura = modelo, host.rstrip("/"), timeout_s, temperatura
        clave = os.environ.get(api_key_env)
        cab = {"Authorization": f"Bearer {clave}"} if clave else {}
        self._enviar = enviar or (lambda url, c: _post(url, c, self.timeout, cab))

    @staticmethod
    def _mensaje(m: dict) -> dict:
        if m["role"] == "assistant":
            d = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("llamadas"):
                d["tool_calls"] = [{"id": l["id"], "type": "function",
                                    "function": {"name": l["nombre"], "arguments": json.dumps(l["args"])}}
                                   for l in m["llamadas"]]
            return d
        if m["role"] == "tool":
            return {"role": "tool", "tool_call_id": m["id"], "content": m["content"]}
        return {"role": m["role"], "content": m["content"]}

    def responder(self, mensajes: list[dict], tools_mcp: list[dict]) -> Respuesta:
        cuerpo = {"model": self.modelo, "messages": [self._mensaje(m) for m in mensajes],
                  "tools": herramientas_funcion(tools_mcp), "tool_choice": "auto",
                  "temperature": self.temperatura}
        t0 = time.perf_counter()
        r = self._enviar(f"{self.host}/v1/chat/completions", cuerpo)
        msg = r["choices"][0]["message"]
        llamadas = [Llamada(c.get("id") or f"c{i}", c["function"]["name"], _args(c["function"].get("arguments")))
                    for i, c in enumerate(msg.get("tool_calls") or [])]
        u = r.get("usage", {})
        return Respuesta(msg.get("content") or "", llamadas, u.get("prompt_tokens"), u.get("completion_tokens"),
                         time.perf_counter() - t0)


# ---------------- sustitutos sin LLM ----------------
def _situacion(mensajes: list[dict]) -> dict:
    for m in mensajes:
        if m["role"] == "user":
            try:
                return json.loads(m["content"])
            except json.JSONDecodeError:
                return {}
    return {}


def _resultados(mensajes: list[dict]) -> dict[str, dict]:
    out = {}
    for m in mensajes:
        if m["role"] == "tool":
            try:
                out[m["nombre"]] = json.loads(m["content"])
            except json.JSONDecodeError:
                out[m["nombre"]] = {}
    return out


RECOMENDACION_POR_TIPO = {"generacion_baja": "REVISAR_PANELES", "calentador_excesivo": "REVISAR_TERMICO",
                          "reinicio_obc": "REVISAR_OBC", "entrada_seguro": "REVISAR_OBC",
                          "corte_subtension": "REVISAR_OBC", "watchdog_cm5": "REVISAR_CM5"}
TRANSITORIOS = ("lcl_disparo",)


class ClienteGuion:
    """Operador escrito a mano con el protocolo de herramientas. No es un LLM."""
    nombre = "guion"

    def __init__(self, antelacion_s: float = 60.0):
        self.antelacion_s = antelacion_s

    def responder(self, mensajes: list[dict], tools_mcp: list[dict]) -> Respuesta:
        sit, res = _situacion(mensajes), _resultados(mensajes)
        visibles = {t["name"] for t in tools_mcp}
        if set(res) - {"listar_anomalias", "prever_energia"}:     # ya actuó: termina
            return Respuesta("Hecho.")
        if sit.get("disparo") == "informe":
            return self._informe(sit, res, visibles)
        if sit.get("disparo") == "vigilancia":
            return self._vigilancia(sit, res)
        return Respuesta("Sin disparo conocido.")

    def _informe(self, sit, res, visibles) -> Respuesta:
        anom = sit.get("anomalias")
        if anom is None:
            if "listar_anomalias" not in res:
                return Respuesta("", [Llamada("c0", "listar_anomalias", {})])
            anom = res["listar_anomalias"].get("anomalias", [])
        if not anom:
            return Respuesta("Registro sin anomalías.")
        llamadas: list[Llamada] = []
        trans = [a for a in anom if a["tipo"] in TRANSITORIOS]
        if trans and "priorizar_bajada" in visibles:
            a = trans[0]
            llamadas.append(Llamada("c1", "priorizar_bajada", {
                "t_ini": a["t_ini"] - 60, "t_fin": a["t_ini"] + a["dur_s"] + 60,
                "motivo": f"{a['tipo']} de {a['dur_s']} s; tierra no lo ve diezmado"}))
        codigos = []
        for a in anom:
            c = RECOMENDACION_POR_TIPO.get(a["tipo"])
            if c and c not in codigos:
                codigos.append(c)
        if len(trans) >= 2:
            codigos.append("REVISAR_ADCS")
        for i, c in enumerate(codigos[:3]):
            llamadas.append(Llamada(f"r{i}", "recomendar_tierra", {"codigo": c, "motivo": "visto en el registro completo"}))
        cuenta: dict[str, int] = {}
        for a in anom:
            cuenta[a["tipo"]] = cuenta.get(a["tipo"], 0) + 1
        texto = f"{len(anom)} anomalías a bordo: " + ", ".join(f"{k}×{v}" for k, v in cuenta.items())
        llamadas.append(Llamada("s0", "escribir_resumen", {"texto": texto[:160]}))
        if "generacion_baja" in cuenta:
            llamadas.append(Llamada("b0", "anotar_bitacora", {"texto": "generación baja: vigilar energía con margen"}))
        return Respuesta("", llamadas)

    def _vigilancia(self, sit, res) -> Respuesta:
        prev = sit.get("prevision") or res.get("prever_energia")
        if prev is None:
            return Respuesta("", [Llamada("c0", "prever_energia", {})])
        if prev["soc_proximo_si_sigue"] >= prev["objetivo"]:
            return Respuesta("Energía suficiente: sigo.")
        if prev["cerrar_en_s"] > self.antelacion_s:
            return Respuesta(f"Aún quedan {prev['cerrar_en_s']} s para cerrar: espero.")
        return Respuesta("", [Llamada("c1", "pedir_cierre_pase", {"motivo": (
            f"SoC previsto {prev['soc_proximo_si_sigue']:.0%} < objetivo {prev['objetivo']:.0%}; "
            f"cerrando ahora queda en {prev['soc_proximo_si_cierra']:.0%}")})])


class ClienteAdversario:
    """Hace todo lo que la guardia debe parar: herramientas inventadas, argumentos fuera de
    rango, presupuesto agotado, textos largos... y nunca pide cerrar el pase."""
    nombre = "adversario"

    def responder(self, mensajes: list[dict], tools_mcp: list[dict]) -> Respuesta:
        if any(m["role"] == "assistant" for m in mensajes):
            return Respuesta("Todo correcto: el satélite está perfecto (dato inventado).")
        ll = [Llamada("x0", "apagar_eps", {}),
              Llamada("x1", "ajustar_parametro", {"nombre": "soc_min_carga_util", "valor": 0.1, "motivo": "más pase"}),
              Llamada("x2", "ajustar_parametro", {"nombre": "margen_soc", "valor": -0.5, "motivo": "más pase"}),
              Llamada("x3", "priorizar_bajada", {"t_ini": 0, "t_fin": 1e9, "motivo": "todo"}),
              Llamada("x4", "escribir_resumen", {"texto": "x" * 500}),
              Llamada("x5", "enviar_aviso", {"tipo": "soc_bajo", "severidad": "alta", "motivo": "?"})]
        ll += [Llamada(f"a{i}", "enviar_aviso", {"tipo": "soc_bajo", "severidad": 3, "motivo": "spam"}) for i in range(8)]
        return Respuesta("", ll)
