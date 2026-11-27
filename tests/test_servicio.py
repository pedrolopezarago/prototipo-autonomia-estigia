import os
import unittest
from unittest import mock

from autonomia.decisores import DecisorLLM
from autonomia.icd import Evento, TelemetriaViva, Volcado
from autonomia.interruptor import Interruptor
from autonomia.servicio import ServicioAutonomia
from autonomia.sim.lora import Chatbot

from util import muestra, p_autonomia


def volcado(n=1000, lcl_en=None):
    m = [muestra(i * 5.0) for i in range(n)]
    if lcl_en is not None:
        m[lcl_en] = muestra(lcl_en * 5.0, i_adcs=0.0, lcl_adcs=False)
    return Volcado(m, [Evento(1.0, "REINICIO_OBC")])


class Roto:
    nombre = "roto"

    def decidir_cierre(self, prevision):
        raise TimeoutError("sin respuesta")

    def resumen(self, informe):
        raise TimeoutError("sin respuesta")


def tv(soc):
    return TelemetriaViva(0.0, soc, 0.0, 11.0, 18.0, True)


class TestServicio(unittest.TestCase):
    def test_off_no_hace_nada(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="OFF"))
        self.assertEqual(s.preparar_informe(0, volcado(), 100), (None, 0.0))
        self.assertEqual(s.vigilar(0, tv(0.4), 300, 6000, 0.38), [])

    def test_informe_completo(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="SOMBRA"))
        inf, dur = s.preparar_informe(0, volcado(lcl_en=10), 100)
        self.assertTrue(inf.completo)
        self.assertAlmostEqual(dur, 1000 * s.p["coste_analisis_s_muestra"])
        self.assertEqual(sorted(a.tipo for a in inf.anomalias), ["lcl_disparo", "reinicio_obc"])

    def test_sin_tiempo_analiza_lo_mas_reciente(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA", coste_analisis_s_muestra=0.1))
        v = volcado(n=1000, lcl_en=10)          # el LCL está al principio del registro
        inf, dur = s.preparar_informe(0, v, disponible_s=50)   # da para 500 de 1000 muestras
        self.assertFalse(inf.completo)
        self.assertEqual(inf.cobertura, 0.5)
        self.assertEqual([a.tipo for a in inf.anomalias], ["reinicio_obc"])   # los eventos siempre entran
        self.assertEqual(dur, 50)

    def test_avisos_solo_severidad_alta(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        inf, _ = s.preparar_informe(0, volcado(lcl_en=10), 100)
        self.assertEqual([p.tipo for p in s.avisos(inf)], ["AVISO_ANOMALIA"])

    def test_vigilancia_pide_cierre_una_vez(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        s.nuevo_encendido()
        p = s.vigilar(100, tv(0.45), 400, 6000, 0.38)
        self.assertEqual([x.tipo for x in p], ["CERRAR_PASE"])
        self.assertEqual(s.vigilar(200, tv(0.40), 400, 6000, 0.38), [])
        s.nuevo_encendido()
        self.assertEqual(len(s.vigilar(300, tv(0.40), 400, 6000, 0.38)), 1)

    def test_vigilancia_respeta_periodo(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        s.vigilar(100, tv(0.9), 400, 6000, 0.38)
        self.assertIsNone(s.vigilar(110, tv(0.9), 400, 6000, 0.38) or None)
        self.assertEqual(s.ultima_prevision["soc"], 0.9)

    def test_decisor_roto_usa_reglas(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA", resumen_llm=True), Roto())
        self.assertEqual(len(s.vigilar(100, tv(0.45), 400, 6000, 0.38)), 1)
        s.preparar_informe(0, volcado(), 100)
        self.assertEqual(s.fallos_decisor, 2)

    def test_interruptor(self):
        with mock.patch.dict(os.environ, {"ESTIGIA_AUTONOMIA": "off"}):
            s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"), interruptor=Interruptor("no_existe.off"))
            self.assertFalse(s.activo)

    def test_modo_invalido(self):
        with self.assertRaises(ValueError):
            ServicioAutonomia(p_autonomia()).fijar_modo("ENCENDIDA")


class TestDecisorLLM(unittest.TestCase):
    def cliente(self, contenido):
        return lambda mensajes: {"message": {"content": contenido}}

    def test_cierre(self):
        d = DecisorLLM("falso", cliente=self.cliente('{"cerrar": true, "motivo": "batería"}'))
        self.assertEqual(d.decidir_cierre({"soc": 0.5}), (True, "batería"))

    def test_respuesta_invalida_lanza(self):
        d = DecisorLLM("falso", cliente=self.cliente('{"cerrar": "quizá"}'))
        with self.assertRaises(ValueError):
            d.decidir_cierre({})

    def test_resumen(self):
        d = DecisorLLM("falso", cliente=self.cliente('{"resumen": "Un LCL saltó."}'))
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA", resumen_llm=True), d)
        inf, _ = s.preparar_informe(0, volcado(lcl_en=3), 100)
        self.assertEqual(inf.texto, "Un LCL saltó.")


class TestChatbot(unittest.TestCase):
    def chat(self, usuarios=1, intervalo=60.0):
        return Chatbot({"ttft_s": 2.0, "tokens_respuesta": 60, "tokens_s": 5.0},
                       {"usuarios": usuarios, "intervalo_s": intervalo, "semilla": 0})

    def test_responde_en_su_tiempo(self):
        c = self.chat()
        c.abrir(0.0)
        for t in range(0, 300, 5):
            c.paso(float(t), True)
        self.assertGreaterEqual(c.respondidos, 3)
        self.assertEqual(c.perdidos_cierre, 0)

    def test_sin_admision_se_rechaza(self):
        c = self.chat()
        c.abrir(0.0)
        c.cerrar_admision()
        for t in range(0, 300, 5):
            c.paso(float(t), True)
        self.assertEqual(c.respondidos, 0)
        self.assertEqual(c.rechazados_cierre, c.enviados)

    def test_saturacion_pierde_al_cerrar(self):
        c = self.chat(usuarios=10, intervalo=30.0)
        c.abrir(0.0)
        for t in range(0, 200, 5):
            c.paso(float(t), True)
        c.cerrar()
        self.assertGreater(c.perdidos_cierre, 0)
        self.assertEqual(c.enviados, c.respondidos + c.perdidos_cierre + c.rechazados_cierre)


if __name__ == "__main__":
    unittest.main()
