"""Guarda de zip compartida por los formatos Office (DOCX, XLSX, PPTX).

Mira solo el directorio central (`file_size` / `compress_size`); nunca descomprime.
"""

from __future__ import annotations

import io
import zipfile

RAZON_MAXIMA = 100  # descomprimido / comprimido por entrada
# Piso de la razon: una entrada pequena (p. ej. XML de Office muy repetitivo, o una de pocos KiB
# de espacios) puede comprimir mas de 100:1 sin ser peligrosa; la razon solo es senal de bomba
# cuando la entrada descomprimida es grande. El dano total ya lo acota el limite de suma.
_PISO_RAZON = 2**20  # 1 MiB


def revisar_zip(datos: bytes, limite: int) -> str | None:
    """`None` si el zip es aceptable; `zip_grande` si lo descomprimido supera `limite` o una
    entrada supera la razon 100:1; `zip_corrupto` si no se puede abrir."""
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            entradas = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, EOFError):
        return "zip_corrupto"
    total = 0
    for e in entradas:
        total += e.file_size
        if total > limite:
            return "zip_grande"
        if e.file_size >= _PISO_RAZON and e.file_size > RAZON_MAXIMA * max(e.compress_size, 1):
            return "zip_grande"
    return None
