"""Deteccion del tipo de documento por contenido (firma), nunca por extension."""

from __future__ import annotations

import codecs
import csv
import io
import re
import zipfile

from docintake import registro

_IMAGEN = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
_OLE = b"\xd0\xcf\x11\xe0"
# Nombres de los streams de un .msg (UTF-16 dentro del directorio del contenedor).
_MARCAS_MSG = tuple(n.encode("utf-16-le") for n in ("__substg1.0_", "__properties_version1.0"))
_CABECERA = re.compile(rb"^[A-Za-z][A-Za-z0-9-]*:[ \t]")
_CABECERAS_CORREO = {
    b"from", b"to", b"subject", b"date", b"received", b"mime-version", b"message-id",
}  # fmt: skip
_SEPARADORES = (",", ";", "\t", "|")
_MUESTRA = 64 * 1024

COMPRIMIDOS = frozenset({"zip", "rar", "7z", "tar", "gz", "bz2"})
_GZ = b"\x1f\x8b"


def detectar_tipo(datos: bytes, extension: str = "") -> str:
    """Devuelve el tipo detectado del documento; nunca lanza.

    Tipos: pdf|docx|xlsx|pptx|odt|ods|odp|eml|html|csv|rtf|texto|json|xml|imagen|msg|ole|zip|
    rar|7z|tar|gz|bz2|zip_volumenes|desconocido. Un documento mutado o raro es `desconocido`.

    Orden de deteccion:
    1. Firmas registradas (la mas larga primero) con ``datos.startswith``.
    2. Deteccion interna actual (PDF, ZIP/OOXML, OLE, imagenes, texto).
    3. Extensiones registradas para zip generico o antes del respaldo de texto.
    4. Respaldo de texto, incluido CSV con extension .md, .json o .xml.
    """
    try:
        return _detectar(datos, extension)
    except Exception:  # noqa: BLE001 - el padre llama esto fuera de cualquier try
        return "desconocido"


def _detectar(datos: bytes, extension: str) -> str:
    return _detectar_con(datos, extension, registro._FIRMAS, registro._EXTENSIONES_REGISTRADAS)


def _detectar_con(
    datos: bytes, extension: str, firmas: dict[bytes, str], extensiones: dict[str, str]
) -> str:
    """`_detectar` con tablas de registro explicitas: el hijo aislado recibe las del padre."""
    # 1) firmas registradas: la mas larga primero
    for firma in sorted(firmas.keys(), key=len, reverse=True):
        if datos.startswith(firma):
            return firmas[firma]

    # 2) deteccion interna
    tipo = _detectar_interno(datos)
    extension = extension.lower()
    respaldo = tipo == "csv" and extension in (".md", ".json", ".xml")
    # Una extension registrada gana al zip generico (.epub) y al respaldo de texto.
    if extension in extensiones and (tipo in ("desconocido", "zip") or respaldo):
        return extensiones[extension]
    if respaldo or (tipo == "desconocido" and not datos.startswith(b"PK")):
        return _tipo_texto(datos, extension)
    return tipo


