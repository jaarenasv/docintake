"""Metadatos del documento: saneado, modo y conversion de fechas.

Los metadatos crudos vienen del conversor (en `Conversion.metadatos`) y se aplican segun el modo
pedido por el usuario. Los problemas del documento (claves vacias, valores no str, fechas raras)
se descartan o devuelven None: nunca lanzan excepcion. Solo un modo invalido es ValueError (error
del programador).
"""

from __future__ import annotations

import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Literal

Modo = Literal["ninguno", "basicos", "completos"]

BASICOS = ("titulo", "creado", "modificado", "idioma")
COMPLETOS = BASICOS + ("autor", "ultimo_autor", "empresa", "remitente")

_MAX = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

_PDF_FECHA = re.compile(
    r"^D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})([+-])(\d{2})'(\d{2})'$"
)


def _sano(valor: object) -> str | None:
    """Devuelve el valor saneado o None si no es str, esta vacio o supera los 300 caracteres."""
    if not isinstance(valor, str):
        return None
    # Tab y salto de linea se convierten en espacio; el resto de controles (categoria C*) se quitan.
    texto = valor.replace("\t", " ").replace("\n", " ").replace("\r", " ")
    texto = _CONTROL.sub("", texto).strip()
    if not texto:
        return None
    return texto[:_MAX]


def aplicar(crudos: dict | None, modo: Modo) -> dict[str, str] | None:
    """Aplica el modo a los metadatos crudos.

    `ninguno` -> None. De otro modo, solo las claves del modo, valores str saneados (sin controles,
    strip, maximo 300), vacios descartados. Dict vacio -> None.
    """
    if modo == "ninguno":
        return None
    claves = BASICOS if modo == "basicos" else COMPLETOS
    if not crudos:
        return None
    resultado: dict[str, str] = {}
    for clave in claves:
        valor = _sano(crudos.get(clave))
        if valor:
            resultado[clave] = valor
    return resultado or None


def fecha_iso(valor: str | datetime) -> str | None:
    """Convierte una fecha a ISO 8601.

    Acepta ISO 8601, `D:YYYYMMDDHHmmSS±HH'mm'` de PDF y fechas RFC 2822 de correo. Devuelve ISO 8601
    o None si no se puede interpretar. Preserva la hora local y el offset originales.
    """
    if isinstance(valor, datetime):
        if valor.tzinfo is None:
            return valor.strftime("%Y-%m-%dT%H:%M:%S")
        offset = valor.utcoffset()
        if offset is None:
            return valor.strftime("%Y-%m-%dT%H:%M:%S")
        total = int(offset.total_seconds())
        sign = "+" if total >= 0 else "-"
        hh, mm = divmod(abs(total), 3600)
        mm //= 60
        return f"{valor.strftime('%Y-%m-%dT%H:%M:%S')}{sign}{hh:02d}:{mm:02d}"
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    m = _PDF_FECHA.match(texto)
    if m:
        y, mo, d, h, mi, s, sign, hh, mm = m.groups()
        try:
            datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
        except ValueError:
            return None
        return f"{y}-{mo}-{d}T{h}:{mi}:{s}{sign}{hh}:{mm}"
    # Fecha simple ISO: YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        return texto
    # ISO 8601 con hora y offset (con o sin dos puntos en el offset)
    m = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})([+-])(\d{2}):?(\d{2})", texto)
    if m:
        return f"{m[1]}T{m[2]}{m[3]}{m[4]}:{m[5]}"
    try:
        dt = parsedate_to_datetime(texto)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d")
    offset = dt.utcoffset()
    if offset is None:
        return dt.strftime("%Y-%m-%d")
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    hh, mm = divmod(abs(total), 3600)
    mm //= 60
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}{sign}{hh:02d}:{mm:02d}"
