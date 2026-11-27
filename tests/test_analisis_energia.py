import random
import unittest

from autonomia.analisis import detectar, factor_generacion
from autonomia.decisores import Reglas
from autonomia.energia import prever_soc
from autonomia.icd import Evento

from util import muestra, p_autonomia

P = p_autonomia()


def orbita_nominal(n_orbitas=2, ruido=0.03, semilla=0, **campos):
    """Muestras de 5 s: 60 % iluminado, 40 % eclipse con el calentador al 50 %."""
    rng = random.Random(semilla)
    out, t = [], 0.0
    for _ in range(n_orbitas):
        for i in range(680):
            out.append(muestra(t, p_gen=3.5 * (1 + rng.gauss(0, ruido)), luz=True, **campos))
            t += 5
        for i in range(450):
            out.append(muestra(t, p_gen=0.0, luz=False, calentador=i % 2 == 0, **campos))
            t += 5
    return out


class TestAnalisis(unittest.TestCase):
    def tipos(self, muestras, eventos=()):
        return [a.tipo for a in detectar(muestras, list(eventos), P)]

    def test_nominal_sin_anomalias(self):
        for semilla in range(5):
            self.assertEqual(self.tipos(orbita_nominal(semilla=semilla)), [])

    def test_lcl_disparo_corto(self):
        m = orbita_nominal()
        m[100] = muestra(m[100].t, i_adcs=0.0, lcl_adcs=False)
        m[101] = muestra(m[101].t, i_adcs=0.0, lcl_adcs=False)
        an = detectar(m, [], P)
        self.assertEqual([a.tipo for a in an], ["lcl_disparo"])
        self.assertEqual((an[0].t_ini, an[0].t_fin), (500.0, 505.0))

    def test_limites_soc_y_temperatura(self):
        m = orbita_nominal(soc=0.2)
        self.assertIn("soc_bajo", self.tipos(m))
        m = orbita_nominal(t_bat=2.0)
        self.assertIn("temperatura_bateria", self.tipos(m))

    def test_generacion_baja(self):
        m = [muestra(x.t, p_gen=x.p_gen * 0.6, luz=x.luz, calentador=x.calentador) for x in orbita_nominal()]
        self.assertEqual(self.tipos(m).count("generacion_baja"), 2)
        self.assertAlmostEqual(factor_generacion(m, P), 0.6, delta=0.02)

    def test_arco_corto_no_cuenta(self):
        m = [muestra(i * 5.0, p_gen=0.5, luz=True) for i in range(P["muestras_min_arco"] - 1)]
        self.assertEqual(self.tipos(m), [])

    def test_calentador_excesivo(self):
        m = [muestra(x.t, p_gen=x.p_gen, luz=x.luz, calentador=not x.luz) for x in orbita_nominal()]
        self.assertEqual(self.tipos(m).count("calentador_excesivo"), 2)

    def test_eventos(self):
        ev = [Evento(10, "REINICIO_OBC"), Evento(11, "ENTRADA_SEGURO"), Evento(50, "SALIDA_SEGURO"),
              Evento(90, "WATCHDOG_CM5")]
        self.assertEqual(self.tipos([], ev), ["reinicio_obc", "entrada_seguro", "watchdog_cm5"])


class TestEnergia(unittest.TestCase):
    def prev(self, soc, t=100.0, fin=400.0, proximo=6000.0):
        return prever_soc(P, soc, t, fin, proximo, fraccion_eclipse=0.38)

    def test_cerrar_en_el_limite_deja_el_objetivo(self):
        d = self.prev(0.55)
        # cerrar dentro de cerrar_en_s: si_cierra menos lo gastado hasta entonces = objetivo
        gastado = P["potencia_carga_util_w"] * d["cerrar_en_s"] / 3600 / P["capacidad_wh"]
        self.assertAlmostEqual(d["soc_proximo_si_cierra"] - gastado, d["objetivo"], places=3)

    def test_mas_generacion_mas_soc(self):
        a = prever_soc(P, 0.6, 0, 300, 6000, 0.38, factor_generacion=1.0)
        b = prever_soc(P, 0.6, 0, 300, 6000, 0.38, factor_generacion=0.6)
        self.assertGreater(a["soc_proximo_si_sigue"], b["soc_proximo_si_sigue"])

    def test_reglas(self):
        r = Reglas(30)
        self.assertFalse(r.decidir_cierre(self.prev(0.9))[0])     # sobra energía
        cerrar, motivo = r.decidir_cierre(self.prev(0.45))       # ya no llega ni cerrando
        self.assertTrue(cerrar)
        self.assertIn("SoC previsto", motivo)
        d = self.prev(0.50)
        self.assertLess(d["soc_proximo_si_sigue"], d["objetivo"])
        self.assertGreater(d["cerrar_en_s"], 30)
        self.assertFalse(r.decidir_cierre(d)[0])                  # hará falta cerrar, pero todavía no


if __name__ == "__main__":
    unittest.main()
