import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from envioftp.configuracion import Configuracion, configuracion_vacia


class CredencialesDePrueba:
    def __init__(self):
        self.claves = {}

    def set_password(self, servicio, clave, valor):
        self.claves[servicio, clave] = valor

    def get_password(self, servicio, clave):
        return self.claves.get((servicio, clave))

    def delete_password(self, servicio, clave):
        self.claves.pop((servicio, clave), None)


class ConfiguracionPortatilTests(unittest.TestCase):
    def setUp(self):
        raiz = Path(self.enterContext(TemporaryDirectory()))
        self.origen = Configuracion(raiz / "origen", raiz / "legado", CredencialesDePrueba())
        self.destino = Configuracion(raiz / "destino", raiz / "legado", CredencialesDePrueba())
        self.archivo = raiz / "exportacion.json"
        self.datos = configuracion_vacia()
        self.datos.update(extension="", reintentos=3)
        self.datos["conexiones"]["perfil"] = dict(
            nombre="Cola", host="ftp.test", port=21, user="usuario", ruta="/cola", tls=True, password="ftp-prueba",
        )
        self.datos["seleccion"]["origen"] = "perfil"
        self.datos["relevo"].update(activo=True, perfil="perfil", destino="Privado", ruta="entregas", espera=7)
        self.datos["smtp"].update(
            activo=True, host="smtp.test", user="cuenta@test", password="smtp-prueba",
            to=["receptor@test"], **{"from": "buzon@test"},
        )
        self.origen.guardar(self.datos)

    def test_exportar_e_importar_todos_los_ajustes_sin_passwords(self):
        self.origen.exportar(self.archivo, self.datos)
        texto = self.archivo.read_text(encoding="utf-8")
        for campo in ("password", "credencial", "ftp-prueba", "smtp-prueba"):
            self.assertNotIn(campo, texto)
        recibido = self.destino.importar(self.archivo, configuracion_vacia())
        self.assertEqual(recibido["seleccion"], self.datos["seleccion"])
        self.assertEqual(recibido["relevo"], self.datos["relevo"])
        self.assertEqual(recibido["reintentos"], 3)
        self.assertEqual(recibido["extension"], "")
        self.assertEqual(recibido["smtp"]["from"], "buzon@test")
        self.assertEqual(recibido["smtp"]["to"], ["receptor@test"])
        self.assertFalse(self.destino.ruta.exists())

    def test_importar_passwords_de_una_exportacion_anterior_y_guardarlos_en_el_almacen(self):
        self.origen.exportar(self.archivo, self.datos)
        anterior = json.loads(self.archivo.read_text(encoding="utf-8"))
        anterior["configuracion"]["conexiones"]["perfil"]["password"] = "ftp-prueba"
        anterior["configuracion"]["smtp"]["password"] = "smtp-prueba"
        self.archivo.write_text(json.dumps(anterior), encoding="utf-8")
        recibido = self.destino.importar(self.archivo, configuracion_vacia())
        self.destino.guardar(recibido)
        guardado = self.destino.cargar()
        self.assertEqual(guardado["conexiones"]["perfil"]["password"], "ftp-prueba")
        self.assertEqual(guardado["smtp"]["password"], "smtp-prueba")
        self.assertNotIn("password", self.destino.ruta.read_text(encoding="utf-8"))
        self.assertNotEqual(
            guardado["conexiones"]["perfil"]["credencial"], self.datos["conexiones"]["perfil"]["credencial"],
        )

    def test_importar_sin_password_conserva_el_local_solo_para_el_mismo_servidor(self):
        self.origen.exportar(self.archivo, self.datos)
        recibida = self.origen.importar(self.archivo, self.datos)
        self.assertEqual(recibida["conexiones"]["perfil"]["password"], "ftp-prueba")
        self.assertEqual(recibida["smtp"]["password"], "smtp-prueba")

        exportado = json.loads(self.archivo.read_text(encoding="utf-8"))
        perfil = exportado["configuracion"]["conexiones"]["perfil"]
        perfil.update(host="otro.test", credencial=self.datos["conexiones"]["perfil"]["credencial"])
        self.archivo.write_text(json.dumps(exportado), encoding="utf-8")
        recibida = self.origen.importar(self.archivo, self.datos)
        self.assertNotIn("password", recibida["conexiones"]["perfil"])
        self.assertNotIn("credencial", recibida["conexiones"]["perfil"])

    def test_importar_archivo_antiguo_de_un_origen_y_un_destino(self):
        perfil = dict(host="ftp.test", user="usuario")
        self.archivo.write_text(json.dumps({"origen": perfil, "destino": perfil}), encoding="utf-8")
        recibida = self.destino.importar(self.archivo, configuracion_vacia())
        self.assertEqual(recibida["seleccion"], {"origen": "origen", "destino": "destino"})
        self.assertEqual(recibida["conexiones"]["destino"]["port"], 21)

    def test_importacion_invalida_y_exportacion_sobre_config_local_no_escriben(self):
        antes = self.origen.ruta.read_bytes()
        self.archivo.write_text('{"formato":"envio-ftp","version":2}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.origen.importar(self.archivo, self.datos)
        with self.assertRaises(ValueError):
            self.origen.exportar(self.origen.ruta, self.datos)
        self.assertEqual(self.origen.ruta.read_bytes(), antes)
