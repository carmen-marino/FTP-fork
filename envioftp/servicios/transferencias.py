"""Coordina los tramos de cada archivo y publica el resultado del lote."""

import ftplib
import time
from datetime import datetime
from uuid import uuid4

from envioftp.constantes import EXTENSION_PREDETERMINADA, INTENTOS_TRANSFERENCIA
from envioftp.eventos import EstadoArchivo, LoteTerminado
from envioftp.ftp.copia_ftp import MotorCopiaFTP
from envioftp.formatos import fmt_dur, fmt_size
from envioftp.servicios.informes import preparar_informe
from envioftp.modelos import EstadoEnvio, ArchivoEnvio, ProgresoCopia, ResultadoEnvio
from envioftp.servicios.notificaciones import enviar_correo
from envioftp.intermediario.relevo import PendienteEntrega, artefacto, esperar_resultado, retirar_datos, solicitar
from envioftp.validacion import nombre_final


class Transferencia:
    """Ejecuta un lote y publica el progreso y el resumen para la interfaz."""

    def __init__(self, cfg, dst_dir, cancel, publicar, log):
        self.cfg = cfg
        self.extension = cfg.get("extension", EXTENSION_PREDETERMINADA)
        relevo = cfg.get("relevo") or {}
        self.relevo = relevo if relevo.get("activo") else None
        self.dst_dir = dst_dir
        self.cancel = cancel
        self.publicar = publicar
        self.log = log
        self.motor = MotorCopiaFTP(int(cfg.get("reintentos", INTENTOS_TRANSFERENCIA)), cancel, log)
        self.hecho_previo = 0
        self.idx = (0, 0)
        self.etapa = ""

    @property
    def progreso(self):
        return self.motor.progreso

    def ejecutar(self, items: list[ArchivoEnvio]):
        """Envía los archivos en orden y reúne un resultado por archivo."""
        inicio = datetime.now()
        resultados = []
        try:
            for k, archivo in enumerate(items, 1):
                self.idx = (k, len(items))
                resultados.append(self._procesar_archivo(archivo))
                self.motor.progreso = ProgresoCopia()
                self.hecho_previo += archivo.tam
            resumen = self._resumir(resultados, inicio)
        except Exception as error:
            # Conserva las entregas ya confirmadas y permite que Tkinter cierre el lote.
            resumen = f"Error al procesar el lote ({type(error).__name__}): {error}"
            self.log(resumen)
        self.publicar(LoteTerminado(resumen, resultados))

    def _procesar_archivo(self, archivo: ArchivoEnvio) -> ResultadoEnvio:
        if self.cancel.is_set():
            self.publicar(EstadoArchivo(archivo, "Cancelado"))
            return ResultadoEnvio(archivo, EstadoEnvio.CANCELADO, "")

        self.publicar(EstadoArchivo(archivo, "Enviando…"))
        self.log(f"Enviando {archivo.referencia} ({fmt_size(archivo.tam)})")
        inicio = time.monotonic()
        try:
            self.transferir(archivo)
        except InterruptedError:
            self.publicar(EstadoArchivo(archivo, "Cancelado"))
            self.log(f"Cancelado {archivo.referencia}")
            return ResultadoEnvio(archivo, EstadoEnvio.CANCELADO, "")
        except PendienteEntrega as error:
            self.publicar(EstadoArchivo(archivo, "Pendiente en el intermediario"))
            self.log(str(error))
            return ResultadoEnvio(archivo, EstadoEnvio.PENDIENTE, str(error))
        except Exception as error:
            # Aísla el fallo de este archivo para que continúe el resto del lote.
            self.publicar(EstadoArchivo(archivo, "✖ Error"))
            self.log(f"ERROR {archivo.referencia}: {error}")
            return ResultadoEnvio(archivo, EstadoEnvio.ERROR, str(error))

        duracion = fmt_dur(time.monotonic() - inicio)
        self.publicar(EstadoArchivo(archivo, "✔ Enviado"))
        self.log(f"OK {archivo.referencia} en {duracion}")
        return ResultadoEnvio(archivo, EstadoEnvio.OK, duracion)

    def _resumir(self, resultados: list[ResultadoEnvio], inicio: datetime) -> str:
        relevo = self.relevo
        destino = relevo["destino"] if relevo else self.cfg["destino"]["host"]
        informe = preparar_informe(
            resultados, inicio, datetime.now(), destino, self.dst_dir, self.extension,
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

        return informe.resumen + extra

    def transferir(self, archivo):
        """Elige la ruta directa o la ruta por intermediario para un archivo."""
        final = archivo.nombre + self.extension
        if self.relevo:
            return self._por_intermediario(self.relevo, archivo, nombre_final(final))
        return self.motor.copiar(
            archivo.origen, archivo.ruta, archivo.nombre, self.cfg["destino"], self.dst_dir, final, archivo.tam,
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
        if resultado.get("estado") == EstadoEnvio.CANCELADO:
            raise InterruptedError(resultado.get("detalle", "Entrega cancelada."))
        if resultado.get("estado") != EstadoEnvio.OK:
            raise RuntimeError(resultado.get("detalle") or "El intermediario no confirmó la entrega.")
