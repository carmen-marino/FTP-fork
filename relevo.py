"""Cola de entregas en la carpeta FTP del intermediario."""

import ftplib
import io
import json
import re
import time
from contextlib import contextmanager
from uuid import uuid4

from cliente_ftp import cerrar, conectar, existe

INTERVALO = 2
LIMITE_JSON = 64 * 1024
SOLICITUD = re.compile(r"envioftp-([a-f0-9]{32})\.solicitud\.json")


class PendienteEntrega(Exception):
    """El estado final se sigue resolviendo fuera del equipo cliente."""


def artefacto(id_envio, sufijo):
    return f"envioftp-{id_envio}.{sufijo}"


def ruta_relativa(ruta):
    """Normaliza una ruta relativa para enviarla al intermediario."""
    ruta = ruta.strip()
    if ruta in ("", "."):
        return ""
    if any(c in "\\:" or ord(c) < 32 for c in ruta) or any(
        parte in ("", ".", "..") for parte in ruta.split("/")
    ):
        raise ValueError("Usa una ruta relativa a la carpeta del destino, sin «..» ni barra inicial.")
    return ruta


def nombre_final(nombre):
    if not isinstance(nombre, str) or nombre in ("", ".", "..") or any(
        c in "/\\:" or ord(c) < 32 for c in nombre
    ):
        raise ValueError("Nombre de archivo de entrega no válido.")
    return nombre


@contextmanager
def abrir_cola(perfil):
    ftp = conectar(perfil, timeout=10)
    try:
        yield ftp
    finally:
        cerrar(ftp)


def leer_json(ftp, nombre):
    """Devuelve un mensaje de la cola si está presente y tiene el formato esperado."""
    if not existe(ftp, nombre):
        return None
    datos = io.BytesIO()

    def escribir(bloque):
        if datos.tell() + len(bloque) > LIMITE_JSON:
            raise ValueError("El mensaje de la cola supera el tamaño permitido.")
        datos.write(bloque)

    ftp.retrbinary("RETR " + nombre, escribir)
    mensaje = json.loads(datos.getvalue())
    if not isinstance(mensaje, dict):
        raise ValueError("Formato de mensaje de la cola no válido.")
    return mensaje


def publicar_json(ftp, nombre, datos):
    # Escribe con un nombre temporal para publicar el mensaje completo de una vez.
    temporal = f"{nombre}.{uuid4().hex}.tmp"
    try:
        contenido = io.BytesIO(json.dumps(datos, ensure_ascii=False).encode("utf-8"))
        ftp.storbinary("STOR " + temporal, contenido)
        ftp.rename(temporal, nombre)
    except Exception:
        try:
            ftp.delete(temporal)
        except ftplib.all_errors:
            pass
        raise


def solicitar(perfil, id_envio, destino, ruta, nombre, tam):
    datos = {
        "destino": destino, "ruta": ruta_relativa(ruta),
        "nombre": nombre_final(nombre), "tam": tam,
    }
    nombre_solicitud = artefacto(id_envio, "solicitud.json")
    nombre_resultado = artefacto(id_envio, "resultado.json")
    ultima_incidencia = None
    for _ in range(3):
        try:
            with abrir_cola(perfil) as ftp:
                # Una solicitud o un resultado existente confirma que este ID ya se publicó.
                if not existe(ftp, nombre_solicitud) and not existe(ftp, nombre_resultado):
                    publicar_json(ftp, nombre_solicitud, datos)
            return
        except ftplib.all_errors as error:
            ultima_incidencia = error
    raise PendienteEntrega(f"No se pudo confirmar la publicación de {id_envio}: {ultima_incidencia}")


def retirar_datos(perfil, id_envio):
    with abrir_cola(perfil) as ftp:
        ftp.delete(artefacto(id_envio, "datos"))


def esperar_resultado(perfil, id_envio, cancel, espera):
    """Consulta el resultado y comunica al intermediario una petición de cancelación."""
    limite = time.monotonic() + espera
    limite_cancelacion = None
    cancelacion_publicada = False
    ultimo_error = ""
    while True:
        if cancel.is_set() and limite_cancelacion is None:
            # La cancelación tiene su propio plazo para recibir una respuesta del intermediario.
            limite_cancelacion = time.monotonic() + 15
        try:
            with abrir_cola(perfil) as ftp:
                resultado = leer_json(ftp, artefacto(id_envio, "resultado.json"))
                if resultado is not None:
                    return resultado
                if limite_cancelacion is not None and not cancelacion_publicada:
                    publicar_json(ftp, artefacto(id_envio, "cancelar.json"), {})
                    cancelacion_publicada = True
        except ftplib.all_errors as error:
            ultimo_error = f" Última incidencia: {error}"
        if limite_cancelacion is not None:
            if time.monotonic() >= limite_cancelacion:
                raise PendienteEntrega(f"Cancelación de {id_envio} pendiente de confirmación.{ultimo_error}")
            time.sleep(INTERVALO)
        else:
            if time.monotonic() >= limite:
                raise PendienteEntrega(f"La entrega {id_envio} sigue pendiente en el intermediario.{ultimo_error}")
            cancel.wait(INTERVALO)
