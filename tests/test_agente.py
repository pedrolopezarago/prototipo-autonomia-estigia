import json
import subprocess
import sys
import unittest

from autonomia.agente import ClienteMCP, EnProceso, Stdio, crear_agente, crear_servidor, validar
from autonomia.agente.llm import ClienteOllama, ClienteOpenAI, Llamada, Respuesta
from autonomia.icd import Evento, MensajeEfemerides, TelemetriaViva, Volcado
from autonomia.servicio import ServicioAutonomia

from util import RAIZ, cfg, muestra, p_autonomia


class Guionado:
    """LLM falso: devuelve las respuestas dadas, en orden, y apunta lo que vio."""
    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.vistos = []

    def responder(self, mensajes, tools):
        self.vistos.append(([dict(m) for m in mensajes], [t["name"] for t in tools]))
        return self.respuestas.pop(0) if self.respuestas else Respuesta("fin")


class Caido:
    def responder(self, mensajes, tools):
        raise TimeoutError("Ollama no responde")


def llamar(nombre, **args):
    return Llamada(nombre, nombre, args)


def volcado(lcl_en=10):
    m = [muestra(i * 5.0) for i in range(1000)]
    m[lcl_en] = muestra(lcl_en * 5.0, i_adcs=0.0, lcl_adcs=False)
    return Volcado(m, [Evento(1.0, "REINICIO_OBC")])


def tv(soc, t=0.0):
    return TelemetriaViva(t, soc, 0.0, 11.0, 18.0, True)


EFEM = MensajeEfemerides(((6000.0, 6400.0),), 0.38)


def servicio(llm, hardware="jetson_orin_nano", **p):
    c = cfg(agente={"hardware": hardware})
    return ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA", **p), agente=crear_agente(c, llm=llm))


def entorno(t=0.0, aos=None):
    return {"efemerides": EFEM, "aos": aos, "fase": "lora", "modo_obc": "NOMINAL", "tv": tv(0.5, t), "fin_pase": 400.0}


class TestValidar(unittest.TestCase):
    E = {"type": "object", "additionalProperties": False, "required": ["n"],
         "properties": {"n": {"type": "integer", "minimum": 1, "maximum": 3},
                        "s": {"type": "string", "maxLength": 4}, "e": {"type": "string", "enum": ["a", "b"]}}}

    def test_casos(self):
        self.assertIsNone(validar(self.E, {"n": 2, "s": "ab", "e": "a"}))
        self.assertIn("falta", validar(self.E, {}))
        self.assertIn("> 3", validar(self.E, {"n": 9}))
        self.assertIn("integer", validar(self.E, {"n": True}))       # un bool no es un entero
        self.assertIn("caracteres", validar(self.E, {"n": 1, "s": "abcdef"}))
        self.assertIn("no es uno de", validar(self.E, {"n": 1, "e": "z"}))
        self.assertIn("no admitidos", validar(self.E, {"n": 1, "x": 0}))


