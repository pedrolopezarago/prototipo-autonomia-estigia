import unittest

from autonomia.comandos import CATALOGO, esquema_herramientas, validar_esquema


class TestEsquema(unittest.TestCase):
    def test_comando_valido(self):
        self.assertIsNone(validar_esquema("fijar_modo_adcs", {"modo": "nadir"}))
        self.assertIsNone(validar_esquema("solicitar_salida_modo_seguro", {}))

    def test_comando_desconocido(self):
        self.assertIn("desconocido", validar_esquema("apagar_obc", {}))

    def test_argumentos_no_objeto(self):
        self.assertIsNotNone(validar_esquema("payload", "encender"))

    def test_falta_parametro(self):
        self.assertIn("falta", validar_esquema("payload", {}))

    def test_tipo_incorrecto(self):
        self.assertIsNotNone(validar_esquema("payload", {"encender": "sí"}))
        # un booleano no vale como número
        self.assertIsNotNone(validar_esquema("fijar_consigna_calentador", {"celsius": True}))

    def test_enum(self):
        self.assertIsNotNone(validar_esquema("fijar_modo_adcs", {"modo": "giro_loco"}))
        self.assertIsNotNone(validar_esquema("reiniciar_subsistema", {"subsistema": "obc"}))

    def test_rango(self):
        self.assertIsNone(validar_esquema("fijar_consigna_calentador", {"celsius": 20}))
        self.assertIsNotNone(validar_esquema("fijar_consigna_calentador", {"celsius": 25}))
        self.assertIsNotNone(validar_esquema("fijar_consigna_calentador", {"celsius": -1}))

    def test_parametros_extra(self):
        self.assertIn("no esperados", validar_esquema("payload", {"encender": True, "fuerza": 9}))

    def test_esquema_herramientas_cubre_catalogo(self):
        nombres = {h["function"]["name"] for h in esquema_herramientas()}
        self.assertEqual(nombres, set(CATALOGO))


if __name__ == "__main__":
    unittest.main()
