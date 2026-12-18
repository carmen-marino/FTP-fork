"""Carga, migra y guarda los perfiles y las preferencias de la aplicación."""

import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

LADOS = ("origen", "destino")
# El JSON antiguo se busca junto al programa. Los ajustes actuales son por usuario.
APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config") / "EnvioFTP"
LOG_PATH = DATA_DIR / "envio_ftp.log"
RUTAS_PATH = DATA_DIR / "ultimas_rutas.json"
SERVICIO = "EnvioFTP"


def configuracion_vacia():
    return {
        "conexiones": {},
        "seleccion": {},
        "extension": ".mxf",
        "reintentos": 5,
        "relevo": {"activo": False, "perfil": "", "destino": "", "ruta": "", "espera": 120},
        "smtp": {"activo": False, "port": 587, "modo": "starttls", "to": []},
    }


def _leer(ruta):
    with ruta.open(encoding="utf-8-sig") as archivo:
        return json.load(archivo)


def _guardar(ruta, datos):
    # Sustituye el JSON al terminar de escribirlo para evitar lecturas parciales.
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f"{ruta.name}.{uuid4().hex}.tmp")
    try:
        with temporal.open("w", encoding="utf-8") as archivo:
            json.dump(datos, archivo, indent=2, ensure_ascii=False)
        temporal.replace(ruta)
    finally:
        temporal.unlink(missing_ok=True)


def _port(valor):
    puerto = int(valor)
    if not 1 <= puerto <= 65535:
        raise ValueError("El puerto debe estar entre 1 y 65535.")
    return puerto


def validar_conexion(datos):
    for campo, mensaje in (
        ("nombre", "Indica el nombre de la conexión."),
        ("host", "Indica la dirección IP o el nombre del servidor."),
        ("user", "Indica el usuario de la conexión."),
    ):
        if not datos.get(campo, "").strip():
            raise ValueError(mensaje)
    return {**datos, "port": _port(datos["port"])}


def validar_smtp(datos):
    if not datos["activo"]:
        return datos
    for campo, etiqueta in (("host", "servidor SMTP"), ("from", "remitente")):
        if not datos.get(campo, "").strip():
            raise ValueError(f"Indica el {etiqueta}.")
    if not datos["to"]:
        raise ValueError("Indica al menos un destinatario.")
    if datos["modo"] not in ("starttls", "ssl"):
        raise ValueError("Selecciona STARTTLS o SSL.")
    return {**datos, "port": _port(datos["port"])}


def leer_rutas():
    try:
        return _leer(RUTAS_PATH)
    except (OSError, ValueError):
        return {}


def guardar_rutas(rutas):
    _guardar(RUTAS_PATH, rutas)


class Configuracion:
    """Guarda metadatos en JSON y contraseñas en el almacén de Windows."""

    def __init__(self, carpeta=DATA_DIR, carpeta_anterior=APP_DIR, credenciales=None):
        self.ruta = carpeta / "config.json"
        self.ruta_anterior = carpeta_anterior / "config.json"
        self.credenciales = credenciales

    def _almacen(self):
        if self.credenciales is None:
            from keyring.backends.Windows import WinVaultKeyring

            self.credenciales = WinVaultKeyring()
        return self.credenciales

    @staticmethod
    def _perfiles(datos):
        return [*datos["conexiones"].values(), datos["smtp"]]

    def cargar(self):
        """Lee la configuración actual o importa el formato antiguo en la primera apertura."""
        if self.ruta.exists():
            datos = _leer(self.ruta)
            datos.setdefault("relevo", configuracion_vacia()["relevo"])
            for perfil in self._perfiles(datos):
                referencia = perfil.get("credencial")
                if referencia:
                    clave = self._almacen().get_password(SERVICIO, referencia)
                    perfil["password"] = clave or ""
            return datos

        datos = configuracion_vacia()
        if not self.ruta_anterior.is_file():
            return datos
        anterior = _leer(self.ruta_anterior)
        # El formato anterior tenía un único origen y un único destino.
        for lado in LADOS:
            if lado in anterior:
                datos["conexiones"][lado] = {**anterior[lado], "nombre": lado.capitalize()}
                datos["seleccion"][lado] = lado
        for campo in ("extension", "reintentos"):
            datos[campo] = anterior.get(campo, datos[campo])
        if anterior.get("smtp"):
            datos["smtp"] = {**anterior["smtp"], "activo": True}
        self.guardar(datos)
        try:
            rutas = _leer(self.ruta_anterior.with_name("ultimas_rutas.json"))
            _guardar(self.ruta.with_name("ultimas_rutas.json"), {
                lado: {lado: rutas[lado]} for lado in LADOS if rutas.get(lado)
            })
        except (OSError, ValueError):
            pass
        return datos

    def _borrar(self, referencias):
        for referencia in referencias:
            try:
                self._almacen().delete_password(SERVICIO, referencia)
            except Exception:
                pass

    def guardar(self, datos):
        anteriores = set()
        if self.ruta.exists():
            anteriores = {
                perfil["credencial"] for perfil in self._perfiles(_leer(self.ruta))
                if perfil.get("credencial")
            }
        copia = deepcopy(datos)
        nuevas, conservadas = set(), set()
        try:
            # El JSON solo recibe referencias a las contraseñas.
            for perfil in self._perfiles(copia):
                clave = perfil.pop("password", "")
                referencia = perfil.pop("credencial", None)
                if not clave:
                    continue
                almacen = self._almacen()
                if referencia not in anteriores or almacen.get_password(SERVICIO, referencia) != clave:
                    referencia = uuid4().hex
                    nuevas.add(referencia)
                    almacen.set_password(SERVICIO, referencia, clave)
                perfil["credencial"] = referencia
                conservadas.add(referencia)
            _guardar(self.ruta, copia)
        except Exception:
            # Si falla el guardado, conserva las credenciales de la versión anterior.
            self._borrar(nuevas)
            raise
        for original, guardado in zip(self._perfiles(datos), self._perfiles(copia)):
            original.pop("credencial", None)
            if "credencial" in guardado:
                original["credencial"] = guardado["credencial"]
        # Retira las referencias antiguas después de sustituir el JSON.
        self._borrar(anteriores - conservadas)
