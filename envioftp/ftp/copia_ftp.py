"""Copia un tramo FTP con reanudación, cancelación y reintentos."""

import ftplib
import queue
import threading
from hashlib import sha256

from envioftp.ftp.cliente_ftp import cerrar, conectar, existe
from envioftp.formatos import fmt_size
from envioftp.modelos import PerfilFTP, ProgresoCopia

BLOCK = 1024 * 1024
ESPERA_REINTENTO_S = 10


class YaExiste(Exception):
    pass


class Pipe:
    """Pasa bloques entre la descarga y la subida con una cola de tamaño limitado."""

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
            # None marca el final de los datos. Una excepción se propaga a la subida.
            self._put(error)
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


class MotorCopiaFTP:
    def __init__(self, intentos, cancel, log):
        self.intentos = intentos
        self.cancel = cancel
        self.log = log
        self.progreso = ProgresoCopia()

    def _avance(self, bloque):
        self.progreso.enviados += len(bloque)

    def copiar(self, origen: PerfilFTP, ruta_origen: str, nombre: str, destino: PerfilFTP,
               ruta_destino: str, final: str, size: int, verificar_origen: bool = False) -> None:
        """Copia un tramo y publica el nombre final después de comprobar el tamaño."""
        # Asocia el parcial con los datos del origen y el nombre de destino.
        identidad = (
            origen["host"].lower(), int(origen["port"]), origen["user"], origen.get("tls", False),
            ruta_origen, nombre, size, final,
        )
        huella = sha256(repr(identidad).encode("utf-8")).hexdigest()[:24]
        tmp = f"envioftp-{huella}.part"
        intentos = self.intentos
        ultimo = None

        for intento in range(1, intentos + 1):
            src = dst = None
            try:
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                src = conectar(origen, ruta_origen)
                if verificar_origen and src.size(nombre) != size:
                    raise ValueError(f"Tamaño inesperado en el intermediario para «{nombre}».")
                dst = conectar(destino, ruta_destino)

                if existe(dst, final):
                    raise YaExiste(f"{final} ya existe en el destino (no se sobrescribe)")

                # El tamaño del parcial indica desde qué byte continuar.
                try:
                    offset = dst.size(tmp)
                except ftplib.error_perm:
                    offset = None
                if offset is not None and offset > size:
                    dst.delete(tmp)
                    offset = None
                self.progreso = ProgresoCopia(nombre, size, offset or 0)
                if offset:
                    self.log(f"  Reanudando desde {fmt_size(offset)}")

                if offset is None or offset < size:
                    pipe = Pipe(self.cancel)

                    # Descarga y subida avanzan a la vez con la cola como búfer.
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
                                       callback=self._avance, rest=offset or None)
                    finally:
                        # Desbloquea la escritura en la cola si se interrumpe la subida.
                        pipe.abort.set()
                        th.join(timeout=30)

                n = dst.size(tmp)
                if n != size:
                    raise RuntimeError(f"Tamaño en destino ({n}) distinto del origen ({size})")
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                if existe(dst, final):
                    raise YaExiste(f"{final} ya existe en el destino (no se sobrescribe)")
                dst.rename(tmp, final)
                return
            except (YaExiste, InterruptedError):
                raise
            except (ftplib.Error, OSError, EOFError, RuntimeError) as e:
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                ultimo = e
                self.log(f"  Intento {intento}/{intentos} fallido: {e}")
            finally:
                cerrar(src)
                cerrar(dst)
            if intento < intentos and self.cancel.wait(ESPERA_REINTENTO_S):
                raise InterruptedError("Cancelado")
        raise RuntimeError(f"Falló tras {intentos} intentos: {ultimo}")
