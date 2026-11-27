"""Operador LLM: el modelo opera el satélite llamando a las herramientas del catálogo.

Habla con Ollama por HTTP (`/api/chat` con `tools`), sin dependencias externas. Cada
ciclo es una conversación nueva: observación -> llamadas a herramientas -> resultados ->
... -> terminar_ciclo. La continuidad entre ciclos va en la bitácora de la observación,
no en un historial que crece sin límite (en la Jetson el contexto es caro).
"""
from __future__ import annotations

import json
import time
import urllib.request

from ..comandos import esquema_herramientas
from .base import Ejecutar

SISTEMA = """Eres el operador autónomo a bordo del CubeSat Estigia (Pluton UPV). Controlas el \
satélite exclusivamente llamando a las herramientas disponibles.

Prioridades, en este orden:
1. Supervivencia: batería, temperatura y apuntamiento seguros. El FDIR te meterá en modo \
seguro si los descuidas.
2. Fotografiar con buena calidad los objetivos pendientes cuando sean visibles.
3. Descargar las imágenes durante los pases de estación.
4. No malgastar energía: pensar también consume batería.

Cómo trabajar:
- Mira 'proximos_eventos': prepara el apuntamiento y la cámara ~150 s antes de que un \
objetivo sea visible, y apunta a nadir con el transmisor encendido durante los pases.
- Fuera de ventanas útiles, vuelve a sun_pointing, apaga cámara y transmisor. Si el momento \
de las ruedas supera ~60 %, desatura.
- Un guardián valida cada comando; si lo rechaza te dice por qué. No repitas un comando \
rechazado sin que haya cambiado la causa.
- Haz solo los cambios necesarios y termina SIEMPRE con terminar_ciclo, con un resumen \
breve de lo que has hecho y lo que planeas para el siguiente ciclo."""


class LLM:
    nombre = "llm"

    def __init__(self, modelo: str, host: str = "http://localhost:11434", timeout_s: float = 60.0,
                 max_llamadas: int = 6, temperatura: float = 0.2, num_ctx: int = 8192,
                 pensar: bool = False, cliente=None):
        self.modelo = modelo
        self.host = host.rstrip("/")
        self.timeout = timeout_s
        self.max_llamadas = max_llamadas
        self.opciones = {"temperature": temperatura, "num_ctx": num_ctx}
        self.pensar = pensar
        self.herramientas = esquema_herramientas()
        self._cliente = cliente or self._chat_http
        self.ultima_latencia_s = 0.0

    def _chat_http(self, mensajes: list[dict]) -> dict:
        cuerpo = json.dumps({"model": self.modelo, "messages": mensajes, "tools": self.herramientas,
                             "stream": False, "think": self.pensar, "options": self.opciones}).encode()
        req = urllib.request.Request(f"{self.host}/api/chat", cuerpo,
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def ciclo(self, obs: dict, ejecutar: Ejecutar) -> str:
        mensajes = [{"role": "system", "content": SISTEMA},
                    {"role": "user", "content": json.dumps(obs, ensure_ascii=False)}]
        t0 = time.perf_counter()
        try:
            for _ in range(self.max_llamadas):
                msg = self._cliente(mensajes)["message"]
                llamadas = msg.get("tool_calls") or []
                mensajes.append({"role": "assistant", "content": msg.get("content", ""),
                                 "tool_calls": llamadas})
                if not llamadas:
                    return (msg.get("content") or "").strip()[:300] or "sin acciones"
                for ll in llamadas:
                    f = ll["function"]
                    nombre, args = f["name"], f.get("arguments") or {}
                    if isinstance(args, str):
                        args = json.loads(args)
                    if nombre == "terminar_ciclo":
                        return str(args.get("resumen", ""))[:300]
                    r = ejecutar(nombre, args)
                    mensajes.append({"role": "tool", "tool_name": nombre,
                                     "content": json.dumps(r, ensure_ascii=False)})
            return "límite de llamadas alcanzado sin terminar_ciclo"
        finally:
            self.ultima_latencia_s = time.perf_counter() - t0
