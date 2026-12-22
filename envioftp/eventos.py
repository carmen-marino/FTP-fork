"""Mensajes de los hilos de trabajo, independientes de Tkinter."""

from dataclasses import dataclass

from envioftp.modelos import ArchivoEnvio, ResultadoEnvio


@dataclass(frozen=True)
class Registro:
    linea: str


@dataclass(frozen=True)
class DirectorioCargado:
    lado: str
    consulta: object
    ruta: str
    carpetas: list[str]
    archivos: list[tuple[str, int]]


@dataclass(frozen=True)
class ErrorDirectorio:
    lado: str
    consulta: object
    ruta: str
    error: str


@dataclass(frozen=True)
class GestionTerminada:
    lado: str
    ruta: str
    abrir: str
    errores: list[str]


@dataclass(frozen=True)
class EstadoArchivo:
    archivo: ArchivoEnvio
    texto: str


@dataclass(frozen=True)
class LoteTerminado:
    resumen: str
    resultados: list[ResultadoEnvio]


Evento = Registro | DirectorioCargado | ErrorDirectorio | GestionTerminada | EstadoArchivo | LoteTerminado
