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

_PDF_FECHA = re.compile(r"D:(\d{4}(?:\d{2}){0,5})(Z(?:00'00'?)?|[+-]\d{2}'\d{2}'?)?")
_ISO_FECHA = re.compile(
    r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2}:\d{2}(?:\.\d+)?)(Z|[+-]\d{2}:?\d{2})?)?"
)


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


def fecha_iso(valor: str | datetime) -> str | None:
    """Normaliza fechas ISO, PDF y RFC 2822 con desfases de hasta 14 horas."""
    if isinstance(valor, datetime):
        dt = valor
    elif isinstance(valor, str):
        texto = valor.strip()
        if m := _PDF_FECHA.fullmatch(texto):
            cifras, zona = m.groups()
            # El mes y dia por defecto son 01 y la hora es medianoche.
            completa = cifras + "00000101000000"[len(cifras):]
            texto = f"{completa[:4]}-{completa[4:6]}-{completa[6:8]}"
            if len(cifras) > 8 or zona:
                texto += f"T{completa[8:10]}:{completa[10:12]}:{completa[12:]}"
            if zona:
                texto += "Z" if zona.startswith("Z") else zona.replace("'", "")
        elif texto.startswith("D:"):
            return None
        try:
            if m := _ISO_FECHA.fullmatch(texto):
                fecha, hora, zona = m.groups()
                if not hora:
                    return datetime.fromisoformat(fecha).date().isoformat()
                if zona and zona != "Z" and int(zona[-2:]) >= 60:
                    return None
                dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
            else:
                dt = parsedate_to_datetime(texto)
                if dt.tzinfo is None:
                    return dt.date().isoformat()
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
    else:
        return None
    offset = dt.utcoffset()
    if offset is not None and abs(offset.total_seconds()) > 14 * 3600:
        return None
    return dt.isoformat()


# Tope de lectura de cada parte de un documento de oficina (zip): 1 MiB + 1; si se pasa, se ignora.
_LIMITE_PARTE = 1 << 20


def _leer_parte(z: zipfile.ZipFile, nombre: str) -> bytes | None:
    """Lee `nombre` del zip con tope de 1 MiB. Devuelve None si falta, no se lee o supera el
    tope."""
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
    """Texto del primer elemento (en cualquier profundidad) con el nombre dado en el namespace
    `ns`."""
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
_NS_ODF_META = "urn:oasis:names:tc:opendocument:xmlns:meta:1.0"


def de_odf(z: zipfile.ZipFile) -> dict[str, str]:
    """Metadatos crudos de un OpenDocument (odt/ods/odp): meta.xml.

    Nunca lanza: devuelve {} ante cualquier falla.
    """
    crudos: dict[str, str] = {}
    try:
        meta = _parsear_xml(_leer_parte(z, "meta.xml"))
        if meta is not None:
            v = _texto_etiqueta(meta, _NS_DC, "title")
            if v:
                crudos["titulo"] = v
            v = _texto_etiqueta(meta, _NS_ODF_META, "creation-date")
            if v:
                crudos["creado"] = v
            v = _texto_etiqueta(meta, _NS_DC, "date")
            if v:
                crudos["modificado"] = v
            v = _texto_etiqueta(meta, _NS_DC, "language")
            if v:
                crudos["idioma"] = v
            v = _texto_etiqueta(meta, _NS_ODF_META, "initial-creator")
            if v:
                crudos["autor"] = v
            v = _texto_etiqueta(meta, _NS_DC, "creator")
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
    if stream.get("F") is not None:
        return None
    filtro = resolve1(stream.get("Filter"))
    if filtro is None:
        datos = stream.rawdata or b""
    elif getattr(filtro, "name", None) == "FlateDecode":
        import zlib

        lector = zlib.decompressobj()
        try:
            datos = lector.decompress(stream.rawdata or b"", _LIMITE_PARTE + 1)
        except zlib.error:
            return None
        if not lector.eof:
            return None
    else:
        return None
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
        for clave, destino in (("Title", "titulo"), ("Author", "autor"),
                               ("CreationDate", "creado"), ("ModDate", "modificado")):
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
