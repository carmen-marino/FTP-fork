"""Pruebas de los servicios sin interfaz gráfica ni conexiones externas."""

import ftplib
import threading
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from envioftp.servicios.cola import Cola
from envioftp.ftp.copia_ftp import MotorCopiaFTP
from envioftp.servicios.informes import preparar_informe
from envioftp.modelos import ArchivoEnvio, ResultadoEnvio
from envioftp.intermediario.relevo_worker import _entregar


class ServiciosTests(unittest.TestCase):
    def setUp(self):
        self.perfil = {"host": "origen", "port": 21, "user": "usuario"}
        self.archivo = ArchivoEnvio("video", 6, self.perfil, "/", "id")
        self.cola = Cola()
        self.cola.agregar([self.archivo])

    def test_cola_actualiza_credenciales_pero_rechaza_otro_servidor(self):
        nuevo = {**self.perfil, "password": "prueba"}
        preparado, = self.cola.preparar({"id": nuevo})
        self.assertIs(preparado.origen, nuevo)
        with self.assertRaises(ValueError):
            self.cola.preparar({"id": {**nuevo, "host": "otro"}})
        self.assertEqual(list(self.cola), [self.archivo])

    def test_cola_conserva_errores_y_cancelados(self):
        for estado in ("ERROR", "CANCELADO", "OK", "PENDIENTE"):
            with self.subTest(estado=estado):
                self.cola.agregar([self.archivo])
                self.cola.aplicar_resultados([ResultadoEnvio(self.archivo, estado, "")])
                self.assertEqual(bool(self.cola), estado in ("ERROR", "CANCELADO"))

    def test_informe_separa_los_cuatro_estados(self):
        resultados = [ResultadoEnvio(self.archivo, estado, "detalle")
                      for estado in ("OK", "ERROR", "CANCELADO", "PENDIENTE")]
        fecha = datetime(2026, 1, 1)
        informe = preparar_informe(resultados, fecha, fecha, "destino", "/", ".mxf", "cola")
        self.assertIn("1 correctos, 1 con error, 1 cancelados, 1 pendientes", informe.asunto)
        self.assertIn("Intermediario: cola", informe.cuerpo)
        self.assertIn("video.mxf", informe.cuerpo)
        self.assertIn("Pendientes en el intermediario: 1", informe.resumen)

    def test_motor_reanuda_y_publica_el_archivo(self):
        origen, destino = Mock(), Mock()
        ausente = ftplib.error_perm("550 No existe")
        destino.size.side_effect = [ausente, 2, 6, ausente]
        recibido = bytearray(b"ab")

        def descargar(comando, escribir, blocksize, rest):
            escribir(b"abcdef"[rest:])

        def subir(comando, flujo, blocksize, callback, rest):
            while bloque := flujo.read(blocksize):
                recibido.extend(bloque)
                callback(bloque)

        origen.retrbinary.side_effect = descargar
        destino.storbinary.side_effect = subir
        motor = MotorCopiaFTP(1, threading.Event(), Mock())
        with patch("envioftp.ftp.copia_ftp.conectar", side_effect=[origen, destino]):
            motor.copiar(self.perfil, "/", "video", self.perfil, "/otra", "final", 6)
        self.assertEqual(recibido, b"abcdef")
        self.assertEqual(destino.storbinary.call_args.kwargs["rest"], 2)
        self.assertEqual(motor.progreso.enviados, 6)
        temporal = destino.storbinary.call_args.args[0].removeprefix("STOR ")
        destino.rename.assert_called_once_with(temporal, "final")
        origen.quit.assert_called_once()
        destino.quit.assert_called_once()

    def test_intermediario_usa_el_motor_y_verifica_el_origen(self):
        solicitud = {"destino": "fin", "ruta": "", "nombre": "video", "tam": 6}
        destino = {"host": "privado"}
        with patch("envioftp.intermediario.relevo_worker._solicitada_cancelacion", return_value=False), patch(
            "envioftp.intermediario.relevo_worker._ruta_real", return_value="/final"
        ), patch("envioftp.intermediario.relevo_worker.MotorCopiaFTP") as motor:
            _entregar(self.perfil, "abc", solicitud, {"fin": destino}, 3, Mock())
        motor.return_value.copiar.assert_called_once_with(
            self.perfil, "/", "envioftp-abc.datos", destino, "/final", "video", 6, verificar_origen=True,
        )
