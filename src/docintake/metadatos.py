"""Metadatos del documento: saneado, modo y conversion de fechas.

Los metadatos crudos vienen del conversor (en `Conversion.metadatos`) y se aplican segun el modo
pedido por el usuario. Los problemas del documento (claves vacias, valores no str, fechas raras)
se descartan o devuelven None: nunca lanzan excepcion. Solo un modo invalido es ValueError (error
del programador).
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Literal

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring
from xml.etree.ElementTree import ParseError

Modo = Literal["ninguno", "basicos", "completos"]

BASICOS = ("titulo", "creado", "modificado", "idioma")
COMPLETOS = BASICOS + ("autor", "ultimo_autor", "empresa", "remitente")

_MODOS_VALIDOS = ("ninguno", "basicos", "completos")
_MAX = 300

_PDF_FECHA = re.compile(
    r"^D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})([+-])(\d{2})'(\d{2})'$"
)
_PDF_FECHA_Z = re.compile(r"^D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})Z$")
_PDF_FECHA_SIN_OFFSET = re.compile(r"^D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$")
_PDF_FECHA_CORTA = re.compile(r"^D:(\d{4})(\d{2})(\d{2})$")
_ISO_FECHA_HORA = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})([+-])(\d{2}):?(\d{2})$"
)
_ISO_FECHA_HORA_Z = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})Z$")
_ISO_FECHA_HORA_SIN_OFFSET = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})$")


def validar_modo(modo: Modo) -> None:
    """Lanza ValueError si `modo` no es uno de los tres modos validos."""
    if modo not in _MODOS_VALIDOS:
        raise ValueError("metadatos debe ser 'ninguno', 'basicos' o 'completos'")


def _sano(valor: object) -> str | None:
    """Devuelve el valor saneado o None si no es str, esta vacio o supera los 300 caracteres.

    Quita todos los caracteres de categoria Unicode Cc, Cf, Cs, Co, Zl, Zp. Tab y saltos de linea
    se convierten en espacio. Colapsa espacios repetidos, hace strip y limita a 300 caracteres.
    """
    if not isinstance(valor, str):
        return None
    # Tab y salto de linea se convierten en espacio.
    texto = valor.replace("\t", " ").replace("\n", " ").replace("\r", " ")
    # Quita caracteres de categoria C* (control), Zl y Zp (separadores de linea/parrafo).
    texto = "".join(c for c in texto
                    if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp"))
    # Colapsa espacios repetidos y hace strip.
    texto = " ".join(texto.split()).strip()
    if not texto:
        return None
    return texto[:_MAX]


def aplicar(crudos: dict | None, modo: Modo) -> dict[str, str] | None:
    """Aplica el modo a los metadatos crudos.

    `ninguno` -> None. Si `crudos` no es un dict, devuelve None. De otro modo, solo las claves del
    modo, valores str saneados (sin controles, strip, maximo 300), vacios descartados. Dict vacio
    -> None.
    """
    if modo == "ninguno":
        return None
    if not isinstance(crudos, dict):
        return None
    claves = BASICOS if modo == "basicos" else COMPLETOS
    if not crudos:
        return None
    resultado: dict[str, str] = {}
    for clave in claves:
        if clave in ("creado", "modificado"):
            valor = crudos.get(clave)
            if not isinstance(valor, (str, datetime)):
                continue
            fecha = fecha_iso(valor)
            if fecha is None:
                continue
            resultado[clave] = fecha
        else:
            valor = _sano(crudos.get(clave))
            if valor:
                resultado[clave] = valor
    return resultado or None


def _fecha_valida(y: int, mo: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> bool:
    """True si la fecha/hora esta en rango valido (usa datetime para validar de verdad)."""
    try:
        datetime(y, mo, d, h, mi, s)
        return True
    except ValueError:
        return False


def _offset_iso(sign: str, hh: str, mm: str) -> str:
    return f"{sign}{int(hh):02d}:{int(mm):02d}"


def fecha_iso(valor: str | datetime) -> str | None:
    """Convierte una fecha a ISO 8601.

    Acepta ISO 8601 (con o sin offset, con Z o sin offset), `D:YYYYMMDDHHmmSS±HH'mm'` de PDF (con
    Z, con offset o sin offset, y formas truncadas D:YYYYMMDD), y fechas RFC 2822 de correo.
    Devuelve ISO 8601 o None si no se puede interpretar o la fecha esta fuera de rango. Para Z
    conserva la forma ISO con +00:00.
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
    # PDF D:YYYYMMDDHHmmSS±HH'mm'
    m = _PDF_FECHA.match(texto)
    if m:
        y, mo, d, h, mi, s, sign, hh, mm = m.groups()
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{y}-{mo}-{d}T{h}:{mi}:{s}{_offset_iso(sign, hh, mm)}"
    # PDF D:YYYYMMDDHHmmSSZ
    m = _PDF_FECHA_Z.match(texto)
    if m:
        y, mo, d, h, mi, s = m.groups()
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{y}-{mo}-{d}T{h}:{mi}:{s}+00:00"
    # PDF D:YYYYMMDDHHmmSS (sin offset)
    m = _PDF_FECHA_SIN_OFFSET.match(texto)
    if m:
        y, mo, d, h, mi, s = m.groups()
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{y}-{mo}-{d}T{h}:{mi}:{s}"
    # PDF D:YYYYMMDD (truncada)
    m = _PDF_FECHA_CORTA.match(texto)
    if m:
        y, mo, d = m.groups()
        if not _fecha_valida(int(y), int(mo), int(d)):
            return None
        return f"{y}-{mo}-{d}"
    # Fecha simple ISO: YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        if not _fecha_valida(int(texto[:4]), int(texto[5:7]), int(texto[8:10])):
            return None
        return texto
    # ISO 8601 con hora y offset (con o sin dos puntos en el offset)
    m = _ISO_FECHA_HORA.match(texto)
    if m:
        y, mo, d = m[1].split("-")
        h, mi, s = m[2].split(":")
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{m[1]}T{m[2]}{m[3]}{m[4]}:{m[5]}"
    # ISO 8601 con hora y Z
    m = _ISO_FECHA_HORA_Z.match(texto)
    if m:
        y, mo, d = m[1].split("-")
        h, mi, s = m[2].split(":")
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{m[1]}T{m[2]}+00:00"
    # ISO 8601 con hora sin offset
    m = _ISO_FECHA_HORA_SIN_OFFSET.match(texto)
    if m:
        y, mo, d = m[1].split("-")
        h, mi, s = m[2].split(":")
        if not _fecha_valida(int(y), int(mo), int(d), int(h), int(mi), int(s)):
            return None
        return f"{m[1]}T{m[2]}"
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


