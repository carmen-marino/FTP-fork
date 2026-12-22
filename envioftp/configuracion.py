"""Carga, migra y guarda los perfiles y las preferencias de la aplicación."""

import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from envioftp.constantes import EXTENSION_PREDETERMINADA, INTENTOS_TRANSFERENCIA, PUERTO_FTP, PUERTO_SMTP
from envioftp.validacion import ruta_relativa

LADOS = ("origen", "destino")
# El JSON antiguo se busca junto al programa. Los ajustes actuales son por usuario.
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config") / "EnvioFTP"
LOG_PATH = DATA_DIR / "envio_ftp.log"
RUTAS_PATH = DATA_DIR / "ultimas_rutas.json"
SERVICIO = "EnvioFTP"
FORMATO_EXPORTACION = "envio-ftp"


def configuracion_vacia():
    return {
        "conexiones": {},
        "seleccion": {},
        "extension": EXTENSION_PREDETERMINADA,
        "reintentos": INTENTOS_TRANSFERENCIA,
        "relevo": {"activo": False, "perfil": "", "destino": "", "ruta": "", "espera": 120},
        "smtp": {"activo": False, "port": PUERTO_SMTP, "modo": "starttls", "to": []},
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


def validar_transferencias(datos):
    intentos = int(datos["reintentos"])
    if intentos < 1:
        raise ValueError("Indica al menos un intento por archivo.")
    if any(caracter in datos["extension"] for caracter in "/\\\r\n"):
        raise ValueError("La extensión contiene caracteres de ruta.")
    return {"extension": datos["extension"], "reintentos": intentos}


def validar_relevo(datos, perfiles):
    if not datos["activo"]:
        return datos
    if datos["perfil"] not in perfiles or not datos["destino"].strip():
        raise ValueError("Selecciona el perfil FTP de la cola e indica el nombre del destino.")
    try:
        espera = int(datos["espera"])
        if espera < 1:
            raise ValueError()
    except ValueError:
        raise ValueError("Indica una espera de al menos un minuto para el intermediario.") from None
    return {**datos, "ruta": ruta_relativa(datos["ruta"]), "espera": espera}


def _campos_portatiles(datos, valores, seccion):
    """Copia solo los campos conocidos y comprueba su tipo antes de usarlos."""
    if not isinstance(datos, dict):
        raise ValueError(f"Sección de configuración inválida: {seccion}.")
    campos = {}
    for campo, defecto in valores.items():
        valor = datos.get(campo, defecto)
        tipos = (int, str) if type(defecto) is int else (type(defecto),)
        if type(valor) not in tipos:
            raise ValueError(f"Revisa el campo «{campo}» de {seccion}.")
        campos[campo] = valor
    return campos


def _incorporar_password(perfil, datos):
    if "password" in datos:
        if not isinstance(datos["password"], str):
            raise ValueError("La contraseña del archivo debe ser un texto.")
        perfil["password"] = datos["password"]
    return perfil


def _desde_legado(anterior):
    datos = configuracion_vacia()
    for lado in LADOS:
        if lado in anterior:
            if not isinstance(anterior[lado], dict):
                raise ValueError(f"Perfil de {lado} inválido.")
            datos["conexiones"][lado] = {**anterior[lado], "nombre": lado.capitalize()}
            datos["seleccion"][lado] = lado
    for campo in ("extension", "reintentos"):
        datos[campo] = anterior.get(campo, datos[campo])
    if anterior.get("smtp"):
        if not isinstance(anterior["smtp"], dict):
            raise ValueError("Sección de correo inválida.")
        datos["smtp"] = {**anterior["smtp"], "activo": True}
    return datos


def _configuracion_portatil(datos):
    if not isinstance(datos, dict):
        raise ValueError("El archivo debe contener una configuración de Envío FTP.")
    if "formato" in datos:
        if datos["formato"] != FORMATO_EXPORTACION or type(datos.get("version")) is not int or datos["version"] != 1:
            raise ValueError("Formato o versión de exportación desconocidos.")
        datos = datos.get("configuracion")
    if not isinstance(datos, dict):
        raise ValueError("El archivo no contiene los ajustes exportados.")
    if "conexiones" not in datos and any(lado in datos for lado in LADOS):
        datos = _desde_legado(datos)
    if not isinstance(datos.get("conexiones"), dict) or not isinstance(datos.get("seleccion", {}), dict):
        raise ValueError("El archivo debe contener los perfiles y la selección de Envío FTP.")

    resultado = configuracion_vacia()
    perfiles = resultado["conexiones"]
    nombres = set()
    campos_ftp = {"nombre": "", "host": "", "port": PUERTO_FTP, "user": "", "ruta": "/", "tls": False}
    for clave, origen in datos["conexiones"].items():
        if not clave.strip() or any(ord(caracter) < 32 for caracter in clave):
            raise ValueError("El identificador de un perfil FTP no es válido.")
        perfil = validar_conexion(_campos_portatiles(origen, campos_ftp, "una conexión FTP"))
        nombre = perfil["nombre"].strip().casefold()
        if nombre in nombres:
            raise ValueError("El archivo contiene nombres de perfiles FTP repetidos.")
        nombres.add(nombre)
        perfiles[clave] = _incorporar_password(perfil, origen)

    for lado in LADOS:
        clave = datos.get("seleccion", {}).get(lado)
        if isinstance(clave, str) and clave in perfiles:
            resultado["seleccion"][lado] = clave
    smtp = datos.get("smtp", {})
    campos_smtp = {**resultado["smtp"], "host": "", "user": "", "from": ""}
    correo = _campos_portatiles(smtp, campos_smtp, "Correo")
    if any(not isinstance(direccion, str) for direccion in correo["to"]):
        raise ValueError("Revisa los destinatarios de correo del archivo.")
    resultado["smtp"] = _incorporar_password(validar_smtp(correo), smtp)
    relevo = _campos_portatiles(datos.get("relevo", {}), resultado["relevo"], "Intermediario")
    resultado["relevo"] = validar_relevo(relevo, perfiles)
    transferencias = _campos_portatiles(datos, {"extension": EXTENSION_PREDETERMINADA, "reintentos": INTENTOS_TRANSFERENCIA}, "Transferencias")
    resultado.update(validar_transferencias(transferencias))
    return resultado


def _conservar_password(perfil, actual, campos):
    # Las referencias del archivo importado no se usan para leer credenciales locales.
    if "password" in perfil or not actual.get("password"):
        return
    if all(str(perfil.get(campo, "")) == str(actual.get(campo, "")) for campo in campos):
        perfil["password"] = actual["password"]
        if actual.get("credencial"):
            perfil["credencial"] = actual["credencial"]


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
        # El formato anterior tenía un único origen y un único destino.
        datos = _desde_legado(_leer(self.ruta_anterior))
        self.guardar(datos)
        try:
            rutas = _leer(self.ruta_anterior.with_name("ultimas_rutas.json"))
            _guardar(self.ruta.with_name("ultimas_rutas.json"), {
                lado: {lado: rutas[lado]} for lado in LADOS if rutas.get(lado)
            })
        except (OSError, ValueError):
            pass
        return datos

    def exportar(self, ruta, datos):
        reservadas = (self.ruta, self.ruta_anterior, self.ruta.with_name(RUTAS_PATH.name))
        if ruta.resolve() in {archivo.resolve() for archivo in reservadas}:
            raise ValueError("Elige otro archivo para la exportación. Esa ruta está reservada por Envío FTP.")
        copia = _configuracion_portatil(datos)
        for perfil in self._perfiles(copia):
            perfil.pop("password", None)
        _guardar(ruta, {"formato": FORMATO_EXPORTACION, "version": 1, "configuracion": copia})

    def importar(self, ruta, actuales):
        datos = _configuracion_portatil(_leer(ruta))
        for clave, perfil in datos["conexiones"].items():
            anterior = actuales["conexiones"].get(clave, {})
            _conservar_password(perfil, anterior, ("host", "port", "user", "tls"))
        _conservar_password(datos["smtp"], actuales["smtp"], ("host", "port", "user", "modo"))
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
