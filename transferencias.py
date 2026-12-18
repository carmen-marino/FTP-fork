import ftplib
import getpass
import queue
import socket
import threading
import time
from datetime import datetime
from hashlib import sha256

from cliente_ftp import cerrar, conectar, existe
from notificaciones import enviar_correo

BLOCK = 1024 * 1024


def fmt_size(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.2f} TB"


def fmt_dur(s):
    s = int(s)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


class YaExiste(Exception):
    pass


class Pipe:
    """Tubería: el hilo de descarga escribe, la subida lee. Sin pasar por disco."""

    def __init__(self, cancel, maxchunks=16):
        self.q = queue.Queue(maxchunks)
        self.cancel = cancel
        self.abort = threading.Event()
        self.buf = b""

    def _put(self, item):
        while True:
            if self.cancel.is_set() or self.abort.is_set():
                raise InterruptedError("Transferencia interrumpida")
            try:
                self.q.put(item, timeout=1)
                return
            except queue.Full:
                pass

    def write(self, data):  # lo llama retrbinary
        self._put(data)

    def finish(self, error=None):
        try:
            self._put(error)  # None = fin correcto
        except InterruptedError:
            pass

    def read(self, n):  # lo llama storbinary
        if not self.buf:
            while True:
                if self.cancel.is_set():
                    raise InterruptedError("Transferencia cancelada")
                try:
                    item = self.q.get(timeout=1)
                    break
                except queue.Empty:
                    pass
            if item is None:
                return b""
            if isinstance(item, BaseException):
                raise item
            self.buf = item
        data, self.buf = self.buf[:n], self.buf[n:]
        return data


