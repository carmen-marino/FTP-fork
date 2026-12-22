"""Cola de archivos en memoria para un único destino por lote."""

from collections import Counter
from dataclasses import replace
from typing import Iterable

from envioftp.modelos import EstadoEnvio, ArchivoEnvio, PerfilFTP, ResultadoEnvio


class Cola:
    def __init__(self):
        self._archivos = {}

    def __len__(self):
        return len(self._archivos)

    def __iter__(self):
        return iter(self._archivos.values())

    def agregar(self, archivos: Iterable[ArchivoEnvio]):
        for archivo in archivos:
            self._archivos[archivo.clave] = archivo

    def quitar(self, clave):
        self._archivos.pop(clave, None)

    def aplicar_resultados(self, resultados: Iterable[ResultadoEnvio]):
        for resultado in resultados:
            if resultado.estado in (EstadoEnvio.OK, EstadoEnvio.PENDIENTE):
                self.quitar(resultado.archivo.clave)

    def preparar(self, perfiles: dict[str, PerfilFTP]) -> list[ArchivoEnvio]:
        """Actualiza las credenciales solo si la conexión sigue siendo la misma."""
        items = []
        for archivo in self:
            perfil = perfiles.get(archivo.perfil_id) if archivo.perfil_id is not None else None
            if perfil is None or any(
                perfil.get(campo) != archivo.origen.get(campo) for campo in ("host", "port", "user", "tls")
            ):
                raise ValueError(
                    f"Ha cambiado la conexión de {archivo.referencia}. Quita esa entrada y vuelve a añadirla."
                )
            items.append(replace(archivo, origen=perfil))
        nombres = Counter(a.nombre for a in items)
        repetidos = [nombre for nombre, cantidad in nombres.items() if cantidad > 1]
        if repetidos:
            raise ValueError(
                "Coinciden los nombres de destino. Quita los duplicados o envíalos a carpetas distintas.\n\n"
                + "\n".join(repetidos[:8])
            )
        return items
