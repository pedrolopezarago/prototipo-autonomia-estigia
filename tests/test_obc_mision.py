"""OBC simulado, cronograma del pase, árbitro de peticiones y escenarios completos."""
import json
import tempfile
import unittest
from pathlib import Path

from autonomia.evaluar import cargar_escenario, comprobar, evaluar_escenario
from autonomia.mision import Mision, fusionar
from autonomia.traza import Traza

from util import RAIZ, cfg, efemerides

DURACION = 13000.0   # dos pases sintéticos: 6000–6400 y 12000–12400


BAJA = {"eps": {"generacion_iluminado_w": 2.0}, "autonomia": {"generacion_esperada_w": 2.0}}


def mision(carga=0.8, modo="ACTIVA", fallos=(), telecomandos=(), traza=None, **config):
    c = cfg()
    c["eps"]["carga_inicial"] = carga
    c["autonomia"]["modo_inicial"] = modo
    esc = {"duracion_s": DURACION, "fallos": list(fallos), "telecomandos": list(telecomandos),
           "config": config}
    return Mision(c, esc, traza=traza, efemerides=efemerides())


def registrar(m: Mision) -> list[dict]:
    """Corre la misión paso a paso guardando el estado relevante."""
    estados, t = [], 0.0
    while t < m.duracion:
        m.planta.paso(t)
        while m._cuelgues and m._cuelgues[0] <= t:
            m._cuelgues.pop(0)
            m.cm5.colgar(t)
        m.obc.paso(t)
        m.cm5.paso(t, m.obc)
        estados.append({"t": t, "cm5": m.cm5.encendida, "rf": m.obc.rf, "modo": m.obc.modo,
                        "ttc": m.planta.ttc_tx, "lora": m.chatbot.activo, "cu_w": m.planta.carga_util_w})
        t += m.dt
    return estados


def primero(estados, cond):
    return next(e["t"] for e in estados if cond(e))


