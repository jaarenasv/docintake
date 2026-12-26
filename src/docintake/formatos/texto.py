"""Texto plano, JSON y XML: el texto sale tal cual; JSON y XML, en un bloque de codigo."""

from __future__ import annotations

import codecs
import re

from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo

_BACKTICKS = re.compile(r"`+")


def _decodificar(datos: bytes) -> str:
    if datos.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return datos.decode("utf-16", errors="replace")
    try:
        return datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        return datos.decode("cp1252", errors="replace")


def cerco(texto: str, lenguaje: str) -> str:
    """Bloque de codigo con un cerco mas largo que cualquier racha de backticks del texto."""
    mayor = max((len(m.group()) for m in _BACKTICKS.finditer(texto)), default=0)
    marca = "`" * max(3, mayor + 1)
    return f"{marca}{lenguaje}\n{texto}\n{marca}"


def _convertir(datos: bytes, lenguaje: str | None) -> Conversion:
    texto = _decodificar(datos)
    if not texto.strip():
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["sin_texto"], paginas=None, hojas=None)
    cuerpo = texto if lenguaje is None else cerco(texto.strip("\r\n"), lenguaje)
    return Conversion(
        estado="ok", tramos=[Tramo("seccion:1", cuerpo)], avisos=[], paginas=None, hojas=None)


def convertir_texto(datos: bytes, contexto: Contexto) -> Conversion:
    return _convertir(datos, None)


def convertir_json(datos: bytes, contexto: Contexto) -> Conversion:
    return _convertir(datos, "json")


def convertir_xml(datos: bytes, contexto: Contexto) -> Conversion:
    return _convertir(datos, "xml")


registrar("texto", convertir_texto)
registrar("json", convertir_json)
registrar("xml", convertir_xml)
