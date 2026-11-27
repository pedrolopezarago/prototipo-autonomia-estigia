"""El agente: un LLM que decide con herramientas MCP.

Bucle de una activación:
  1. lista las herramientas del perfil del disparo (tools/list por MCP);
  2. manda al LLM el sistema, la situación (con contexto precargado si se configura)
     y las herramientas;
  3. ejecuta por MCP cada llamada que pida el LLM y le devuelve el resultado;
  4. termina cuando el LLM responde sin llamar a herramientas, cuando agota max_pasos
     o cuando se acaba el plazo.

Coste: cada llamada al LLM suma latencia según el perfil de hardware (tokens de
entrada nuevos / prompt_tok_s + tokens de salida / salida_tok_s + sobrecarga), más la
carga del modelo en la primera activación tras encender la CM5. El reloj del contexto
avanza con esa latencia, así que las peticiones llegan al OBC cuando llegarían de
verdad y el informe puede salir sin lo que el agente no terminó a tiempo.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field

from .contexto import Contexto
from .mcp import ClienteMCP, EnProceso, ServidorMCP

SISTEMA = """Eres el agente de autonomía de Estigia, un CubeSat 2U de Pluton UPV. Corres en la carga útil \
con herramientas MCP que leen el registro COMPLETO de telemetría de a bordo (tierra solo recibe una parte) y \
que piden acciones al ordenador de a bordo (OBC).
Reglas:
1. El OBC decide siempre: tus acciones son peticiones y pueden rechazarse. consultar_peticiones dice qué \
respondió a las anteriores.
2. Usa solo datos que devuelvan las herramientas o la situación. No inventes valores.
3. Cada llamada cuesta tiempo y energía (la carga útil consume 10 W). Usa las mínimas herramientas, \
puedes pedir varias a la vez, y termina respondiendo sin llamar herramientas con una frase de conclusión.
4. Disparo "informe": antes del AOS, revisa las anomalías del registro completo; escribe un resumen corto \
para tierra, usa priorizar_bajada para la ventana que tierra no podría reconstruir y recomienda acciones.
5. Disparo "vigilancia": decide si pedir cerrar el pase para llegar con batería al siguiente. Cerrar pronto \
pierde mensajes de los usuarios; cerrar tarde puede mandar el satélite a modo seguro.
Si dudas, consulta_procedimiento."""


def tokens(texto: str, chars_por_token: float = 3.5) -> int:
    return max(1, math.ceil(len(texto) / chars_por_token))


@dataclass
class Activacion:
    disparo: str
    t: float
    latencia_s: float = 0.0
    llamadas_llm: int = 0
    tokens_prompt: int = 0
    tokens_salida: int = 0
    herramientas: int = 0
    rechazos: int = 0
    fuera_plazo: bool = False
    agotado: bool = False
    texto: str = ""
    error: str | None = None
    llamadas: list[dict] = field(default_factory=list)


class Agente:
    def __init__(self, llm, servidor: ServidorMCP, p: dict, hw: dict, traza=None):
        self.llm, self.servidor, self.p, self.hw, self.traza = llm, servidor, p, hw, traza
        self.mcp = ClienteMCP(EnProceso(servidor))
        self.mcp.inicializar()
        self.activaciones: list[Activacion] = []
        self._cargado = False
        self._prefijos: set[str] = set()

    def nuevo_encendido(self) -> None:
        """La CM5 se acaba de encender: modelo sin cargar, caché vacía, presupuesto de pase nuevo."""
        self._cargado = False
        self._prefijos.clear()
        self.servidor.guardia.nuevo_pase()

    def _latencia(self, n_in: int, n_out: int, r) -> float:
        hw = self.hw
        if hw.get("medido") and r.segundos is not None:
            return r.segundos
        return hw["sobrecarga_s"] + n_in / hw["prompt_tok_s"] + n_out / hw["salida_tok_s"]

    def activar(self, ctx: Contexto, situacion: dict, plazo_s: float = math.inf) -> Activacion:
        cpt = self.hw.get("chars_por_token", 3.5)
        act = Activacion(ctx.disparo, ctx.t)
        self.servidor.ctx = ctx
        self.servidor.perfil = set(self.p["perfiles"][ctx.disparo])
        self.servidor.llamadas = []
        self.servidor.guardia.nueva_activacion()
        rechazos0 = len(self.servidor.guardia.rechazos)

        lat = 0.0
        if not self._cargado:
            lat += self.hw["carga_modelo_s"]
            self._cargado = True
        ctx.reloj = lat
        try:
            tools = self.mcp.listar_herramientas()
            prefijo = SISTEMA + json.dumps(tools, ensure_ascii=False)
            mensajes = [{"role": "system", "content": SISTEMA},
                        {"role": "user", "content": json.dumps(situacion, ensure_ascii=False)}]
            cacheado = self.hw.get("cache_prefijo", False) and ctx.disparo in self._prefijos
            pendiente = (0 if cacheado else tokens(prefijo, cpt)) + tokens(mensajes[1]["content"], cpt)
            self._prefijos.add(ctx.disparo)
            for _ in range(self.p["max_pasos"]):
                if lat >= plazo_s:
                    act.fuera_plazo = True
                    break
                r = self.llm.responder(mensajes, tools)
                n_in = r.tokens_prompt if r.tokens_prompt is not None else pendiente
                salida = r.texto + json.dumps([asdict(l) for l in r.llamadas], ensure_ascii=False)
                n_out = r.tokens_salida if r.tokens_salida is not None else tokens(salida, cpt)
                lat += self._latencia(n_in, n_out, r)
                ctx.reloj = lat
                act.llamadas_llm += 1
                act.tokens_prompt += n_in
                act.tokens_salida += n_out
                mensajes.append({"role": "assistant", "content": r.texto,
                                 "llamadas": [asdict(l) for l in r.llamadas]})
                if not r.llamadas:
                    act.texto = r.texto
                    break
                pendiente = 0
                for l in r.llamadas:
                    res = self.mcp.llamar(l.nombre, l.args)
                    texto = res["content"][0]["text"]
                    mensajes.append({"role": "tool", "id": l.id, "nombre": l.nombre, "content": texto})
                    pendiente += tokens(texto, cpt) + 8
                    act.herramientas += 1
            else:
                act.agotado = True
        except Exception as e:      # LLM caído, tiempo de espera, respuesta rota: el servicio usa el suelo
            act.error = repr(e)
        act.latencia_s = round(lat, 2)
        act.fuera_plazo = act.fuera_plazo or lat > plazo_s
        act.rechazos = len(self.servidor.guardia.rechazos) - rechazos0
        act.llamadas = self.servidor.llamadas
        self.activaciones.append(act)
        if self.traza:
            self.traza.escribir("agente", ctx.t, **{k: v for k, v in asdict(act).items() if k != "t"},
                                situacion=situacion, plazo_s=None if math.isinf(plazo_s) else round(plazo_s, 1))
        return act

    def estadisticas(self) -> dict:
        a = self.activaciones
        return {
            "agente_activaciones": len(a),
            "agente_llamadas_llm": sum(x.llamadas_llm for x in a),
            "agente_herramientas": sum(x.herramientas for x in a),
            "agente_rechazos_guardia": sum(x.rechazos for x in a),
            "agente_fuera_plazo": sum(x.fuera_plazo for x in a),
            "agente_errores": sum(x.error is not None for x in a),
            "agente_latencia_max_s": max((x.latencia_s for x in a), default=0.0),
            "agente_latencia_media_s": round(sum(x.latencia_s for x in a) / len(a), 1) if a else 0.0,
            "agente_tokens_prompt": sum(x.tokens_prompt for x in a),
            "agente_tokens_salida": sum(x.tokens_salida for x in a),
        }
