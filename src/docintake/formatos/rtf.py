"""RTF: texto con striprtf; las imagenes (`\\pict`) no se extraen y se avisan."""

from __future__ import annotations

import re

from striprtf.striprtf import rtf_to_text

from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo

_ANSICPG = re.compile(rb"\\ansicpg(\d{3,5})")
_PICT = re.compile(rb"\\pict(?![a-zA-Z])")
_MIN_ALNUM = 20


def rtf_a_texto(rtf: str, codificacion: str = "cp1252") -> str:
    """Texto plano de un RTF ya decodificado (ASCII con escapes). `codificacion` solo rige
    si el RTF no declara `\\ansicpgNNNN` (striprtf da prioridad a la declarada)."""
    return rtf_to_text(rtf, encoding=codificacion, errors="replace")


def _codificacion(datos: bytes) -> str:
    m = _ANSICPG.search(datos[:4096])
    if m is not None:
        try:
            nombre = f"cp{int(m.group(1))}"
            "".encode(nombre)
            return nombre
        except LookupError:
            pass
    return "cp1252"


def convertir_rtf(datos: bytes, contexto: Contexto) -> Conversion:
    imagenes = len(_PICT.findall(datos))
    texto = rtf_a_texto(datos.decode("latin-1"), _codificacion(datos)).strip()
    avisos = [f"imagenes_no_extraidas:{imagenes}"] if imagenes else []
    hay_texto = sum(c.isalnum() for c in texto) >= _MIN_ALNUM
    if imagenes and not hay_texto:
        return Conversion(estado="requiere_ocr", tramos=[], avisos=avisos, paginas=None, hojas=None)
    if not texto:
        return Conversion(estado="no_soportado", tramos=[], avisos=["sin_texto"], paginas=None, hojas=None)
    estado = "parcial" if imagenes else "ok"
    return Conversion(estado=estado, tramos=[Tramo("seccion:1", texto)], avisos=avisos, paginas=None, hojas=None)


registrar("rtf", convertir_rtf)