class TestMCP(unittest.TestCase):
    def setUp(self):
        self.s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        self.s._volcado = volcado()
        self.srv = crear_servidor(cfg()["agente"])
        self.srv.ctx = self.s.contexto(100.0, "manual", entorno(100.0))
        self.c = ClienteMCP(EnProceso(self.srv))

    def test_inicializar_y_listar(self):
        r = self.c.inicializar()
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertEqual(r["serverInfo"]["name"], "estigia-autonomia")
        tools = {t["name"]: t for t in self.c.listar_herramientas()}
        self.assertEqual(len(tools), 16)
        self.assertTrue(tools["prever_energia"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["pedir_cierre_pase"]["annotations"]["readOnlyHint"])

    def test_perfil_filtra(self):
        self.srv.perfil = {"estado_satelite"}
        self.assertEqual([t["name"] for t in self.c.listar_herramientas()], ["estado_satelite"])
        r = self.c.llamar("prever_energia", {})
        self.assertTrue(r["isError"])
        self.assertIn("no está disponible", r["structuredContent"]["rechazada"])

    def test_llamada_lectura(self):
        r = self.c.llamar("prever_energia", {"cerrar_en_s": 60})
        self.assertFalse(r["isError"])
        d = json.loads(r["content"][0]["text"])
        self.assertLess(d["soc_proximo_si_cierra_en"], d["soc_proximo_si_cierra"])

    def test_errores_protocolo(self):
        self.assertTrue(self.c.llamar("apagar_eps", {})["isError"])
        resp = self.srv.manejar({"jsonrpc": "2.0", "id": 9, "method": "sampling/createMessage"})
        self.assertEqual(resp["error"]["code"], -32601)
        self.assertIsNone(self.srv.manejar({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_recursos(self):
        r = self.srv.manejar({"jsonrpc": "2.0", "id": 1, "method": "resources/read",
                              "params": {"uri": "estigia://procedimientos/cierre_de_pase"}})
        self.assertIn("cerrar_en_s", r["result"]["contents"][0]["text"])


class TestGuardia(unittest.TestCase):
    def setUp(self):
        self.s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        self.s._volcado = volcado()
        self.srv = crear_servidor(cfg()["agente"])
        self.ctx = self.s.contexto(100.0, "manual", entorno(100.0))
        self.srv.ctx = self.ctx

    def test_off_bloquea_acciones_no_lecturas(self):
        self.ctx.modo = "OFF"
        self.assertTrue(self.srv.llamar("pedir_cierre_pase", {"motivo": "x"})["isError"])
        self.assertFalse(self.srv.llamar("estado_satelite", {})["isError"])

    def test_presupuesto_por_pase(self):
        for _ in range(3):
            self.assertFalse(self.srv.llamar("enviar_aviso", {"tipo": "soc_bajo", "severidad": 2, "motivo": "m"})["isError"])
        self.srv.guardia.nueva_activacion()
        r = self.srv.llamar("enviar_aviso", {"tipo": "soc_bajo", "severidad": 2, "motivo": "m"})
        self.assertIn("por pase", r["structuredContent"]["rechazada"])
        self.srv.guardia.nuevo_pase()
        self.assertFalse(self.srv.llamar("enviar_aviso", {"tipo": "soc_bajo", "severidad": 2, "motivo": "m"})["isError"])

    def test_ajuste_en_rango_y_solo_activa(self):
        r = self.srv.llamar("ajustar_parametro", {"nombre": "margen_soc", "valor": 0.5, "motivo": "m"})
        self.assertIn("fuera del rango", r["structuredContent"]["rechazada"])
        r = self.srv.llamar("ajustar_parametro", {"nombre": "soc_min_carga_util", "valor": 0.1, "motivo": "m"})
        self.assertIn("no es uno de", r["structuredContent"]["rechazada"])
        self.srv.llamar("ajustar_parametro", {"nombre": "margen_soc", "valor": 0.06, "motivo": "m"})
        self.assertEqual(self.s.p["margen_soc"], 0.06)
        self.ctx.modo = "SOMBRA"
        r = self.srv.llamar("ajustar_parametro", {"nombre": "margen_soc", "valor": 0.08, "motivo": "m"})
        self.assertEqual(r["structuredContent"]["estado"], "no_aplicado_sombra")
        self.assertEqual(self.s.p["margen_soc"], 0.06)

    def test_ventana(self):
        r = self.srv.llamar("priorizar_bajada", {"t_ini": 0, "t_fin": 1e6, "motivo": "todo"})
        self.assertIn("ventana_max_s", r["structuredContent"]["rechazada"])
        r = self.srv.llamar("priorizar_bajada", {"t_ini": 1e6, "t_fin": 1e6 + 60, "motivo": "fuera"})
        self.assertIn("registro", r["structuredContent"]["rechazada"])
        r = self.srv.llamar("priorizar_bajada", {"t_ini": 0, "t_fin": 120, "motivo": "lcl"})
        self.assertFalse(r["isError"])
        pet = self.s.sacar_salida()[0]
        self.assertEqual((pet.tipo, pet.datos, pet.origen), ("PRIORIZAR_BAJADA", {"t_ini": 0, "t_fin": 120}, "agente"))

    def test_informe_solo_al_prepararlo(self):
        r = self.srv.llamar("escribir_resumen", {"texto": "hola"})
        self.assertIn("antes del AOS", r["structuredContent"]["rechazada"])


class TestAgente(unittest.TestCase):
    def test_vigilancia_en_banda_cierra_con_retraso(self):
        llm = Guionado(Respuesta("", [llamar("pedir_cierre_pase", motivo="SoC")]), Respuesta("hecho"))
        s = servicio(llm)
        s.nuevo_encendido()
        peticiones = s.vigilar(100, tv(0.45), 400, 6000, 0.38, entorno(100.0))
        self.assertEqual([(p.tipo, p.origen) for p in peticiones], [("CERRAR_PASE", "agente")])
        self.assertGreater(peticiones[0].t, 100 + 8)          # carga del modelo + inferencia
        self.assertIn("pedir_cierre_pase", llm.vistos[0][1])
        self.assertNotIn("escribir_resumen", llm.vistos[0][1])
        self.assertIn("prevision", json.loads(llm.vistos[0][0][1]["content"]))   # contexto precargado

    def test_fuera_de_banda_no_gasta_llm(self):
        llm = Guionado()
        s = servicio(llm)
        self.assertEqual(s.vigilar(100, tv(0.9), 400, 6000, 0.38, entorno(100.0)), [])
        self.assertEqual(llm.vistos, [])

    def test_suelo_cuando_el_agente_no_cierra(self):
        s = servicio(Guionado(Respuesta("todo bien"), Respuesta("todo bien")))
        s.nuevo_encendido()
        peticiones = s.vigilar(100, tv(0.40), 400, 6000, 0.38, entorno(100.0))
        self.assertEqual([p.origen for p in peticiones], ["suelo"])
        self.assertEqual(s.intervenciones_suelo, 1)

    def test_llm_caido_usa_suelo(self):
        s = servicio(Caido())
        s.nuevo_encendido()
        peticiones = s.vigilar(100, tv(0.40), 400, 6000, 0.38, entorno(100.0))
        self.assertEqual([p.origen for p in peticiones], ["suelo"])
        self.assertEqual(s.fallos_decisor, 1)

    def test_latencia_y_carga_del_modelo(self):
        r = Respuesta("ok", tokens_prompt=1000, tokens_salida=50)
        s = servicio(Guionado(r, Respuesta("ok", tokens_prompt=1000, tokens_salida=50)))
        s.nuevo_encendido()
        a = s.agente
        ctx = s.contexto(0.0, "vigilancia", entorno())
        self.assertAlmostEqual(a.activar(ctx, {}).latencia_s, 8.0 + 0.3 + 1000 / 400 + 50 / 18, places=1)
        ctx = s.contexto(50.0, "vigilancia", entorno())
        self.assertAlmostEqual(a.activar(ctx, {}).latencia_s, 0.3 + 1000 / 400 + 50 / 18, places=1)

    def test_informe_enriquecido_a_tiempo(self):
        llm = Guionado(Respuesta("", [llamar("escribir_resumen", texto="LCL del iMTQ a t=50"),
                                      llamar("recomendar_tierra", codigo="REVISAR_ADCS", motivo="lcl")]))
        s = servicio(llm)
        inf, dur = s.preparar_informe(0, volcado(), 100, entorno(aos=100.0))
        self.assertEqual(inf.texto, "LCL del iMTQ a t=50")
        self.assertEqual(inf.recomendaciones, ["REVISAR_ADCS"])
        self.assertGreater(dur, 8)
        self.assertLessEqual(dur, 100)
        sit = json.loads(llm.vistos[0][0][1]["content"])
        self.assertEqual({a["tipo"] for a in sit["anomalias"]}, {"lcl_disparo", "reinicio_obc"})

    def test_informe_sin_tiempo_sale_determinista(self):
        llm = Guionado(Respuesta("", [llamar("escribir_resumen", texto="tarde")]))
        s = servicio(llm, hardware="cm5")
        inf, dur = s.preparar_informe(0, volcado(), 15, entorno(aos=15.0))
        self.assertIsNone(inf.texto)
        self.assertEqual(len(inf.anomalias), 2)            # lo determinista no se pierde
        self.assertEqual(llm.vistos, [])                    # la carga del modelo ya agota el plazo
        self.assertEqual(s.agente.activaciones[-1].fuera_plazo, True)
        self.assertEqual([p.tipo for p in s.avisos(inf)], ["AVISO_ANOMALIA"])   # suelo de avisos

    def test_max_pasos(self):
        bucle = [Respuesta("", [llamar("estado_satelite")]) for _ in range(10)]
        s = servicio(Guionado(*bucle))
        act = s.agente.activar(s.contexto(0.0, "vigilancia", entorno()), {})
        self.assertTrue(act.agotado)
        self.assertEqual(act.llamadas_llm, cfg()["agente"]["max_pasos"])


class TestRespuestasOBC(unittest.TestCase):
    def test_historial_y_herramienta(self):
        s = ServicioAutonomia(p_autonomia(modo_inicial="ACTIVA"))
        s._volcado = volcado()
        srv = crear_servidor(cfg()["agente"])
        srv.ctx = s.contexto(100.0, "manual", entorno(100.0))
        srv.llamar("pedir_cierre_pase", {"motivo": "SoC"})
        srv.llamar("enviar_aviso", {"tipo": "soc_bajo", "severidad": 2, "motivo": "m"})
        cierre, aviso = s.sacar_salida()
        r = srv.llamar("consultar_peticiones", {})["structuredContent"]["peticiones"]
        self.assertEqual([p["resultado"] for p in r], ["pendiente", "pendiente"])
        s.resolver(cierre, "aceptada", 130.0)
        s.resolver(aviso, "no_entregada", 140.0)
        r = srv.llamar("consultar_peticiones", {"solo_mias": True})["structuredContent"]["peticiones"]
        self.assertEqual([(p["tipo"], p["resultado"]) for p in r],
                         [("CERRAR_PASE", "aceptada"), ("AVISO_ANOMALIA", "no_entregada")])
        self.assertTrue(srv.describir(srv.herramientas["consultar_peticiones"])["annotations"]["readOnlyHint"])

    def test_mision_resuelve_todas(self):
        from autonomia.mision import Mision
        from autonomia.evaluar import cargar_escenario
        for nombre, esperado in (("agente_activo", "aceptada"), ("sombra", "ignorada_sombra")):
            m = Mision(cfg(), cargar_escenario(RAIZ / "escenarios" / f"{nombre}.toml"), agente=True)
            m.correr()
            res = {p["resultado"] for p in m.servicio.peticiones}
            self.assertNotIn("pendiente", res, nombre)
            self.assertIn(esperado, res, nombre)
            obc = [p["resultado"] for p in m.obc.peticiones][-len(m.servicio.peticiones):]
            mias = [p["resultado"] for p in m.servicio.peticiones if p["resultado"] != "no_entregada"]
            self.assertEqual(obc[-len(mias):], mias, nombre)      # lo que ve el agente es lo que dijo el OBC


class TestClientesLLM(unittest.TestCase):
    MENSAJES = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
                {"role": "assistant", "content": "", "llamadas": [{"id": "k1", "nombre": "prever_energia", "args": {}}]},
                {"role": "tool", "id": "k1", "nombre": "prever_energia", "content": "{}"}]
    TOOLS = [{"name": "prever_energia", "description": "d", "inputSchema": {"type": "object"}}]

    def test_ollama(self):
        visto = {}

        def enviar(url, cuerpo):
            visto.update(url=url, cuerpo=cuerpo)
            return {"message": {"content": "", "tool_calls": [{"function": {"name": "leer_telemetria",
                                                                            "arguments": {"canal": "soc"}}}]},
                    "prompt_eval_count": 120, "eval_count": 9, "total_duration": 2e9}

        r = ClienteOllama("qwen3:4b", enviar=enviar).responder(self.MENSAJES, self.TOOLS)
        self.assertTrue(visto["url"].endswith("/api/chat"))
        self.assertEqual(visto["cuerpo"]["tools"][0]["function"]["name"], "prever_energia")
        self.assertIs(visto["cuerpo"]["think"], False)
        self.assertEqual(visto["cuerpo"]["messages"][2]["tool_calls"][0]["function"]["name"], "prever_energia")
        self.assertEqual(visto["cuerpo"]["messages"][3]["tool_name"], "prever_energia")
        self.assertEqual((r.llamadas[0].nombre, r.llamadas[0].args), ("leer_telemetria", {"canal": "soc"}))
        self.assertEqual((r.tokens_prompt, r.tokens_salida, r.segundos), (120, 9, 2.0))

    def test_openai(self):
        visto = {}

        def enviar(url, cuerpo):
            visto.update(url=url, cuerpo=cuerpo)
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "leer_telemetria", "arguments": '{"canal": "p_gen"}'}},
                {"id": "b", "type": "function", "function": {"name": "estado_satelite", "arguments": "no es json"}}]}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 5}}

        r = ClienteOpenAI("modelo", enviar=enviar).responder(self.MENSAJES, self.TOOLS)
        self.assertTrue(visto["url"].endswith("/v1/chat/completions"))
        self.assertEqual(visto["cuerpo"]["messages"][3]["tool_call_id"], "k1")
        self.assertEqual(json.loads(visto["cuerpo"]["messages"][2]["tool_calls"][0]["function"]["arguments"]), {})
        self.assertEqual(r.llamadas[0].args, {"canal": "p_gen"})
        self.assertEqual(r.llamadas[1].args, {"_argumentos": "no es json"})   # la guardia lo rechazará


class TestServidorStdio(unittest.TestCase):
    def test_gemelo_por_stdio(self):
        cmd = [sys.executable, "-m", "autonomia", "mcp", "--escenario", "escenarios/lcl_entre_pases.toml",
               "--pase", "1", "--momento", "informe", "--modo", "ACTIVA"]
        c = ClienteMCP(Stdio(cmd, cwd=RAIZ, stderr=subprocess.DEVNULL))
        try:
            self.assertEqual(c.inicializar()["serverInfo"]["name"], "estigia-autonomia")
            self.assertEqual(len(c.listar_herramientas()), 16)
            an = c.llamar("listar_anomalias", {})["structuredContent"]["anomalias"]
            lcl = [a for a in an if a["tipo"] == "lcl_disparo"]
            self.assertEqual(len(lcl), 1)
            r = c.llamar("priorizar_bajada", {"t_ini": lcl[0]["t_ini"] - 60, "t_fin": lcl[0]["t_ini"] + 60,
                                              "motivo": "lcl"})
            self.assertEqual(r["structuredContent"]["estado"], "aceptada")
        finally:
            c.cerrar()


if __name__ == "__main__":
    unittest.main()
