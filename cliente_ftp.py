import ftplib
import posixpath
import re
import socket


def padre(ruta):
    return posixpath.dirname(ruta.rstrip("/")) or "/"


def conectar(cfg, ruta=None, timeout=120):
    ftp = ftplib.FTP_TLS() if cfg.get("tls") else ftplib.FTP()
    ftp.encoding = "utf-8"
    try:
        ftp.connect(cfg["host"], int(cfg.get("port", 21)), timeout=timeout)
        ftp.login(cfg["user"], cfg.get("password", ""))
        if cfg.get("tls"):
            ftp.prot_p()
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
    if ftp is None:
        return
    try:
        ftp.quit()
    except Exception:
        try:
            ftp.close()
        except Exception:
            pass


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
    base = ftp.pwd()
    try:
        ftp.cwd(nombre)
    except ftplib.error_perm:
        return False
    ftp.cwd(base)
    return True


def existe(ftp, nombre):
    try:
        ftp.size(nombre)
        return True
    except ftplib.error_perm:
        return False
