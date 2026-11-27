import unittest

from autonomia.icd import (BYTES_ANOMALIA, BYTES_CABECERA_INFORME, BYTES_MUESTRA, Anomalia, Informe,
                           Volcado)
from autonomia.sim import calcular_efemerides

from util import cfg, efemerides, muestra


class TestOrbita(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = cfg()
        cls.ef = calcular_efemerides(c["orbita"], c["estacion"], 86400.0)

    def test_periodo_leo_500km(self):
        self.assertAlmostEqual(self.ef.periodo_s, 5677, delta=5)

    def test_pases_sobre_etsit(self):
        self.assertGreaterEqual(len(self.ef.pases), 4)
        for p in self.ef.pases:
            self.assertLess(p.aos, p.los)
            self.assertLess(p.dura_s, 900)          # LEO a 500 km: pases de minutos
            self.assertGreaterEqual(p.elev_max_deg, 15.0)

    def test_fraccion_eclipse(self):
        self.assertTrue(0.3 < self.ef.fraccion_eclipse(86400.0) < 0.42)

    def test_consultas(self):
        ef = efemerides()
        self.assertTrue(ef.en_eclipse(3000))
        self.assertFalse(ef.en_eclipse(5000))
        self.assertEqual(ef.pase_en(6100).aos, 6000)
        self.assertIsNone(ef.pase_en(7000))
        self.assertEqual([p.aos for p in ef.siguientes_pases(6000)], [12000])

    def test_sso_tiene_menos_pases(self):
        c = cfg()
        c["orbita"]["inclinacion_deg"] = 97.5
        sso = calcular_efemerides(c["orbita"], c["estacion"], 86400.0)
        self.assertLess(len(sso.pases), len(self.ef.pases))


class TestICD(unittest.TestCase):
    def test_tamanos(self):
        self.assertEqual(BYTES_MUESTRA, 18)
        v = Volcado([muestra(i * 5.0) for i in range(100)], [])
        self.assertEqual(v.bytes, 1800)

    def test_informe_compacto_y_truncado(self):
        an = [Anomalia("lcl_disparo", "ADCS", 100 + i, 110 + i, 2 + (i == 3), 0.0, 0.04) for i in range(50)]
        inf = Informe(1000.0, True, 1.0, an)
        self.assertEqual(len(inf.a_bytes()), BYTES_CABECERA_INFORME + 50 * BYTES_ANOMALIA + 1)   # +1: n.º de recomendaciones
        corto = inf.a_bytes(max_bytes=100)
        self.assertLessEqual(len(corto), 100)
        # la de severidad 3 va primero
        self.assertEqual(corto[BYTES_CABECERA_INFORME + 8], 3)   # tipo, subsistema, t_ini, dur, severidad

    def test_texto_opcional_cabe_en_lo_que_sobra(self):
        inf = Informe(0.0, True, 1.0, [], texto="x" * 1000)
        self.assertEqual(len(inf.a_bytes(max_bytes=400)), 400)


if __name__ == "__main__":
    unittest.main()