class Transferencia:
    def __init__(self, cfg, src_dir, dst_dir, cancel, publicar, log):
        self.cfg = cfg
        self.src_dir = src_dir
        self.dst_dir = dst_dir
        self.cancel = cancel
        self.publicar = publicar
        self.log = log
        self.prog = {"name": "", "size": 0, "done": 0}
        self.hecho_previo = 0
        self.idx = (0, 0)

    def avance(self, bloque):
        self.prog["done"] += len(bloque)

    def ejecutar(self, items):
        src_dir, dst_dir = self.src_dir, self.dst_dir
        inicio = datetime.now()
        resultados = []
        n = len(items)
        for k, (nombre, tam) in enumerate(items, 1):
            self.idx = (k, n)
            if self.cancel.is_set():
                resultados.append((nombre, tam, "CANCELADO", ""))
                self.publicar(("estado", nombre, "Cancelado"))
                continue
            self.publicar(("estado", nombre, "Enviando…"))
            self.log(f"Enviando {nombre} ({fmt_size(tam)})")
            t0 = time.time()
            try:
                self.transferir(nombre, tam)
                dur = fmt_dur(time.time() - t0)
                resultados.append((nombre, tam, "OK", dur))
                self.publicar(("estado", nombre, "✔ Enviado"))
                self.log(f"OK {nombre} en {dur}")
            except InterruptedError:
                resultados.append((nombre, tam, "CANCELADO", ""))
                self.publicar(("estado", nombre, "Cancelado"))
                self.log(f"Cancelado {nombre}")
            except Exception as e:
                resultados.append((nombre, tam, "ERROR", str(e)))
                self.publicar(("estado", nombre, "✖ Error"))
                self.log(f"ERROR {nombre}: {e}")
            self.prog = {"name": "", "size": 0, "done": 0}
            self.hecho_previo += tam

        fin = datetime.now()
        ok = [r for r in resultados if r[2] == "OK"]
        err = [r for r in resultados if r[2] == "ERROR"]
        canc = [r for r in resultados if r[2] == "CANCELADO"]
        ext = self.cfg.get("extension", ".mxf")

        lineas = [f"Operador: {getpass.getuser()}  (equipo: {socket.gethostname()})",
                  f"Inicio: {inicio:%d/%m/%Y %H:%M:%S}",
                  f"Fin:    {fin:%d/%m/%Y %H:%M:%S}",
                  f"Origen:  {self.cfg['origen']['host']}  {src_dir}",
                  f"Destino: {self.cfg['destino']['host']}  {dst_dir}", ""]
        lineas.append(f"Enviados correctamente ({len(ok)}):")
        lineas += [f"  - {r[0]}{ext}  ({fmt_size(r[1])}, {r[3]})" for r in ok] or ["  (ninguno)"]
        if err:
            lineas += ["", f"Con error ({len(err)}):"] + [f"  - {r[0]}: {r[3]}" for r in err]
        if canc:
            lineas += ["", f"Cancelados ({len(canc)}):"] + [f"  - {r[0]}" for r in canc]
        cuerpo = "\n".join(lineas)

        asunto = f"[Envío FTP] {len(ok)} correctos, {len(err)} con error, {len(canc)} cancelados - {fin:%d/%m/%Y}"
        extra = ""
        if self.cfg["smtp"].get("activo"):
            try:
                enviar_correo(self.cfg["smtp"], asunto, cuerpo)
                self.log("El servidor SMTP ha aceptado el correo de confirmación.")
                extra = "\n\nCorreo de confirmación aceptado por el servidor SMTP."
            except Exception as e:
                self.log(f"ERROR al enviar el correo: {e}")
                extra = f"\n\n⚠ Error de correo: {e}"

        self.publicar(("fin", f"Correctos: {len(ok)}\nCon error: {len(err)}\nCancelados: {len(canc)}{extra}"))

    def transferir(self, nombre, size):
        cfg = self.cfg
        final = nombre + cfg.get("extension", ".mxf")
        origen = cfg["origen"]
        identidad = (
            origen["host"].lower(), int(origen["port"]), origen["user"], origen.get("tls", False),
            self.src_dir, nombre, size, final,
        )
        huella = sha256(repr(identidad).encode("utf-8")).hexdigest()[:24]
        tmp = f"envioftp-{huella}.part"
        intentos = int(cfg.get("reintentos", 5))
        ultimo = None

        for intento in range(1, intentos + 1):
            src = dst = None
            try:
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                src = conectar(origen, self.src_dir)
                dst = conectar(cfg["destino"], self.dst_dir)

                if existe(dst, final):
                    raise YaExiste(f"{final} ya existe en el destino (no se sobrescribe)")

                # ¿hay una parte ya subida? -> reanudar
                try:
                    offset = dst.size(tmp)
                except ftplib.error_perm:
                    offset = None
                if offset is not None and offset > size:
                    dst.delete(tmp)
                    offset = None
                self.prog = {"name": nombre, "size": size, "done": offset or 0}
                if offset:
                    self.log(f"  Reanudando desde {fmt_size(offset)}")

                if offset is None or offset < size:
                    pipe = Pipe(self.cancel)

                    def bajar(src=src, pipe=pipe, offset=offset):
                        try:
                            src.retrbinary("RETR " + nombre, pipe.write, blocksize=BLOCK,
                                           rest=offset or None)
                            pipe.finish()
                        except BaseException as e:
                            pipe.finish(e)

                    th = threading.Thread(target=bajar, daemon=True)
                    th.start()
                    try:
                        dst.storbinary("STOR " + tmp, pipe, blocksize=BLOCK,
                                       callback=self.avance, rest=offset or None)
                    finally:
                        pipe.abort.set()
                        th.join(timeout=30)

                # verificar y renombrar
                n = dst.size(tmp)
                if n != size:
                    raise RuntimeError(f"Tamaño en destino ({n}) distinto del origen ({size})")
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                if existe(dst, final):
                    raise YaExiste(f"{final} ya existe en el destino (no se sobrescribe)")
                dst.rename(tmp, final)
                return
            except YaExiste:
                raise
            except Exception as e:
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                ultimo = e
                self.log(f"  Intento {intento}/{intentos} fallido: {e}")
            finally:
                cerrar(src)
                cerrar(dst)
            if intento < intentos and self.cancel.wait(10):
                raise InterruptedError("Cancelado")
        raise RuntimeError(f"Falló tras {intentos} intentos: {ultimo}")
