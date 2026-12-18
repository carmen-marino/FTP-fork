"""Copia archivos entre servidores FTP y reúne los resultados de cada lote."""

import ftplib
import getpass
import queue
import socket
import threading
import time
from datetime import datetime
from hashlib import sha256
from uuid import uuid4

from cliente_ftp import cerrar, conectar, existe
from notificaciones import enviar_correo
from relevo import PendienteEntrega, artefacto, esperar_resultado, nombre_final, retirar_datos, solicitar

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


class Transferencia:
    """Ejecuta un lote y publica el progreso y el resumen para la interfaz."""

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
        self.etapa = ""

    def avance(self, bloque):
        self.prog["done"] += len(bloque)

    def ejecutar(self, items):
        """Envía los archivos en orden y reúne un resultado por archivo."""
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
            except PendienteEntrega as e:
                resultados.append((nombre, tam, "PENDIENTE", str(e)))
                self.publicar(("estado", nombre, "Pendiente en el intermediario"))
                self.log(str(e))
            except Exception as e:
                resultados.append((nombre, tam, "ERROR", str(e)))
                self.publicar(("estado", nombre, "✖ Error"))
                self.log(f"ERROR {nombre}: {e}")
            self.prog = {"name": "", "size": 0, "done": 0}
            self.hecho_previo += tam

        fin = datetime.now()
        # El cuadro de diálogo y el correo se preparan a partir de estos resultados.
        ok = [r for r in resultados if r[2] == "OK"]
        err = [r for r in resultados if r[2] == "ERROR"]
        canc = [r for r in resultados if r[2] == "CANCELADO"]
        pendientes = [r for r in resultados if r[2] == "PENDIENTE"]
        ext = self.cfg.get("extension", ".mxf")
        relevo = self.cfg.get("relevo") or {}
        relevo = relevo if relevo.get("activo") else None
        destino = relevo["destino"] if relevo else self.cfg["destino"]["host"]

        lineas = [f"Operador: {getpass.getuser()}  (equipo: {socket.gethostname()})",
                  f"Inicio: {inicio:%d/%m/%Y %H:%M:%S}",
                  f"Fin:    {fin:%d/%m/%Y %H:%M:%S}",
                  f"Origen:  {self.cfg['origen']['host']}  {src_dir}",
                  f"Destino: {destino}  {dst_dir}"]
        if relevo:
            lineas.append(f"Intermediario: {relevo['conexion']['host']}")
        lineas.append("")
        lineas.append(f"Enviados correctamente ({len(ok)}):")
        lineas += [f"  - {r[0]}{ext}  ({fmt_size(r[1])}, {r[3]})" for r in ok] or ["  (ninguno)"]
        if err:
            lineas += ["", f"Con error ({len(err)}):"] + [f"  - {r[0]}: {r[3]}" for r in err]
        if canc:
            lineas += ["", f"Cancelados ({len(canc)}):"] + [f"  - {r[0]}" for r in canc]
        if pendientes:
            lineas += ["", f"Pendientes ({len(pendientes)}):"] + [f"  - {r[0]}: {r[3]}" for r in pendientes]
        cuerpo = "\n".join(lineas)

        asunto = f"[Envío FTP] {len(ok)} correctos, {len(err)} con error, {len(canc)} cancelados"
        if pendientes:
            asunto += f", {len(pendientes)} pendientes"
        asunto += f" - {fin:%d/%m/%Y}"
        extra = ""
        if self.cfg["smtp"].get("activo"):
            try:
                enviar_correo(self.cfg["smtp"], asunto, cuerpo)
                self.log("El servidor SMTP ha aceptado el correo de confirmación.")
                extra = "\n\nCorreo de confirmación aceptado por el servidor SMTP."
            except Exception as e:
                self.log(f"ERROR al enviar el correo: {e}")
                extra = f"\n\n⚠ Error de correo: {e}"

        resumen = f"Correctos: {len(ok)}\nCon error: {len(err)}\nCancelados: {len(canc)}"
        if pendientes:
            resumen += f"\nPendientes en el intermediario: {len(pendientes)}"
        self.publicar(("fin", resumen + extra))

    def transferir(self, nombre, size):
        """Elige la ruta directa o la ruta por intermediario para un archivo."""
        cfg = self.cfg
        final = nombre + cfg.get("extension", ".mxf")
        relevo = cfg.get("relevo") or {}
        if relevo.get("activo"):
            return self._por_intermediario(relevo, nombre, nombre_final(final), size)
        return self._copiar(cfg["origen"], self.src_dir, nombre, cfg["destino"], self.dst_dir, final, size)

    def _por_intermediario(self, relevo, nombre, final, size):
        # Copia primero los datos. La solicitud se publica cuando ya están en la cola.
        id_envio = uuid4().hex
        cola = relevo["conexion"]
        self.etapa = "Origen → intermediario"
        self._copiar(
            self.cfg["origen"], self.src_dir, nombre, cola, cola.get("ruta") or "/",
            artefacto(id_envio, "datos"), size,
        )
        if self.cancel.is_set():
            try:
                retirar_datos(cola, id_envio)
            except ftplib.all_errors as error:
                self.log(f"No se pudo retirar el archivo {id_envio} del intermediario: {error}")
            raise InterruptedError("Cancelado antes de publicar la entrega.")
        self.etapa = "Intermediario → destino · esperando confirmación"
        solicitar(cola, id_envio, relevo["destino"], self.dst_dir, final, size)
        self.log(f"Entrega {id_envio}: publicada para {relevo['destino']}")
        resultado = esperar_resultado(cola, id_envio, self.cancel, 60 * relevo["espera"])
        if resultado.get("estado") == "cancelado":
            raise InterruptedError(resultado.get("detalle", "Entrega cancelada."))
        if resultado.get("estado") != "ok":
            raise RuntimeError(resultado.get("detalle") or "El intermediario no confirmó la entrega.")

    def _copiar(self, origen, ruta_origen, nombre, destino, ruta_destino, final, size, verificar_origen=False):
        """Copia un tramo y publica el nombre final después de comprobar el tamaño."""
        # Asocia el parcial con los datos del origen y el nombre de destino.
        identidad = (
            origen["host"].lower(), int(origen["port"]), origen["user"], origen.get("tls", False),
            ruta_origen, nombre, size, final,
        )
        huella = sha256(repr(identidad).encode("utf-8")).hexdigest()[:24]
        tmp = f"envioftp-{huella}.part"
        intentos = int(self.cfg.get("reintentos", 5))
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
                self.prog = {"name": nombre, "size": size, "done": offset or 0}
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
                                       callback=self.avance, rest=offset or None)
                    finally:
                        # Desbloquea la escritura en la cola si se interrumpe la subida.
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