# Tope de lectura de cada parte de un documento de oficina (zip): 1 MiB + 1; si se pasa, se ignora.
_LIMITE_PARTE = 1 << 20


def _leer_parte(z: zipfile.ZipFile, nombre: str) -> bytes | None:
    """Lee `nombre` del zip con tope de 1 MiB. Devuelve None si falta, no se lee o supera el tope."""
    try:
        with z.open(nombre) as f:
            datos = f.read(_LIMITE_PARTE + 1)
    except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
        return None
    if len(datos) > _LIMITE_PARTE:
        return None
    return datos


def _parsear_xml(datos: bytes | None):
    """Devuelve el raiz XML o None si no hay datos o el XML es invalido/hostil."""
    if datos is None:
        return None
    try:
        return fromstring(datos)
    except (DefusedXmlException, ValueError, zipfile.BadZipFile, ParseError):
        return None


def _texto_etiqueta(el, ns: str, nombre: str) -> str | None:
    """Texto del primer elemento (en cualquier profundidad) con el nombre dado en el namespace `ns`."""
    if el is None:
        return None
    hijo = el.find(f".//{{{ns}}}{nombre}")
    if hijo is None:
        return None
    return "".join(hijo.itertext())


# Namespaces OOXML (docProps).
_NS_DC = "http://purl.org/dc/elements/1.1/"
_NS_DCTERMS = "http://purl.org/dc/terms/"
_NS_CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"


def de_ooxml(z: zipfile.ZipFile) -> dict[str, str]:
    """Metadatos crudos de un OOXML (docx/xlsx/pptx): docProps/core.xml y docProps/app.xml.

    Nunca lanza: devuelve {} ante cualquier falla. Cada parte se lee en su propio try para que un
    core.xml mal formado no impida leer Company de app.xml. Las fechas ISO se dejan tal cual (el
    padre las valida con fecha_iso).
    """
    crudos: dict[str, str] = {}
    try:
        core = _parsear_xml(_leer_parte(z, "docProps/core.xml"))
        if core is not None:
            v = _texto_etiqueta(core, _NS_DC, "title")
            if v:
                crudos["titulo"] = v
            v = _texto_etiqueta(core, _NS_DCTERMS, "created")
            if v:
                crudos["creado"] = v
            v = _texto_etiqueta(core, _NS_DCTERMS, "modified")
            if v:
                crudos["modificado"] = v
            v = _texto_etiqueta(core, _NS_DC, "language")
            if v:
                crudos["idioma"] = v
            v = _texto_etiqueta(core, _NS_DC, "creator")
            if v:
                crudos["autor"] = v
            v = _texto_etiqueta(core, _NS_CP, "lastModifiedBy")
            if v:
                crudos["ultimo_autor"] = v
    except Exception:  # noqa: BLE001 - un lector de metadatos nunca lanza
        pass
    try:
        app = _parsear_xml(_leer_parte(z, "docProps/app.xml"))
        if app is not None:
            # app.xml usa el namespace por defecto de extended-properties; buscamos Company sin ns.
            for hijo in app:
                nombre = hijo.tag.rsplit("}", 1)[-1] if "}" in hijo.tag else hijo.tag
                if nombre == "Company":
                    v = "".join(hijo.itertext())
                    if v:
                        crudos["empresa"] = v
                    break
    except Exception:  # noqa: BLE001 - un lector de metadatos nunca lanza
        pass
    return crudos