class TestCronograma(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = mision()
        cls.e = registrar(cls.m)
        cls.pp = cls.m.cfg["pase"]

    def test_cm5_se_enciende_en_aos_menos_t1(self):
        self.assertAlmostEqual(primero(self.e, lambda e: e["cm5"]), 6000 - self.pp["t1_s"], delta=5)

    def test_ttc_en_aos_y_lora_a_los_45s(self):
        self.assertAlmostEqual(primero(self.e, lambda e: e["rf"] == "ttc"), 6000, delta=5)
        self.assertAlmostEqual(primero(self.e, lambda e: e["rf"] == "lora"), 6000 + self.pp["lora_s"], delta=5)

    def test_nunca_ttc_y_lora_a_la_vez(self):
        self.assertFalse(any(e["ttc"] and e["rf"] == "lora" for e in self.e))
        self.assertEqual(self.m.obc.tx_simultaneas, 0)

    def test_cm5_apagada_fuera_de_pase(self):
        fuera = [e for e in self.e if e["t"] < 5800 or 6405 < e["t"] < 11800]
        self.assertFalse(any(e["cm5"] or e["cu_w"] for e in fuera))

    def test_modos(self):
        ini = 6000 - self.pp["t1_s"] + 10
        self.assertEqual({e["modo"] for e in self.e if ini < e["t"] < 6390}, {"NOMINAL"})
        self.assertEqual({e["modo"] for e in self.e if 6410 < e["t"] < 11800}, {"ESPERA"})

    def test_informe_y_bajada(self):
        self.assertEqual(len(self.m.tierra.informes), 2)
        self.assertGreater(self.m.tierra.bytes_bajados, 0)

    def test_peor_caso_10w_mientras_esta_encendida(self):
        self.assertEqual({e["cu_w"] for e in self.e if e["cm5"]}, {self.m.cfg["carga_util"]["peor_caso_w"]})


class TestOBC(unittest.TestCase):
    def test_salud_fallida_lleva_a_seguro(self):
        m = mision(carga=0.45, **BAJA)
        r = m.correr()
        self.assertEqual(r["pases_carga_util"], 0)
        self.assertGreaterEqual(r["pases_salud_fallida"], 1)
        self.assertGreaterEqual(r["entradas_seguro"], 1)

    def test_fdir_soc_critico(self):
        m = mision(carga=0.2)
        m.correr()
        self.assertEqual(m.obc.eventos[0].tipo, "ENTRADA_SEGURO")
        self.assertEqual(m.obc.eventos[0].t, 0.0)

    def test_seu_reinicia_en_seguro(self):
        m = mision(fallos=[{"tipo": "seu_obc", "t": 3000.0}])
        r = m.correr()
        self.assertEqual([e.tipo for e in m.obc.eventos[:2]], ["REINICIO_OBC", "ENTRADA_SEGURO"])
        self.assertEqual(r["pases_carga_util"], 1)    # el primer pase es solo TTC

    def test_watchdog_reinicia_la_cm5(self):
        m = mision(fallos=[{"tipo": "cm5_colgada", "t": 6100.0}])
        r = m.correr()
        self.assertIn("WATCHDOG_CM5", [e.tipo for e in m.obc.eventos])
        self.assertEqual(r["entradas_seguro"], 0)
        self.assertEqual(r["detectados_bordo"], 1)    # lo cuenta el informe del pase siguiente


class TestArbitro(unittest.TestCase):
    def test_activa_cierra_el_pase(self):
        m = mision(carga=0.56, **BAJA)
        r = m.correr()
        self.assertGreaterEqual(r["cierres_aceptados"], 1)
        self.assertTrue(any(p["cerrado_antes"] for p in m.obc.resumen_pases))
        self.assertEqual(r["mensajes_perdidos_cierre"], 0)   # el cierre respeta t2

    def test_sombra_registra_y_no_cierra(self):
        m = mision(carga=0.56, modo="SOMBRA", **BAJA)
        r = m.correr()
        self.assertGreaterEqual(r["peticiones_sombra"], 1)
        self.assertEqual(r["cierres_aceptados"], 0)
        self.assertFalse(any(p["cerrado_antes"] for p in m.obc.resumen_pases))

    def test_telecomando_off(self):
        m = mision(carga=0.56, **BAJA, telecomandos=[{"t": 0.0, "comando": "AUTONOMIA_MODO", "valor": "OFF"}])
        r = m.correr()
        self.assertEqual(m.servicio.modo, "OFF")
        self.assertEqual(r["cierres_aceptados"], 0)
        self.assertLessEqual(r["informes_entregados"], 1)   # el del primer pase sale antes del telecomando


class TestTrazaYEvaluacion(unittest.TestCase):
    def test_traza(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "traza.jsonl"
            mision(traza=Traza(ruta)).correr()
            tipos = {json.loads(l)["tipo"] for l in ruta.read_text(encoding="utf-8").splitlines()}
        self.assertTrue({"pase", "bajada", "informe", "telemetria"} <= tipos)

    def test_comprobar(self):
        r = {"detectados_bordo": 1, "cortes_subtension": 1}
        self.assertEqual(comprobar(r, {"min_detectados_bordo": 1}), [])
        self.assertEqual(len(comprobar(r, {"min_detectados_bordo": 2, "max_cortes_subtension": 0})), 2)

    def test_fusionar(self):
        self.assertEqual(fusionar({"a": {"b": 1, "c": 2}}, {"a": {"b": 3}}), {"a": {"b": 3, "c": 2}})

    def test_fallo_en_pase_inexistente(self):
        with self.assertRaises(ValueError):
            mision(fallos=[{"tipo": "lcl_disparo", "pase": 9}])


class TestEscenarios(unittest.TestCase):
    def test_todos_los_escenarios(self):
        for ruta in sorted((RAIZ / "escenarios").glob("*.toml")):
            with self.subTest(ruta.stem):
                esc = cargar_escenario(ruta)
                self.assertTrue(esc.get("descripcion"))
                self.assertTrue(esc.get("criterios"))
                r = evaluar_escenario(cfg(), esc)
                self.assertEqual(r["incumplidos"], [])
                self.assertEqual(r["tx_simultaneas"], 0)


if __name__ == "__main__":
    unittest.main()
