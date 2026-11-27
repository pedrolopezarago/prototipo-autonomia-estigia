"""Cada regla G1..G9 del guardián, comprobada por separado."""
import unittest

from autonomia.guardian import Guardian, ParamsGuardian
from autonomia.sim import Efemerides, Planta, Ventana

P = 5640.0
# Objetivo 'valencia' visible en fase [0.08, 0.105) de la órbita 0; pase en [0.20, 0.28)
EF = Efemerides(P, (0.62, 0.97), [Ventana(0, 0.20, 0.28)], [Ventana(0, 0.08, 0.105, "valencia")])
T_OBJETIVO = 0.09 * P
T_PASE = 0.24 * P
T_NADA = 0.50 * P


def montar(t=T_NADA, soc=0.7):
    planta = Planta(EF, carga_inicial=soc)
    planta.sat.t = t
    return planta, Guardian(planta, EF, ParamsGuardian())


class TestGuardian(unittest.TestCase):
    def test_lectura_siempre_permitida(self):
        planta, g = montar()
        planta.sat.modo_seguro = True
        self.assertIsNone(g.validar("consultar_telemetria", {}))

    def test_g1_esquema(self):
        _, g = montar()
        self.assertTrue(g.validar("apagar_fdir", {}).startswith("G1"))

    def test_g2_modo_seguro(self):
        planta, g = montar()
        planta.sat.modo_seguro = True
        self.assertTrue(g.validar("payload", {"encender": True}).startswith("G2"))
        self.assertIsNone(g.validar("fijar_consigna_calentador", {"celsius": 10}))

    def test_g3_salida_modo_seguro(self):
        planta, g = montar(soc=0.7)
        s = planta.sat
        self.assertTrue(g.validar("solicitar_salida_modo_seguro", {}).startswith("G3"))  # no está en modo seguro
        s.modo_seguro, s.t_entrada_modo_seguro = True, s.t
        self.assertIn("permanencia", g.validar("solicitar_salida_modo_seguro", {}))
        s.t += 1200
        self.assertIsNone(g.validar("solicitar_salida_modo_seguro", {}))

    def test_g3_soc_bajo(self):
        planta, g = montar(soc=0.3)
        s = planta.sat
        s.modo_seguro, s.t_entrada_modo_seguro = True, s.t - 5000
        self.assertIn("SoC", g.validar("solicitar_salida_modo_seguro", {}))

    def test_g4_payload(self):
        _, g = montar(soc=0.3)
        self.assertTrue(g.validar("payload", {"encender": True}).startswith("G4"))
        self.assertIsNone(g.validar("payload", {"encender": False}))  # apagar siempre se puede

    def test_g4_temperatura(self):
        planta, g = montar()
        planta.sat.termico.temp_bateria = -2.0
        self.assertTrue(g.validar("payload", {"encender": True}).startswith("G4"))

    def test_g5_captura(self):
        planta, g = montar(t=T_OBJETIVO)
        s = planta.sat
        self.assertIn("cámara", g.validar("capturar_imagen", {"objetivo": "valencia"}))
        s.payload.on = True
        self.assertIn("target_pointing", g.validar("capturar_imagen", {"objetivo": "valencia"}))
        s.adcs.modo = "target_pointing"
        s.adcs.error_deg = 5.0
        self.assertIn("apuntamiento", g.validar("capturar_imagen", {"objetivo": "valencia"}))
        s.adcs.error_deg = 0.5
        self.assertIn("no es visible", g.validar("capturar_imagen", {"objetivo": "teide"}))
        self.assertIsNone(g.validar("capturar_imagen", {"objetivo": "valencia"}))

    def test_g5_fuera_de_ventana(self):
        planta, g = montar(t=T_NADA)
        s = planta.sat
        s.payload.on, s.adcs.modo, s.adcs.error_deg = True, "target_pointing", 0.5
        self.assertTrue(g.validar("capturar_imagen", {"objetivo": "valencia"}).startswith("G5"))

    def test_g6_transmisor(self):
        _, g = montar(t=T_NADA)
        self.assertIn("pase", g.validar("transmisor", {"encender": True}))
        _, g = montar(t=T_PASE, soc=0.2)
        self.assertIn("SoC", g.validar("transmisor", {"encender": True}))
        _, g = montar(t=T_PASE)
        self.assertIsNone(g.validar("transmisor", {"encender": True}))

    def test_g7_ruedas(self):
        planta, g = montar()
        planta.sat.adcs.ruedas_ok = False
        self.assertTrue(g.validar("fijar_modo_adcs", {"modo": "nadir"}).startswith("G7"))
        self.assertIsNone(g.validar("fijar_modo_adcs", {"modo": "sun_pointing"}))
        planta.sat.adcs.ruedas_ok, planta.sat.adcs.momento = True, 0.96
        self.assertIn("saturadas", g.validar("fijar_modo_adcs", {"modo": "target_pointing"}))

    def test_g8_un_reinicio_por_orbita(self):
        planta, g = montar()
        self.assertIsNone(g.validar("reiniciar_subsistema", {"subsistema": "comms"}))
        self.assertTrue(g.validar("reiniciar_subsistema", {"subsistema": "comms"}).startswith("G8"))
        self.assertIsNone(g.validar("reiniciar_subsistema", {"subsistema": "payload"}))
        planta.sat.t += P  # órbita siguiente
        self.assertIsNone(g.validar("reiniciar_subsistema", {"subsistema": "comms"}))

    def test_g9_max_actuaciones(self):
        _, g = montar()
        for _ in range(ParamsGuardian().max_actuaciones):
            self.assertIsNone(g.validar("fijar_consigna_calentador", {"celsius": 5}))
        self.assertTrue(g.validar("fijar_consigna_calentador", {"celsius": 5}).startswith("G9"))
        g.nuevo_ciclo()
        self.assertIsNone(g.validar("fijar_consigna_calentador", {"celsius": 5}))

    def test_rechazo_no_cuenta_como_actuacion(self):
        _, g = montar(t=T_NADA)
        for _ in range(20):
            g.validar("transmisor", {"encender": True})  # rechazado por G6
        self.assertIsNone(g.validar("fijar_consigna_calentador", {"celsius": 5}))


if __name__ == "__main__":
    unittest.main()
