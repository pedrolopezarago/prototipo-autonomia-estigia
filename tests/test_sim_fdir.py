import unittest

from autonomia.fdir import FDIR, ParamsFDIR
from autonomia.sim import Efemerides, Fallo, Planta, Ventana

P = 5640.0
EF = Efemerides(P, (0.62, 0.97), [Ventana(0, 0.20, 0.28)], [Ventana(0, 0.08, 0.105, "valencia")])


class TestEfemerides(unittest.TestCase):
    def test_orbita_y_fase(self):
        self.assertEqual(EF.orbita(P * 1.5), 1)
        self.assertAlmostEqual(EF.fase(P * 1.5), 0.5)

    def test_ventanas(self):
        self.assertTrue(EF.en_eclipse(0.7 * P))
        self.assertFalse(EF.en_eclipse(0.1 * P))
        self.assertTrue(EF.pase_activo(0.25 * P))
        self.assertFalse(EF.pase_activo(1.25 * P))  # el pase es solo en la órbita 0
        self.assertEqual(EF.objetivo_visible(0.09 * P), "valencia")
        self.assertIsNone(EF.objetivo_visible(0.2 * P))

    def test_proximos_eventos_ordenados_y_en_horizonte(self):
        ev = EF.proximos_eventos(0.0, 3000.0)
        self.assertEqual([e["evento"] for e in ev], ["objetivo_visible", "pase_estacion"])
        self.assertEqual(ev, sorted(ev, key=lambda e: e["empieza_en_s"]))
        self.assertTrue(all(e["empieza_en_s"] <= 3000 for e in ev))

    def test_evento_en_curso_empieza_en_cero(self):
        ev = EF.proximos_eventos(0.09 * P, 100.0)
        obj = next(e for e in ev if e["evento"] == "objetivo_visible")
        self.assertEqual(obj["empieza_en_s"], 0)


class TestPlanta(unittest.TestCase):
    def test_eclipse_descarga_bateria(self):
        planta = Planta(EF)
        planta.sat.t = 0.65 * P
        soc0 = planta.sat.eps.soc
        for _ in range(10):
            planta.paso()
        self.assertLess(planta.sat.eps.soc, soc0)

    def test_corte_por_subtension(self):
        planta = Planta(EF, carga_inicial=0.051)
        planta.sat.t = 0.65 * P
        planta.sat.payload.on = True
        eventos = []
        for _ in range(20):
            eventos += planta.paso()
        self.assertIn("corte_subtension", eventos)
        self.assertFalse(planta.sat.payload.on)

    def test_fallos_se_aplican_a_su_hora(self):
        planta = Planta(EF, [Fallo(t=50.0, tipo="rueda_bloqueada")])
        for _ in range(4):
            planta.paso()
        self.assertTrue(planta.sat.adcs.ruedas_ok)
        ev = planta.paso() + planta.paso()
        self.assertIn("fallo:rueda_bloqueada", ev)
        self.assertFalse(planta.sat.adcs.ruedas_ok)

    def test_seu_obc_entra_en_modo_seguro(self):
        planta = Planta(EF, [Fallo(t=0.0, tipo="seu_obc")])
        planta.sat.payload.on = True
        planta.paso()
        self.assertTrue(planta.sat.modo_seguro)
        self.assertFalse(planta.sat.payload.on)

    def test_fallo_desconocido(self):
        planta = Planta(EF, [Fallo(t=0.0, tipo="meteorito")])
        with self.assertRaises(ValueError):
            planta.paso()

    def test_captura_borrosa_si_apunta_mal(self):
        planta = Planta(EF)
        planta.sat.adcs.error_deg = 5.0
        self.assertFalse(planta.capturar("valencia").buena)
        planta.sat.adcs.error_deg = 1.0
        self.assertTrue(planta.capturar("valencia").buena)

    def test_descarga_en_pase(self):
        planta = Planta(EF)
        planta.capturar("valencia")
        s = planta.sat
        s.t, s.comms.tx_on, s.adcs.modo, s.adcs.error_deg = 0.20 * P, True, "nadir", 0.5
        ev = []
        for _ in range(15):  # 20 MB a 0.2 MB/s = 100 s
            ev += planta.paso()
        self.assertIn("imagen_descargada:valencia", ev)
        self.assertEqual(s.obdh.usado_mb, 0)


class TestFDIR(unittest.TestCase):
    def test_soc_critico(self):
        planta = Planta(EF, carga_inicial=0.10)
        f = FDIR(planta, ParamsFDIR())
        self.assertTrue(f.revisar()[0].startswith("entrada_modo_seguro"))
        self.assertTrue(planta.sat.modo_seguro)
        self.assertEqual(f.revisar(), [])  # ya está dentro: no vuelve a entrar
        self.assertEqual(f.entradas, 1)

    def test_temperatura(self):
        planta = Planta(EF)
        planta.sat.termico.temp_bateria = 45.0
        self.assertTrue(FDIR(planta, ParamsFDIR()).revisar())

    def test_ruedas_saturadas(self):
        planta = Planta(EF)
        planta.sat.adcs.momento = 1.0
        self.assertIn("saturadas", FDIR(planta, ParamsFDIR()).revisar()[0])

    def test_error_apuntamiento_sostenido(self):
        planta = Planta(EF)
        planta.sat.adcs.modo, planta.sat.adcs.error_deg = "nadir", 40.0
        f = FDIR(planta, ParamsFDIR(pasos_error_max=3))
        self.assertEqual(f.revisar(), [])
        self.assertEqual(f.revisar(), [])
        self.assertTrue(f.revisar())

    def test_nominal_no_hace_nada(self):
        planta = Planta(EF)
        self.assertEqual(FDIR(planta, ParamsFDIR()).revisar(), [])
        self.assertFalse(planta.sat.modo_seguro)


if __name__ == "__main__":
    unittest.main()
