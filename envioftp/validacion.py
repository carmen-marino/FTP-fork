"""Validación de rutas y nombres de entrega sin dependencias de red."""


def ruta_relativa(ruta):
    """Normaliza una ruta relativa para enviarla al intermediario."""
    if not isinstance(ruta, str):
        raise ValueError("La ruta debe ser texto.")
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