# Namespaces OpenDocument.
_NS_ODF_DC = "urn:oasis:names:tc:opendocument:xmlns:dc:1.0"
_NS_ODF_META = "urn:oasis:names:tc:opendocument:xmlns:meta:1.0"


def de_odf(z: zipfile.ZipFile) -> dict[str, str]:
    """Metadatos crudos de un OpenDocument (odt/ods/odp): meta.xml.

    Nunca lanza: devuelve {} ante cualquier falla.
    """
    crudos: dict[str, str] = {}
    try:
        meta = _parsear_xml(_leer_parte(z, "meta.xml"))
        if meta is not None:
            v = _texto_etiqueta(meta, _NS_ODF_DC, "title")
            if v:
                crudos["titulo"] = v
            v = _texto_etiqueta(meta, _NS_ODF_META, "creation-date")
            if v:
                crudos["creado"] = v
            v = _texto_etiqueta(meta, _NS_ODF_DC, "date")
            if v:
                crudos["modificado"] = v
            v = _texto_etiqueta(meta, _NS_ODF_DC, "language")
            if v:
                crudos["idioma"] = v
            v = _texto_etiqueta(meta, _NS_ODF_META, "initial-creator")
            if v:
                crudos["autor"] = v
            v = _texto_etiqueta(meta, _NS_ODF_DC, "creator")
            if v:
                crudos["ultimo_autor"] = v
    except Exception:  # noqa: BLE001 - un lector de metadatos nunca lanza
        return {}
    return crudos


def _titulo_xmp(stream) -> str | None:
    from pdfminer.pdftypes import resolve1

    stream = resolve1(stream)
    if stream is None:
        return None
    longitud = resolve1(stream.get("Length"))
    if longitud is not None and longitud > _LIMITE_PARTE:
        return None
    if len(stream.rawdata or b"") > _LIMITE_PARTE:
        return None
    datos = stream.get_data()
    if len(datos) > _LIMITE_PARTE:
        return None
    raiz = _parsear_xml(datos)
    if raiz is None:
        return None
    ns = {"dc": _NS_DC, "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"}
    return raiz.findtext(".//dc:title/rdf:Alt/rdf:li", namespaces=ns)


def de_pdf(pdf) -> dict[str, str]:
    """Metadatos crudos de un PDF (pdfplumber): info, XMP y Lang del catalogo.

    Nunca lanza: devuelve {} ante cualquier falla. Las fechas PDF (D:...) se convierten con
    fecha_iso porque no son ISO. En pdfminer las claves del catalogo no llevan barra: son
    "Lang" y "Metadata" (no "/Lang").
    """
    from pdfminer.pdftypes import resolve1

    crudos: dict[str, str] = {}
    try:
        info = getattr(pdf, "metadata", None) or {}
        for clave, destino in (("Title", "titulo"), ("Author", "autor"), ("CreationDate", "creado"), ("ModDate", "modificado")):
            v = info.get(clave)
            if isinstance(v, str) and v:
                if destino in ("creado", "modificado"):
                    f = fecha_iso(v)
                    if f is not None:
                        crudos[destino] = f
                else:
                    crudos[destino] = v
    except Exception:  # noqa: BLE001
        pass
    if "titulo" not in crudos:
        try:
            titulo = _titulo_xmp(pdf.doc.catalog.get("Metadata"))
            if titulo:
                crudos["titulo"] = titulo
        except Exception:  # noqa: BLE001
            pass
    try:
        from pdfminer.psparser import PSLiteral

        lang = resolve1(pdf.doc.catalog.get("Lang"))
        if isinstance(lang, PSLiteral):
            lang = lang.name
        if isinstance(lang, bytes):
            lang = lang.decode("utf-8", "replace")
        if isinstance(lang, str) and lang:
            crudos["idioma"] = lang
    except Exception:  # noqa: BLE001
        pass
    return crudos
