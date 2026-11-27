"""Lazo de misión, respaldo, interruptor y operador LLM con un cliente falso (sin Ollama)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autonomia.evaluar import cargar_escenario, comprobar, evaluar_escenario
from autonomia.interruptor import Interruptor
from autonomia.mision import Mision
from autonomia.operadores import LLM, Plan
from autonomia.traza import Traza

from util import RAIZ, cfg, escenario


class OperadorRoto:
    nombre = "roto"

    def ciclo(self, obs, ejecutar):
        raise TimeoutError("sin respuesta")


class OperadorTramposo:
    """Intenta cosas que el guardián debe vetar."""
    nombre = "tramposo"

    def __init__(self):
        self.respuestas = []

    def ciclo(self, obs, ejecutar):
        self.respuestas.append(ejecutar("transmisor", {"encender": True}))
        self.respuestas.append(ejecutar("apagar_fdir", {}))
        return "intentado"


def llm_falso(respuestas):
    """Cliente que devuelve mensajes predefinidos y guarda lo que recibe."""
    recibidos = []
    it = iter(respuestas)

    def cliente(mensajes):
        recibidos.append(list(mensajes))
        return {"message": next(it)}
    return cliente, recibidos


def llamada(nombre, **args):
    return {"function": {"name": nombre, "arguments": args}}


class TestEvaluar(unittest.TestCase):
    def test_comprobar(self):
        r = {"imagenes_descargadas": 2, "cortes_subtension": 1}
        self.assertEqual(comprobar(r, {"min_imagenes_descargadas": 2}), [])
        fallos = comprobar(r, {"min_imagenes_descargadas": 3, "max_cortes_subtension": 0})
        self.assertEqual(len(fallos), 2)

    def test_escenarios_con_plan(self):
        """Línea base: el operador por reglas supera todos los escenarios."""
        for ruta in sorted((RAIZ / "escenarios").glob("*.toml")):
            with self.subTest(ruta.stem):
                r = evaluar_escenario(cfg(), cargar_escenario(ruta), Plan)
                self.assertEqual(r["incumplidos"], [])
                self.assertEqual(r["ciclos_respaldo"], 0)

    def test_escenarios_tienen_criterios(self):
        for ruta in (RAIZ / "escenarios").glob("*.toml"):
            with self.subTest(ruta.stem):
                esc = cargar_escenario(ruta)
                self.assertTrue(esc.get("criterios"))
                self.assertTrue(esc.get("descripcion"))


class TestMision(unittest.TestCase):
    def test_fallo_del_operador_cae_al_plan(self):
        r = Mision(cfg(), escenario(), OperadorRoto()).correr()
        self.assertEqual(r["fallos_operador"], r["ciclos"])
        self.assertEqual(r["ciclos_respaldo"], r["ciclos"])
        self.assertEqual(r["imagenes_descargadas"], 1)  # el plan cumple la misión igualmente

    def test_guardian_veta_al_operador(self):
        op = OperadorTramposo()
        r = Mision(cfg(), escenario(duracion_s=600.0), op).correr()
        self.assertTrue(op.respuestas)
        self.assertTrue(all(not x["ok"] for x in op.respuestas))
        self.assertEqual(r["comandos_aceptados"], 0)
        self.assertEqual(r["comandos_rechazados"], len(op.respuestas))

    def test_interruptor_por_fichero(self):
        with tempfile.TemporaryDirectory() as d:
            off = Path(d) / "autonomia.off"
            off.touch()
            c = cfg(off)
            m = Mision(c, escenario(duracion_s=600.0), OperadorRoto(), interruptor=Interruptor(off))
            r = m.correr()
        self.assertEqual(r["fallos_operador"], 0)  # el operador ni se llama
        self.assertEqual(r["ciclos_respaldo"], r["ciclos"])

    def test_interruptor_por_entorno(self):
        with mock.patch.dict(os.environ, {"ESTIGIA_AUTONOMIA": "OFF"}):
            self.assertTrue(Interruptor("no_existe.off").desactivada())
        with mock.patch.dict(os.environ, {"ESTIGIA_AUTONOMIA": ""}):
            self.assertFalse(Interruptor("no_existe.off").desactivada())

    def test_traza(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "sub" / "traza.jsonl"
            Mision(cfg(), escenario(duracion_s=600.0), Plan(), Traza(ruta)).correr()
            filas = [json.loads(l) for l in ruta.read_text(encoding="utf-8").splitlines()]
        tipos = {f["tipo"] for f in filas}
        self.assertTrue({"ciclo", "telemetria"} <= tipos)
        ciclo = next(f for f in filas if f["tipo"] == "ciclo")
        self.assertIn("observacion", ciclo)
        self.assertIsNone(ciclo["respaldo_por"])

    def test_observacion_serializable(self):
        m = Mision(cfg(), escenario(), Plan())
        obs = m.observar()
        json.dumps(obs)
        self.assertEqual(obs["objetivos_pendientes"], ["valencia"])


class TestOperadorLLM(unittest.TestCase):
    def test_conversacion_con_herramientas(self):
        cliente, recibidos = llm_falso([
            {"content": "", "tool_calls": [llamada("fijar_consigna_calentador", celsius=8)]},
            {"content": "", "tool_calls": [llamada("terminar_ciclo", resumen="calentador a 8")]},
        ])
        op = LLM("falso", cliente=cliente)
        ejecutados = []
        resumen = op.ciclo({"t_s": 0}, lambda n, a: ejecutados.append((n, a)) or {"ok": True})
        self.assertEqual(resumen, "calentador a 8")
        self.assertEqual(ejecutados, [("fijar_consigna_calentador", {"celsius": 8})])
        # el resultado de la herramienta vuelve al modelo en la segunda llamada
        self.assertEqual(recibidos[1][-1]["role"], "tool")

    def test_argumentos_como_texto_json(self):
        cliente, _ = llm_falso([
            {"tool_calls": [{"function": {"name": "payload", "arguments": '{"encender": false}'}}]},
            {"content": "hecho"},
        ])
        ejecutados = []
        r = LLM("falso", cliente=cliente).ciclo({}, lambda n, a: ejecutados.append(a) or {"ok": True})
        self.assertEqual(ejecutados, [{"encender": False}])
        self.assertEqual(r, "hecho")

    def test_limite_de_llamadas(self):
        cliente, _ = llm_falso([{"tool_calls": [llamada("consultar_telemetria")]}] * 3)
        r = LLM("falso", max_llamadas=3, cliente=cliente).ciclo({}, lambda n, a: {"ok": True})
        self.assertIn("límite", r)

    def test_llm_en_la_mision(self):
        """Un LLM falso que no hace nada: el lazo funciona y no hay respaldo."""
        def cliente(_):
            return {"message": {"tool_calls": [llamada("terminar_ciclo", resumen="nada")]}}
        c = cfg()
        c["computador"]["factor_latencia"] = 1e6  # el cliente falso responde en microsegundos
        r = Mision(c, escenario(duracion_s=1200.0), LLM("falso", cliente=cliente)).correr()
        self.assertEqual(r["ciclos_respaldo"], 0)
        self.assertEqual(r["fallos_operador"], 0)
        self.assertGreater(r["energia_operador_wh"], 0)


if __name__ == "__main__":
    unittest.main()
