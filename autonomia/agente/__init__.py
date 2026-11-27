"""Agente de autonomía: LLM + herramientas MCP + guardia, encima de la capa determinista."""
from .agente import Agente, Activacion
from .contexto import Contexto
from .fabrica import crear_agente, crear_llm, crear_servidor
from .guardia import Guardia, validar
from .herramientas import catalogo
from .mcp import ClienteMCP, EnProceso, ServidorMCP, Stdio, servir_stdio
