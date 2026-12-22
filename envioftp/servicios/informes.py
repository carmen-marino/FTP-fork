"""Resumen de un lote para la interfaz y el correo."""

import getpass
import socket
from dataclasses import dataclass
from datetime import datetime

from envioftp.formatos import fmt_size
from envioftp.modelos import EstadoEnvio, ResultadoEnvio


@dataclass(frozen=True)
class Informe:
    resumen: str
    asunto: str
    cuerpo: str


def preparar_informe(resultados: list[ResultadoEnvio], inicio: datetime, fin: datetime,
                     destino: str, ruta: str, extension: str, intermediario: str | None = None) -> Informe:
    ok = [r for r in resultados if r.estado == EstadoEnvio.OK]
    err = [r for r in resultados if r.estado == EstadoEnvio.ERROR]
    canc = [r for r in resultados if r.estado == EstadoEnvio.CANCELADO]
    pendientes = [r for r in resultados if r.estado == EstadoEnvio.PENDIENTE]

    lineas = [f"Operador: {getpass.getuser()}  (equipo: {socket.gethostname()})",
              f"Inicio: {inicio:%d/%m/%Y %H:%M:%S}",
              f"Fin:    {fin:%d/%m/%Y %H:%M:%S}",
              f"Destino: {destino}  {ruta}"]
    if intermediario is not None:
        lineas.append(f"Intermediario: {intermediario}")
    lineas.append("")
    lineas.append(f"Enviados correctamente ({len(ok)}):")
    lineas += [
        f"  - {r.archivo.referencia} → {r.archivo.nombre}{extension} ({fmt_size(r.archivo.tam)}, {r.detalle})"
        for r in ok
    ] or ["  (ninguno)"]
    if err:
        lineas += ["", f"Con error ({len(err)}):"] + [f"  - {r.archivo.referencia}: {r.detalle}" for r in err]
    if canc:
        lineas += ["", f"Cancelados ({len(canc)}):"] + [f"  - {r.archivo.referencia}" for r in canc]
    if pendientes:
        lineas += ["", f"Pendientes ({len(pendientes)}):"] + [
            f"  - {r.archivo.referencia}: {r.detalle}" for r in pendientes
        ]
    cuerpo = "\n".join(lineas)

    asunto = f"[Envío FTP] {len(ok)} correctos, {len(err)} con error, {len(canc)} cancelados"
    if pendientes:
        asunto += f", {len(pendientes)} pendientes"
    asunto += f" - {fin:%d/%m/%Y}"
    resumen = f"Correctos: {len(ok)}\nCon error: {len(err)}\nCancelados: {len(canc)}"
    if pendientes:
        resumen += f"\nPendientes en el intermediario: {len(pendientes)}"
    return Informe(resumen, asunto, cuerpo)
