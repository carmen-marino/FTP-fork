"""Datos compartidos por la cola, la copia y los informes."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import NotRequired, TypedDict


class PerfilFTP(TypedDict):
    host: str
    port: int
    user: str
    nombre: NotRequired[str]
    password: NotRequired[str]
    ruta: NotRequired[str]
    tls: NotRequired[bool]


@dataclass(frozen=True)
class ArchivoEnvio:
    nombre: str
    tam: int
    origen: PerfilFTP = field(repr=False)
    ruta: str
    perfil_id: str | None = None

    @property
    def clave(self):
        return self.perfil_id, self.ruta, self.nombre

    @property
    def referencia(self):
        return f"{self.origen.get('nombre', self.origen['host'])} · {self.ruta.rstrip('/')}/{self.nombre}"


class EstadoEnvio(StrEnum):
    """Los valores coinciden con el protocolo JSON del intermediario."""

    OK = "ok"
    ERROR = "error"
    CANCELADO = "cancelado"
    PENDIENTE = "pendiente"


@dataclass(frozen=True)
class ResultadoEnvio:
    archivo: ArchivoEnvio
    estado: EstadoEnvio
    detalle: str


@dataclass
class ProgresoCopia:
    nombre: str = ""
    tam: int = 0
    enviados: int = 0
