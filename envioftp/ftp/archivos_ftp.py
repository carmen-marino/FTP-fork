"""Operaciones de navegación y gestión de archivos remotos."""

import ftplib
import posixpath
from dataclasses import dataclass

from envioftp.ftp.cliente_ftp import cerrar, conectar, listar_dir
from envioftp.modelos import PerfilFTP

TIMEOUT_NAVEGACION_S = 12
TIMEOUT_GESTION_S = 30


@dataclass(frozen=True)
class Entrada:
    nombre: str
    carpeta: bool


def abrir_directorio(perfil: PerfilFTP, ruta: str, alternativa: str | None = None):
    try:
        ftp = conectar(perfil, ruta, timeout=TIMEOUT_NAVEGACION_S)
    except ftplib.error_perm:
        if not alternativa or alternativa == ruta:
            raise
        ftp = conectar(perfil, alternativa, timeout=TIMEOUT_NAVEGACION_S)
    try:
        return ftp.pwd(), *listar_dir(ftp)
    finally:
        cerrar(ftp)


def gestionar(perfil: PerfilFTP, ruta: str, accion: str, entradas: list[Entrada], nombre, log):
    """Devuelve la ruta que se debe abrir y los errores de cada operación."""
    ftp = None
    errores = []
    abrir = ruta
    try:
        ftp = conectar(perfil, ruta, timeout=TIMEOUT_GESTION_S)
        # Comprueba la carpeta actual antes de modificar entradas remotas.
        if ftp.pwd() != ruta:
            raise ValueError("El servidor abrió una carpeta distinta de la seleccionada.")
        if accion == "crear":
            ftp.mkd(nombre)
            abrir = posixpath.join(ruta, nombre)
            log(f"carpeta creada en {abrir}")
        elif accion == "renombrar":
            anterior = entradas[0].nombre
            carpetas, archivos = listar_dir(ftp)
            if anterior not in carpetas:
                raise ValueError(f"La carpeta «{anterior}» ya no aparece en el listado.")
            if nombre in carpetas or any(n == nombre for n, _ in archivos):
                raise ValueError(f"Ya existe «{nombre}» en {ruta}.")
            ftp.rename(anterior, nombre)
            log(f"{ruta} · {anterior} → {nombre}")
        elif accion == "eliminar":
            for elemento in entradas:
                entrada = elemento.nombre
                borrar = ftp.rmd if elemento.carpeta else ftp.delete
                try:
                    borrar(entrada)
                except ftplib.all_errors as error:
                    errores.append(f"{entrada}: {error}")
                else:
                    log(f"eliminado de {ruta}: {entrada}")
    except (ftplib.Error, OSError, EOFError, ValueError) as error:
        errores.append(str(error))
    finally:
        cerrar(ftp)
    return abrir, errores
