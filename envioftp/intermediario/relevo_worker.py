"""Procesa la cola FTP desde el equipo con acceso al destino privado."""

import argparse
import ftplib
import logging
import posixpath
import threading
import time
from contextlib import contextmanager

from envioftp.ftp.cliente_ftp import existe
from envioftp.configuracion import Configuracion, DATA_DIR
from envioftp.ftp.copia_ftp import MotorCopiaFTP, YaExiste
from envioftp.intermediario.relevo import (
    INTERVALO, SOLICITUD, abrir_cola, artefacto, leer_json,
    publicar_json,
)
from envioftp.modelos import EstadoEnvio
from envioftp.validacion import nombre_final, ruta_relativa


def _borrar(ftp, nombre):
    try:
        ftp.delete(nombre)
    except ftplib.error_perm:
        # Si sigue presente, deja la solicitud para reintentar la limpieza.
        if existe(ftp, nombre):
            raise


def _finalizar(ftp, id_envio, resultado):
    # Mantiene los datos de las entregas fallidas y retira los de las completadas o canceladas.
    if resultado.get("estado") in (EstadoEnvio.OK, EstadoEnvio.CANCELADO):
        _borrar(ftp, artefacto(id_envio, "datos"))
    _borrar(ftp, artefacto(id_envio, "cancelar.json"))
    _borrar(ftp, artefacto(id_envio, "solicitud.json"))


def _solicitada_cancelacion(perfil, id_envio):
    with abrir_cola(perfil) as ftp:
        return existe(ftp, artefacto(id_envio, "cancelar.json"))


def _ruta_real(perfil, relativa):
    """Resuelve la subcarpeta y comprueba su ruta contra la raíz del perfil."""
    with abrir_cola(perfil) as ftp:
        base = ftp.pwd().rstrip("/") or "/"
        if relativa:
            ftp.cwd(relativa)
        actual = ftp.pwd()
        if actual != base and not actual.startswith(base.rstrip("/") + "/"):
            raise ValueError("La carpeta solicitada está fuera de la raíz del destino.")
        return actual


def _entregar(perfil, id_envio, solicitud, destinos, intentos, log):
    # El nombre recibido se resuelve en la lista de destinos permitidos del intermediario.
    destino = destinos.get(solicitud["destino"])
    if destino is None:
        raise ValueError("El destino solicitado no está habilitado en el intermediario.")
    ruta = ruta_relativa(solicitud["ruta"])
    nombre = nombre_final(solicitud["nombre"])
    tam = solicitud["tam"]
    if type(tam) is not int or tam < 0:
        raise ValueError("Tamaño de entrega no válido.")

    cancel = threading.Event()
    fin = threading.Event()
    if _solicitada_cancelacion(perfil, id_envio):
        raise InterruptedError("Entrega cancelada antes de iniciar el segundo tramo.")

    def vigilar():
        # Consulta las cancelaciones mientras el segundo tramo está en curso.
        while not fin.wait(INTERVALO):
            try:
                if _solicitada_cancelacion(perfil, id_envio):
                    cancel.set()
                    return
            except ftplib.all_errors:
                continue

    ruta_destino = _ruta_real(destino, ruta)
    motor = MotorCopiaFTP(intentos, cancel, log)
    monitor = threading.Thread(target=vigilar, daemon=True)
    monitor.start()
    try:
        motor.copiar(
            perfil, perfil.get("ruta") or "/", artefacto(id_envio, "datos"),
            destino, ruta_destino, nombre, tam, verificar_origen=True,
        )
    finally:
        fin.set()
        monitor.join()


def procesar_cola(perfil, destinos, intentos, log):
    """Procesa las solicitudes publicadas y registra un resultado por entrega."""
    with abrir_cola(perfil) as ftp:
        ids = sorted({
            coincidencia.group(1) for nombre in ftp.nlst()
            if (coincidencia := SOLICITUD.fullmatch(posixpath.basename(nombre)))
        })
    for id_envio in ids:
        respuesta = artefacto(id_envio, "resultado.json")
        try:
            with abrir_cola(perfil) as ftp:
                resultado = leer_json(ftp, respuesta)
                if resultado is not None:
                    # Si ya hay resultado, solo queda completar la limpieza de la cola.
                    _finalizar(ftp, id_envio, resultado)
                    continue
                try:
                    solicitud = leer_json(ftp, artefacto(id_envio, "solicitud.json"))
                except ValueError as error:
                    resultado = {"estado": EstadoEnvio.ERROR, "detalle": str(error)}
                    publicar_json(ftp, respuesta, resultado)
                    _finalizar(ftp, id_envio, resultado)
                    continue
            if solicitud is None:
                continue
            try:
                _entregar(perfil, id_envio, solicitud, destinos, intentos, log)
                resultado = {"estado": EstadoEnvio.OK}
            except InterruptedError as error:
                resultado = {"estado": EstadoEnvio.CANCELADO, "detalle": str(error)}
            except (ValueError, KeyError, TypeError, RuntimeError, YaExiste, ftplib.Error) as error:
                resultado = {"estado": EstadoEnvio.ERROR, "detalle": str(error)}
            with abrir_cola(perfil) as ftp:
                # Deja el resultado disponible para el cliente antes de retirar la solicitud.
                publicar_json(ftp, respuesta, resultado)
                log(f"{id_envio}: {resultado['estado']} {resultado.get('detalle', '')}".rstrip())
                _finalizar(ftp, id_envio, resultado)
        except (OSError, EOFError, ValueError, ftplib.Error) as error:
            log(f"{id_envio}: error de cola: {error}")


@contextmanager
def _bloqueo_worker():
    """Evita dos procesos de entrega bajo la misma cuenta de Windows."""
    import msvcrt

    with (DATA_DIR / "intermediario.lock").open("a+b") as archivo:
        archivo.seek(0)
        try:
            msvcrt.locking(archivo.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("Ya hay un proceso del intermediario bajo este usuario.") from error
        yield


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intermediario", required=True, help="Nombre del perfil FTP de la cola")
    parser.add_argument("--destino", action="append", required=True, help="Nombre del perfil autorizado, repetible")
    args = parser.parse_args(argv)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=DATA_DIR / "intermediario.log", encoding="utf-8",
        level=logging.INFO, format="%(asctime)s %(message)s",
    )
    try:
        cfg = Configuracion().cargar()
        perfiles = {perfil["nombre"]: perfil for perfil in cfg["conexiones"].values()}
        cola = perfiles[args.intermediario]
        destinos = {nombre: perfiles[nombre] for nombre in args.destino if nombre != args.intermediario}
        if len(destinos) != len(set(args.destino)):
            raise ValueError("Selecciona perfiles de destino distintos del perfil de la cola.")
        with _bloqueo_worker():
            logging.info("Procesando la cola de %s para %s", args.intermediario, ", ".join(destinos))
            while True:
                try:
                    procesar_cola(cola, destinos, int(cfg["reintentos"]), logging.info)
                except ftplib.all_errors as error:
                    logging.warning("No se pudo consultar la cola: %s", error)
                time.sleep(INTERVALO)
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        logging.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
