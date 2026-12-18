"""DOCX, HTML y CSV con markitdown, siempre desde bytes (`convert_stream`).

`enable_plugins=False`, sin `llm_client`, sin rutas ni URL: markitdown no abre red. `markitdown`
se importa dentro del conversor (es pesado) para no encarecer `import docintake` en el
padre; solo el hijo lo carga.
"""

from __future__ import annotations

import base64
import csv
import io
import re
import zipfile
from dataclasses import replace

from docintake.formatos import docx_partes, incrustadas
from docintake.metadatos import de_ooxml
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo
from docintake.zipguard import revisar_zip

_SEPARADORES = (",", ";", "\t", "|")
_MIN_ALNUM = 20
_IMAGEN_DATOS = re.compile(r"!\[(?:[^\]\n]|\](?!\())*\]\(\s*data:([^)]*)\)", re.IGNORECASE)
_IMAGEN_MD = re.compile(r"!\[[^\]]*\]\([^)]*\)")

_EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".emf", ".wmf", ".svg", ".webp")


def _crear(extension: str):
    """MarkItDown con UN solo conversor: sin ZipConverter ni el resto, para que no haya
    caida a otro conversor que se salte la guarda de zip y los topes."""
    from markitdown import MarkItDown
    from markitdown.converters import CsvConverter, DocxConverter, HtmlConverter

    clase = {".docx": DocxConverter, ".html": HtmlConverter, ".csv": CsvConverter}[extension]
    md = MarkItDown(enable_builtins=False, enable_plugins=False)
    md.register_converter(clase())
    return md


def _a_markdown(datos: bytes, extension: str, charset: str | None = None) -> str:
    from markitdown import StreamInfo

    md = _crear(extension)
    info = StreamInfo(extension=extension, charset=charset)
    return md.convert_stream(io.BytesIO(datos), stream_info=info, keep_data_uris=extension != ".csv").markdown


def _una_seccion(texto: str, estado="ok", avisos: list[str] | None = None, metadatos: dict | None = None) -> Conversion:
    return Conversion(estado=estado, tramos=[Tramo("seccion:1", texto)], avisos=avisos or [], paginas=None, hojas=None, metadatos=metadatos)


