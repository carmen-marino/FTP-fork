"""Comprueba la validación de rutas y el estado de una entrega pendiente."""

import threading
import unittest
from unittest.mock import patch

from envioftp.intermediario.relevo import PendienteEntrega
from envioftp.modelos import ArchivoEnvio
from envioftp.validacion import ruta_relativa
from envioftp.servicios.transferencias import Transferencia


class RelevoTests(unittest.TestCase):
    def test_entrega_no_dada_por_buena_sin_respuesta_del_intermediario(self):
        origen = {"host": "origen"}
        cola = {"host": "intermediario", "ruta": "/cola"}
        relevo = dict(activo=True, conexion=cola, destino="Privado", espera=5)
        cfg = {"origen": origen, "relevo": relevo, "smtp": {"activo": False}}
        mensajes = []
        trabajo = Transferencia(cfg, "carpeta", threading.Event(), mensajes.append, lambda _: None)
        with patch.object(trabajo.motor, "copiar") as copiar, patch("envioftp.servicios.transferencias.solicitar") as solicitar, patch(
            "envioftp.servicios.transferencias.esperar_resultado", side_effect=PendienteEntrega("todavía pendiente"),
        ):
            trabajo.ejecutar([ArchivoEnvio("video", 20, origen, "/origen")])

        args = copiar.call_args.args
        self.assertEqual(args[:5], (origen, "/origen", "video", cola, "/cola"))
        self.assertTrue(args[5].endswith(".datos"))
        self.assertEqual(solicitar.call_args.args[2:], ("Privado", "carpeta", "video.mxf", 20))
        self.assertIn("Correctos: 0", mensajes[-1].resumen)
        self.assertIn("Pendientes en el intermediario: 1", mensajes[-1].resumen)

    def test_ruta_final_dentro_de_la_raiz_configurada(self):
        self.assertEqual(ruta_relativa("."), "")
        self.assertEqual(ruta_relativa("un nivel/dos"), "un nivel/dos")
        for ruta in (None, 42, "/privada", "../privada", "a/../b", "C:\\privada", "a//b"):
            with self.subTest(ruta=ruta), self.assertRaises(ValueError):
                ruta_relativa(ruta)
