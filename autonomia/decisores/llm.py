"""Decisor LLM: solo para comparar con las reglas en simulación (spec §6.4).

Habla con Ollama por HTTP con salida JSON. En vuelo no se usa: el chatbot ocupa la
CM5 durante el pase y el consumo manda. Las ejecuciones reales se hacen en otra
máquina; los tests usan un cliente falso.
"""
from __future__ import annotations

import json
import urllib.request

from ..icd import Informe

SISTEMA_CIERRE = """Eres el servicio de autonomía de la carga útil del CubeSat Estigia. Solo decides \
si pedir al ordenador de a bordo que cierre el pase actual antes de tiempo para ahorrar batería. \
Recibes una previsión de energía. Cierra si el SoC previsto al inicio del próximo pase queda por \
debajo del objetivo; si no, deja que siga. Responde SOLO con JSON: {"cerrar": true|false, "motivo": "..."}"""

SISTEMA_RESUMEN = """Resume en una frase, en español y sin inventar datos, este informe de anomalías \
de un CubeSat para el operador de tierra. Responde SOLO con JSON: {"resumen": "..."}"""


class DecisorLLM:
    nombre = "llm"

    def __init__(self, modelo: str, host: str = "http://localhost:11434", timeout_s: float = 60.0,
                 temperatura: float = 0.2, cliente=None):
        self.modelo, self.host, self.timeout = modelo, host.rstrip("/"), timeout_s
        self.opciones = {"temperature": temperatura}
        self._cliente = cliente or self._chat_http

    def _chat_http(self, mensajes: list[dict]) -> dict:
        cuerpo = json.dumps({"model": self.modelo, "messages": mensajes, "stream": False,
                             "format": "json", "options": self.opciones}).encode()
        req = urllib.request.Request(f"{self.host}/api/chat", cuerpo, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def _json(self, sistema: str, datos) -> dict:
        r = self._cliente([{"role": "system", "content": sistema},
                           {"role": "user", "content": json.dumps(datos, ensure_ascii=False)}])
        return json.loads(r["message"]["content"])

    def decidir_cierre(self, prevision: dict) -> tuple[bool, str]:
        d = self._json(SISTEMA_CIERRE, prevision)
        if not isinstance(d.get("cerrar"), bool):
            raise ValueError(f"respuesta sin 'cerrar' booleano: {d}")
        return d["cerrar"], str(d.get("motivo", ""))[:200]

    def resumen(self, informe: Informe) -> str | None:
        datos = [{"tipo": a.tipo, "subsistema": a.subsistema, "t_ini": a.t_ini, "t_fin": a.t_fin,
                  "valor": a.valor, "referencia": a.referencia} for a in informe.anomalias]
        if not datos:
            return None
        return str(self._json(SISTEMA_RESUMEN, datos).get("resumen", ""))[:160] or None