def _decodificar_imagen(uri: str, tope: int) -> bytes:
    maximo = 4 * ((tope + 2) // 3)
    coma = uri.find(",", 0, 32)
    if coma < 0 or len(uri) - coma - 1 > maximo + 128:
        return b""
    if uri[:coma].lower() not in {
        "image/png;base64", "image/jpeg;base64", "image/jpg;base64", "image/gif;base64",
        "image/bmp;base64", "image/webp;base64", "image/tiff;base64",
    }:
        return b""
    carga = "".join(uri[coma + 1:].partition(' "')[0].split())
    if len(carga) > maximo:
        return b""
    try:
        datos = base64.b64decode(carga, validate=True)
    except ValueError:
        return b""
    return datos if len(datos) <= tope else b""


def _con_imagenes(md: str, contexto: Contexto, embebidas: int = 0, metadatos: dict | None = None) -> Conversion:
    marcador = "\0imagen\0"
    while marcador in md:
        marcador += "\0"
    imagenes: list[bytes] = []

    def capturar(m: re.Match[str]) -> str:
        if len(imagenes) < contexto.limites.imagenes_ocr:
            imagenes.append(_decodificar_imagen(m[1], contexto.limites.archivo_bytes))
        return marcador

    md, n = _IMAGEN_DATOS.subn(capturar, md)
    total = max(n, embebidas)
    cuerpo = _IMAGEN_MD.sub("", md.replace(marcador, ""))
    if not total and _IMAGEN_MD.search(md) and sum(c.isalnum() for c in cuerpo) < _MIN_ALNUM:
        return Conversion(estado="requiere_ocr", tramos=[], metadatos=metadatos)
    lectura = incrustadas.leer(imagenes, contexto)
    estado, avisos = incrustadas.avisos_y_estado(lectura, total, cuerpo)
    if estado == "requiere_ocr":
        return Conversion(estado=estado, tramos=[], avisos=avisos, metadatos=metadatos)
    return _una_seccion(incrustadas.reemplazar(md, marcador, lectura.textos), estado, avisos, metadatos)


def convertir_docx(datos: bytes, contexto: Contexto) -> Conversion:
    aviso = revisar_zip(datos, contexto.limites.zip_bytes)
    if aviso is not None:
        estado = "rechazado" if aviso == "zip_grande" else "no_soportado"
        return Conversion(estado=estado, tramos=[], avisos=[aviso], paginas=None, hojas=None)
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        medios = sum(
            1 for e in z.namelist()
            if e.startswith("word/media/") and e.lower().endswith(_EXT_IMAGEN)
        )  # fmt: skip
        crudos = de_ooxml(z)
        zip_bytes = contexto.limites.zip_bytes
        encabezado, pie = docx_partes.encabezados_y_pies(z, zip_bytes)
        try:
            cuerpo, notas, comentarios, cambios, omitida = docx_partes.preparar(
                z, zip_bytes, contexto._extra.get("metadatos") == "completos"
            )
        except Exception:
            return Conversion(estado="no_soportado", tramos=[], avisos=["docx_ilegible"], metadatos=crudos)
    try:
        md = _a_markdown(cuerpo, ".docx")
    except Exception:
        return Conversion(estado="no_soportado", tramos=[], avisos=["docx_ilegible"], metadatos=crudos)
    resultado = _con_imagenes(md, contexto, medios, crudos)
    avisos = resultado.avisos.copy()
    if cambios:
        avisos.append("cambios_sin_aceptar")
    if omitida:
        avisos.append("parte_ilegible")
    tramos = []
    if encabezado:
        tramos.append(Tramo("encabezado", encabezado))
    if resultado.tramos:
        tramos.extend(docx_partes.secciones(resultado.tramos[0].texto))
    if notas:
        tramos.append(Tramo("notas", "Notas:\n\n" + "\n".join(notas)))
    if comentarios:
        tramos.append(Tramo("comentarios", "Comentarios:\n\n" + "\n".join(comentarios)))
    if pie:
        tramos.append(Tramo("pie", pie))
    estado = "parcial" if omitida and resultado.estado == "ok" else resultado.estado
    return replace(resultado, estado=estado, tramos=tramos, avisos=avisos)


def convertir_html(datos: bytes, contexto: Contexto) -> Conversion:
    return _con_imagenes(_a_markdown(datos, ".html"), contexto)


def _decodificar(datos: bytes) -> str:
    try:
        return datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        return datos.decode("cp1252", errors="replace")


def convertir_csv(datos: bytes, contexto: Contexto) -> Conversion:
    # El convertidor de markitdown solo entiende coma y adivina el charset: decodificamos
    # nosotros y le entregamos CSV con coma en UTF-8.
    texto = _decodificar(datos)
    muestra = texto[: 64 * 1024]
    sep = max(_SEPARADORES, key=muestra.count)
    filas = list(csv.reader(io.StringIO(texto), delimiter=sep))
    # El tope de filas de hoja (spec 3) aplica tambien al CSV: encabezado + filas_hoja datos.
    truncado = len(filas) > contexto.limites.filas_hoja + 1
    filas = filas[: contexto.limites.filas_hoja + 1]
    salida = io.StringIO()
    csv.writer(salida, lineterminator="\n").writerows(filas)
    md = _a_markdown(salida.getvalue().encode("utf-8"), ".csv", "utf-8")
    if truncado:
        return _una_seccion(md, "parcial", ["filas_truncadas:csv"])
    return _una_seccion(md)


registrar("docx", convertir_docx)
registrar("html", convertir_html)
registrar("csv", convertir_csv)
