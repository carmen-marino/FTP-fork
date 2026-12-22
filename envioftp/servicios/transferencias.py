"""Coordina los tramos de cada archivo y publica el resultado del lote."""

import ftplib
import time
from datetime import datetime
from uuid import uuid4

from envioftp.ftp.copia_ftp import MotorCopiaFTP
from envioftp.formatos import fmt_dur, fmt_size
from envioftp.servicios.informes import preparar_informe
from envioftp.modelos import ArchivoEnvio, ProgresoCopia, ResultadoEnvio
from envioftp.servicios.notificaciones import enviar_correo
from envioftp.intermediario.relevo import PendienteEntrega, artefacto, esperar_resultado, retirar_datos, solicitar
from envioftp.validacion import nombre_final


class Transferencia:
    """Ejecuta un lote y publica el progreso y el resumen para la interfaz."""

    def __init__(self, cfg, src_dir, dst_dir, cancel, publicar, log):
        self.cfg = cfg
        self.src_dir = src_dir
        self.dst_dir = dst_dir
        self.cancel = cancel
        self.publicar = publicar
        self.log = log
        self.motor = MotorCopiaFTP(int(cfg.get("reintentos", 5)), cancel, log)
        self.hecho_previo = 0
        self.idx = (0, 0)
        self.etapa = ""

    @property
    def progreso(self):
        return self.motor.progreso

    def ejecutar(self, items):
        """Envía los archivos en orden y reúne un resultado por archivo."""
        items = [
            item if isinstance(item, ArchivoEnvio) else ArchivoEnvio(*item, self.cfg["origen"], self.src_dir)
            for item in items
        ]
        inicio = datetime.now()
        resultados = []
        n = len(items)
        for k, archivo in enumerate(items, 1):
            self.idx = (k, n)
            if self.cancel.is_set():
                resultados.append(ResultadoEnvio(archivo, "CANCELADO", ""))
                self.publicar(("estado", archivo, "Cancelado"))
                continue
            self.publicar(("estado", archivo, "Enviando…"))
            self.log(f"Enviando {archivo.referencia} ({fmt_size(archivo.tam)})")
            t0 = time.time()
            try:
                self.transferir(archivo)
                dur = fmt_dur(time.time() - t0)
                resultados.append(ResultadoEnvio(archivo, "OK", dur))
                self.publicar(("estado", archivo, "✔ Enviado"))
                self.log(f"OK {archivo.referencia} en {dur}")
            except InterruptedError:
                resultados.append(ResultadoEnvio(archivo, "CANCELADO", ""))
                self.publicar(("estado", archivo, "Cancelado"))
                self.log(f"Cancelado {archivo.referencia}")
            except PendienteEntrega as e:
                resultados.append(ResultadoEnvio(archivo, "PENDIENTE", str(e)))
                self.publicar(("estado", archivo, "Pendiente en el intermediario"))
                self.log(str(e))
            except Exception as e:
                resultados.append(ResultadoEnvio(archivo, "ERROR", str(e)))
                self.publicar(("estado", archivo, "✖ Error"))
                self.log(f"ERROR {archivo.referencia}: {e}")
            self.motor.progreso = ProgresoCopia()
            self.hecho_previo += archivo.tam

        fin = datetime.now()
        ext = self.cfg.get("extension", ".mxf")
        relevo = self.cfg.get("relevo") or {}
        relevo = relevo if relevo.get("activo") else None
        destino = relevo["destino"] if relevo else self.cfg["destino"]["host"]
        informe = preparar_informe(
            resultados, inicio, fin, destino, self.dst_dir, ext,
            relevo["conexion"]["host"] if relevo else None,
        )
        extra = ""
        if self.cfg["smtp"].get("activo"):
            try:
                enviar_correo(self.cfg["smtp"], informe.asunto, informe.cuerpo)
                self.log("El servidor SMTP ha aceptado el correo de confirmación.")
                extra = "\n\nCorreo de confirmación aceptado por el servidor SMTP."
            except Exception as e:
                self.log(f"ERROR al enviar el correo: {e}")
                extra = f"\n\n⚠ Error de correo: {e}"

        self.publicar(("fin", informe.resumen + extra, resultados))

    def transferir(self, archivo):
        """Elige la ruta directa o la ruta por intermediario para un archivo."""
        cfg = self.cfg
        final = archivo.nombre + cfg.get("extension", ".mxf")
        relevo = cfg.get("relevo") or {}
        if relevo.get("activo"):
            return self._por_intermediario(relevo, archivo, nombre_final(final))
        return self.motor.copiar(
            archivo.origen, archivo.ruta, archivo.nombre, cfg["destino"], self.dst_dir, final, archivo.tam,
        )

    def _por_intermediario(self, relevo, archivo, final):
        # Copia primero los datos. La solicitud se publica cuando ya están en la cola.
        id_envio = uuid4().hex
        cola = relevo["conexion"]
        self.etapa = "Origen → intermediario"
        self.motor.copiar(
            archivo.origen, archivo.ruta, archivo.nombre, cola, cola.get("ruta") or "/",
            artefacto(id_envio, "datos"), archivo.tam,
        )
        if self.cancel.is_set():
            try:
                retirar_datos(cola, id_envio)
            except ftplib.all_errors as error:
                self.log(f"No se pudo retirar el archivo {id_envio} del intermediario: {error}")
            raise InterruptedError("Cancelado antes de publicar la entrega.")
        self.etapa = "Intermediario → destino · esperando confirmación"
        solicitar(cola, id_envio, relevo["destino"], self.dst_dir, final, archivo.tam)
        self.log(f"Entrega {id_envio}: publicada para {relevo['destino']}")
        resultado = esperar_resultado(cola, id_envio, self.cancel, 60 * relevo["espera"])
        if resultado.get("estado") == "cancelado":
            raise InterruptedError(resultado.get("detalle", "Entrega cancelada."))
        if resultado.get("estado") != "ok":
            raise RuntimeError(resultado.get("detalle") or "El intermediario no confirmó la entrega.")
