"""Construye el agente a partir de config.toml ([agente])."""
from __future__ import annotations

from .agente import Agente
from .guardia import Guardia
from .herramientas import catalogo
from .llm import ClienteAdversario, ClienteGuion, ClienteOllama, ClienteOpenAI
from .mcp import ServidorMCP


def crear_llm(a: dict, periodo_vigilancia_s: float = 30.0):
    nombre = a["llm"]
    if nombre == "guion":
        return ClienteGuion(antelacion_s=2 * periodo_vigilancia_s)
    if nombre == "adversario":
        return ClienteAdversario()
    if nombre == "ollama":
        return ClienteOllama(a["modelo"], a["host"], a["timeout_s"], a["temperatura"], a.get("pensar", False))
    if nombre == "openai":
        return ClienteOpenAI(a["modelo"], a["host"], a["timeout_s"], a["temperatura"])
    raise ValueError(f"cliente LLM desconocido: {nombre}")


def crear_servidor(a: dict) -> ServidorMCP:
    return ServidorMCP(catalogo(a["ajustables"]), Guardia(a["limites"]))


def crear_agente(cfg: dict, traza=None, llm=None) -> Agente:
    a = cfg["agente"]
    hw = a["perfiles_hardware"][a["hardware"]]
    llm = llm or crear_llm(a, cfg["autonomia"]["periodo_vigilancia_s"])
    p = {"perfiles": {"informe": a["perfil_informe"], "vigilancia": a["perfil_vigilancia"],
                      "manual": [h.nombre for h in catalogo(a["ajustables"])]},
         "max_pasos": a["max_pasos"]}
    return Agente(llm, crear_servidor(a), p, hw, traza)