def _detectar_interno(datos: bytes) -> str:
    if datos[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
        return "pdf"
    if datos.startswith(_OLE):
        return "msg" if any(m in datos for m in _MARCAS_MSG) else "ole"
    if datos.startswith(_IMAGEN):
        return "imagen"
    if datos.startswith(b"Rar!\x1a\x07\x00") or datos.startswith(b"Rar!\x1a\x07\x01\x00"):
        return "rar"
    if datos.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if datos.startswith(b"PK"):
        return _tipo_zip(datos)
    # Antes del respaldo de texto: la cabecera de un tar empieza por un nombre imprimible.
    if datos.startswith(_GZ):
        return "gz"
    if _es_bz2(datos):
        return "bz2"
    if _es_tar(datos):
        return "tar"
    if datos[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{\\rtf"):
        return "rtf"
    texto = _decodificar(datos[:_MUESTRA])
    if texto is None or not texto.strip():
        return "desconocido"
    if _es_correo(texto):
        return "eml"
    if _es_html(texto):
        return "html"
    if _es_csv(texto, cortado=len(datos) > _MUESTRA):
        return "csv"
    return "desconocido"


def _tipo_texto(datos: bytes, extension: str) -> str:
    """texto|json|xml si los bytes decodifican como texto; si no, `desconocido`."""
    if datos.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            muestra = codecs.getincrementaldecoder("utf-16")().decode(datos[:_MUESTRA])
        except UnicodeDecodeError:
            return "desconocido"
        if "\x00" in muestra:
            return "desconocido"
    else:
        muestra = _decodificar(datos[:_MUESTRA])
    if muestra is None:
        return "desconocido"
    extension = extension.lower()
    if extension == ".json":
        return "json"
    if extension == ".xml":
        return "xml"
    inicio = muestra.lstrip("﻿ \t\r\n")
    if extension == "":
        if inicio[:1] in ("{", "["):
            return "json"
        if inicio.startswith("<?xml"):
            return "xml"
    if extension in (".txt", ".md", ".log", ""):
        return "texto"
    return "desconocido"


def _tipo_zip(datos: bytes) -> str:
    if datos.startswith(b"PK\x07\x08"):
        return "zip_volumenes"
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            nombres = z.namelist()
    except (zipfile.BadZipFile, OSError):
        return "desconocido"
    odf = _tipo_odf(datos)
    if odf is not None:
        return odf
    for prefijo, tipo in (("word/", "docx"), ("xl/", "xlsx"), ("ppt/", "pptx")):
        if any(n.startswith(prefijo) for n in nombres):
            return tipo
    return "zip"


_MIME_ODF = {
    b"application/vnd.oasis.opendocument.text": "odt",
    b"application/vnd.oasis.opendocument.spreadsheet": "ods",
    b"application/vnd.oasis.opendocument.presentation": "odp",
}


def _tipo_odf(datos: bytes) -> str | None:
    """odt|ods|odp si el zip trae una entrada `mimetype` (<= 100 bytes) de OpenDocument."""
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            info = z.getinfo("mimetype")
            if info.file_size > 100:
                return None
            with z.open(info) as f:
                return _MIME_ODF.get(f.read(101).strip())
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
        return None


def _decodificar(muestra: bytes) -> str | None:
    if b"\x00" in muestra:
        return None
    try:
        # Incremental: una muestra cortada en mitad de un caracter multibyte no es un fallo.
        return codecs.getincrementaldecoder("utf-8-sig")().decode(muestra, final=False)
    except UnicodeDecodeError:
        pass
    try:
        return muestra.decode("cp1252")
    except UnicodeDecodeError:
        return None


def _es_html(texto: str) -> bool:
    # Solo si el documento EMPIEZA como html; "<html" en medio de otro texto no cuenta.
    inicio = texto.lstrip()[:32].lower()
    return inicio.startswith(("<!doctype html", "<html"))


def _es_correo(texto: str) -> bool:
    cabeceras: set[bytes] = set()
    for linea in texto.splitlines():
        if not linea.strip():
            break
        if linea[0] in " \t":  # continuacion de una cabecera
            continue
        bruta = linea.encode("utf-8", "replace")
        if not _CABECERA.match(bruta) and not bruta.rstrip().endswith(b":"):
            return False
        cabeceras.add(bruta.split(b":", 1)[0].strip().lower())
    return bool(cabeceras & _CABECERAS_CORREO) and len(cabeceras) >= 2


def _es_csv(texto: str, *, cortado: bool = False) -> bool:
    lineas = texto.splitlines(keepends=True)
    if cortado and lineas:
        lineas = lineas[:-1]  # la ultima linea puede estar cortada por la muestra
    for sep in _SEPARADORES:
        try:
            filas = [f for f in csv.reader(lineas, delimiter=sep) if f][:50]
        except csv.Error:
            continue
        if len(filas) < 2:
            continue
        campos = {len(f) for f in filas}
        if len(campos) != 1 or campos.pop() < 2:
            continue
        # Prosa ("Hola, mundo"): coma o punto y coma seguidos de espacio en todas las filas.
        if sep in ",;" and all(c.startswith(" ") for f in filas for c in f[1:]):
            continue
        return True
    return False


def _es_bz2(datos: bytes) -> bool:
    return datos.startswith(b"BZh") and datos[3:4] in (
        b"1", b"2", b"3", b"4", b"5", b"6", b"7", b"8", b"9")


def _es_tar(datos: bytes) -> bool:
    """Tar con `ustar` en el byte 257 y la suma de control de la cabecera valida (como `tarfile`,
    con o sin signo): un texto que casualmente tiene `ustar` ahi no es un tar."""
    if len(datos) < 512 or datos[257:262] != b"ustar":
        return False
    try:
        esperado = int(datos[148:156].split(b"\x00")[0].strip() or b"x", 8)
    except ValueError:
        return False
    cabecera = datos[:148] + b" " * 8 + datos[156:512]
    return esperado in (sum(cabecera), sum(b - 256 if b > 127 else b for b in cabecera))


def es_comprimido_por_firma(cabecera: bytes) -> bool:
    """True si la cabecera (primeros 512 bytes) corresponde a un comprimido conocido."""
    if cabecera.startswith(_GZ) or _es_bz2(cabecera) or _es_tar(cabecera):
        return True
    if cabecera.startswith(b"Rar!\x1a\x07\x00") or cabecera.startswith(b"Rar!\x1a\x07\x01\x00"):
        return True
    if cabecera.startswith(b"7z\xbc\xaf\x27\x1c"):
        return True
    if (cabecera.startswith(b"PK\x03\x04") or cabecera.startswith(b"PK\x05\x06")
            or cabecera.startswith(b"PK\x07\x08")):
        return True
    return False
