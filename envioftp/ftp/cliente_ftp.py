"""Abre sesiones FTP/FTPS y unifica los formatos de listado de carpetas."""

import ftplib
import posixpath
import re
import socket
from contextlib import suppress

from envioftp.constantes import PUERTO_FTP

TIMEOUT_TRANSFERENCIA_S = 120


def padre(ruta):
    return posixpath.dirname(ruta.rstrip("/")) or "/"


def conectar(cfg, ruta=None, timeout=TIMEOUT_TRANSFERENCIA_S):
    """Devuelve una sesión autenticada, en la carpeta solicitada y en modo binario."""
    ftp = ftplib.FTP_TLS() if cfg.get("tls") else ftplib.FTP()
    ftp.encoding = "utf-8"
    try:
        ftp.connect(cfg["host"], int(cfg.get("port", PUERTO_FTP)), timeout=timeout)
        ftp.login(cfg["user"], cfg.get("password", ""))
        if cfg.get("tls"):
            ftp.prot_p()
        # Configura el mantenimiento de la conexión cuando el sistema lo permite.
        try:
            ftp.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(ftp.sock, "ioctl"):
                ftp.sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 30000, 10000))
        except OSError:
            pass
        ftp.cwd(ruta or cfg.get("ruta") or "/")
        ftp.voidcmd("TYPE I")
    except Exception:
        ftp.close()
        raise
    return ftp


def cerrar(ftp):
    """Intenta cerrar la sesión aunque el servidor haya dejado de responder."""
    if ftp is None:
        return
    try:
        ftp.quit()
    except ftplib.all_errors:
        with suppress(OSError):
            ftp.close()


def listar_dir(ftp):
    """Devuelve (carpetas, archivos) de la carpeta actual. archivos = [(nombre, tamaño)]."""
    try:
        entradas = list(ftp.mlsd(facts=["type", "size"]))
    except ftplib.error_perm:
        # Algunos servidores aceptan MLSD pero rechazan la selección de campos.
        try:
            entradas = list(ftp.mlsd())
        except ftplib.error_perm:
            entradas = _listar_clasico(ftp)

    dirs, files = set(), {}
    for nombre, hechos in entradas:
        tipo = hechos.get("type", "").lower()
        if nombre in ("", ".", "..") or tipo in ("cdir", "pdir"):
            continue
        if tipo != "file" and (tipo == "dir" or _es_carpeta(ftp, nombre)):
            dirs.add(nombre)
            files.pop(nombre, None)
            continue
        if nombre not in dirs:
            tam = hechos.get("size")
            if tam is None:
                # LIST y NLST usan ASCII en la conexión de control.
                ftp.voidcmd("TYPE I")
                try:
                    tam = ftp.size(nombre)
                except ftplib.error_perm:
                    continue
            if tam is not None:
                files[nombre] = int(tam)
    return sorted(dirs, key=str.lower), sorted(files.items(), key=lambda x: x[0].lower())


_LIST_WINDOWS = re.compile(r"^\d{2}-\d{2}-\d{2,4}\s+\d{1,2}:\d{2}(?:AM|PM)?\s+(<DIR>|\d+)\s+(.+)$", re.I)


def _listar_clasico(ftp):
    """Lee listados LIST de estilo Windows y Unix, con NLST como respaldo."""
    lineas = []
    try:
        ftp.retrlines("LIST", lineas.append)
    except ftplib.error_perm:
        return _listar_nombres(ftp)
    entradas = []
    formato_desconocido = False
    for linea in lineas:
        if not linea.strip() or linea.startswith("total "):
            continue
        windows = _LIST_WINDOWS.match(linea)
        unix = linea.split(maxsplit=8)
        if windows:
            tam, nombre = windows.groups()
            hechos = {"type": "dir"} if tam.upper() == "<DIR>" else {"type": "file", "size": tam}
        elif len(unix) == 9 and unix[0][0] in "dl-" and unix[4].isdigit():
            nombre = unix[8]
            hechos = {"type": "file", "size": unix[4]}
            if unix[0].startswith("d"):
                hechos = {"type": "dir"}
            elif unix[0].startswith("l"):
                nombre = nombre.split(" -> ", 1)[0]
                hechos = {}
        else:
            formato_desconocido = True
            continue
        entradas.append((nombre, hechos))
    if formato_desconocido:
        # Recupera los nombres de las líneas cuyo formato no se pudo interpretar.
        conocidos = {nombre for nombre, _ in entradas}
        try:
            entradas.extend((nombre, hechos) for nombre, hechos in _listar_nombres(ftp) if nombre not in conocidos)
        except ftplib.error_perm:
            if not entradas:
                raise
    return entradas


def _listar_nombres(ftp):
    return [(posixpath.basename(nombre.rstrip("/")), {}) for nombre in ftp.nlst()]


def _es_carpeta(ftp, nombre):
    # Prueba a entrar en una entrada sin tipo y restaura la ruta de partida.
    base = ftp.pwd()
    try:
        ftp.cwd(nombre)
    except ftplib.error_perm:
        return False
    ftp.cwd(base)
    return True


def existe(ftp, nombre):
    """Comprueba si SIZE acepta el archivo. Un rechazo FTP se interpreta como ausencia."""
    try:
        ftp.size(nombre)
        return True
    except ftplib.error_perm:
        return False
