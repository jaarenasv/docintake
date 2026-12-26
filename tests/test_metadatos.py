"""Pruebas del modulo metadatos y de su integracion en convertir."""

import io
import zipfile
from datetime import datetime
from email.message import EmailMessage

import conversores_prueba as cp
import pytest

from docintake import convertir, registro
from docintake.metadatos import aplicar, fecha_iso
from docintake.tipos import Resultado
from test_msg import _msg


@pytest.fixture(autouse=True)
def registro_limpio():
    guardado = registro.estado()
    yield
    registro.restaurar(guardado)


@pytest.fixture
def registrar_meta(monkeypatch):
    registro.registrar("meta_prueba", cp.meta_prueba, extensiones=[".mp1"])


def test_basicos_por_defecto_sin_datos_personales(registrar_meta):
    r = convertir(b"...", "a.mp1")
    assert r.procedencia.metadatos == {
        "titulo": "Informe final", "creado": "2024-01-02T03:04:05", "idioma": "es-CL"}


def test_completos_y_ninguno(registrar_meta):
    assert convertir(b"...", "a.mp1", metadatos="completos").procedencia.metadatos["autor"] == "Ana"
    assert convertir(b"...", "a.mp1", metadatos="ninguno").procedencia.metadatos is None


def test_modo_invalido(registrar_meta):
    with pytest.raises(ValueError):
        convertir(b"...", "a.mp1", metadatos="todo")


def test_saneado():
    assert aplicar({"titulo": "a" * 10_000_000}, "basicos") == {"titulo": "a" * 300}
    assert aplicar({"titulo": 5, "creado": "", "zz": "x"}, "completos") is None


def test_aplicar_no_dict_es_none():
    assert aplicar(["x"], "completos") is None
    assert aplicar("x", "completos") is None
    assert aplicar(5, "basicos") is None


def test_conversor_metadatos_no_dict_sale_none(registrar_meta):
    registro.registrar("meta_lista", cp.meta_lista, extensiones=[".mp2"])
    r = convertir(b"...", "a.mp2", metadatos="completos")
    assert r.estado == "ok"
    assert r.procedencia.metadatos is None


@pytest.mark.parametrize("entrada,esperado", [
    ("D:20231201120000+03'00'", "2023-12-01T12:00:00+03:00"),
    ("D:20231201120000Z", "2023-12-01T12:00:00+00:00"),
    ("D:20231201120000", "2023-12-01T12:00:00"),
    ("D:20231201", "2023-12-01"),
    ("Tue, 1 Aug 2023 10:00:00 -0400", "2023-08-01T10:00:00-04:00"),
    ("2023-12-01", "2023-12-01"),
    ("2024-01-02T03:04:05", "2024-01-02T03:04:05"),
    ("2024-01-02T03:04:05Z", "2024-01-02T03:04:05+00:00"),
    ("2024-01-02T03:04:05+05:30", "2024-01-02T03:04:05+05:30"),
    ("2024-01-02T03:04:05+0530", "2024-01-02T03:04:05+05:30"),
    ("basura", None),
    ("2023-13-45", None),
    ("2023-02-30", None),
])
def test_fecha_iso(entrada, esperado):
    assert fecha_iso(entrada) == esperado


def test_saneado_unicode_control():
    assert aplicar({"titulo": "a\u202eb"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "a\u200bb"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "a\u2028b"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "\ud800"}, "basicos") is None
    r = aplicar({"titulo": "x"}, "basicos")
    assert r["titulo"].encode("utf-8")
    assert r["titulo"] == "x"


def test_json_ida_y_vuelta_y_json_viejo(registrar_meta):
    r = convertir(b"...", "a.mp1")
    d = r.to_json()
    assert Resultado.from_json(d).procedencia.metadatos == r.procedencia.metadatos
    del d["procedencia"]["metadatos"]
    assert Resultado.from_json(d).procedencia.metadatos is None


def test_aplicar_creado_basura_es_none():
    assert aplicar({"creado": "basura"}, "basicos") is None


def test_aplicar_creado_invalido_descarta_clave():
    assert aplicar({"creado": "2023-13-45", "titulo": "T"}, "basicos") == {"titulo": "T"}


def test_aplicar_modificado_pdf_z():
    assert aplicar({"modificado": "D:20231201120000Z"}, "basicos") == {
        "modificado": "2023-12-01T12:00:00+00:00"}


# --- helpers para documentos sinteticos con metadatos ---


def _doc_odt(cuerpo: str) -> str:
    _NS = (
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
        'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
        'xmlns:xlink="http://www.w3.org/1999/xlink"'
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_NS} office:version="1.3">'
        f"<office:body>{cuerpo}</office:body></office:document-content>"
    )


def _odf_zip(mimetype: str, content_xml: str, meta_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content_xml, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("meta.xml", meta_xml, compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def _odf_documento(
    titulo: str, autor: str, creado: datetime, modificado: str | None = None
) -> bytes:
    iso = creado.strftime("%Y-%m-%dT%H:%M:%S")
    content = _doc_odt("<office:text><text:p>contenido</text:p></office:text>")
    meta = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" office:version="1.3">'
        "<office:meta>"
        f"<dc:title>{titulo}</dc:title>"
        f"<meta:initial-creator>{autor}</meta:initial-creator>"
        f"<dc:creator>{autor}</dc:creator>"
        f"<meta:creation-date>{iso}</meta:creation-date>"
        f"<dc:date>{modificado or iso}</dc:date>"
        "<dc:language>es-CL</dc:language>"
        "</office:meta>"
        "</office:document-meta>"
    )
    return _odf_zip("application/vnd.oasis.opendocument.text", content, meta)


def _pdf_documento(titulo: str, autor: str, creado: datetime) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_title(titulo)
    pdf.set_author(autor)
    pdf.set_creation_date(creado)
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="contenido")
    return bytes(pdf.output())


def _documento(formato: str, titulo: str, autor: str, creado: datetime):
    if formato == "docx":
        from docx import Document

        d = Document()
        d.core_properties.title = titulo
        d.core_properties.author = autor
        d.core_properties.created = creado
        buf = io.BytesIO()
        d.save(buf)
        return buf.getvalue(), "a.docx"
    if formato == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook()
        wb.active.append(["x"])
        wb.properties.title = titulo
        wb.properties.creator = autor
        wb.properties.created = creado
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), "a.xlsx"
    if formato == "pptx":
        from pptx import Presentation

        prs = Presentation()
        prs.core_properties.title = titulo
        prs.core_properties.author = autor
        prs.core_properties.created = creado
        prs.slides.add_slide(prs.slide_layouts[0])
        buf = io.BytesIO()
        prs.save(buf)
        return buf.getvalue(), "a.pptx"
    if formato == "odt":
        return _odf_documento(titulo, autor, creado), "a.odt"
    if formato == "pdf":
        return _pdf_documento(titulo, autor, creado), "a.pdf"
    raise ValueError(formato)


def _eml(asunto: str, de: str) -> bytes:
    m = EmailMessage()
    m["Subject"] = asunto
    m["Date"] = "Fri, 30 Oct 2026 10:00:00 -0300"
    m["From"] = de
    m.set_content("cuerpo")
    return bytes(m)


def _docx_con_core(core_xml: bytes, app_xml: bytes | None = None) -> bytes:
    """Docx valido (con texto) cuyo docProps/core.xml es el XML dado (sin comprimir)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            b'<Default Extension="xml" ContentType="application/xml"/>'
            b'<Default Extension="rels" '
            b'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            b'<Override PartName="/word/document.xml" '
            b'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml'
            b'.document.main+xml"/>'
            b'<Override PartName="/docProps/core.xml" '
            b'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            b"</Types>",
        )
        z.writestr(
            "_rels/.rels",
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId1" '
            b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships'
            b'/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        z.writestr(
            "word/_rels/document.xml.rels",
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Relationships '
            b'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        z.writestr(
            "word/document.xml",
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b"<w:body><w:p><w:r><w:t>contenido</w:t></w:r></w:p></w:body></w:document>",
        )
        z.writestr("docProps/core.xml", core_xml)
        if app_xml is not None:
            z.writestr("docProps/app.xml", app_xml)
    return buf.getvalue()


# --- pruebas de la tarea 2 ---


@pytest.mark.parametrize("formato", ["docx", "xlsx", "pptx", "odt", "pdf"])
def test_titulo_fechas_autor(formato):
    datos, nombre = _documento(
        formato, titulo="Bases tecnicas", autor="Ana Perez", creado=datetime(2024, 5, 6, 7, 8, 9))
    m = convertir(datos, nombre, metadatos="completos").procedencia.metadatos
    assert (m["titulo"] == "Bases tecnicas" and m["autor"] == "Ana Perez"
            and m["creado"].startswith("2024-05-06T07:08:09"))


def test_correo_asunto_fecha_remitente():
    m = convertir(
        _eml(asunto="Cotizacion", de="ana@ejemplo.cl"), "c.eml", metadatos="completos"
    ).procedencia.metadatos
    assert m["titulo"] == "Cotizacion" and m["remitente"] == "ana@ejemplo.cl" and "creado" in m
    assert "remitente" not in convertir(
        _eml(asunto="x", de="a@b.c"), "c.eml").procedencia.metadatos  # modo basicos


def test_msg_asunto_y_remitente(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    m = convertir(
        _msg("Cotizacion", cuerpo="x"), "c.msg", metadatos="completos"
    ).procedencia.metadatos
    assert m["titulo"] == "Cotizacion"


def test_core_xml_hostil_no_rompe():  # Review Focus 4
    r = convertir(_docx_con_core(b"<cp:coreProperties><dc:title>\x01" + b"x" * 5_000_000), "a.docx")
    assert r.estado == "ok" and (
        r.procedencia.metadatos is None or len(r.procedencia.metadatos.get("titulo", "")) <= 300)


def test_markdown_no_cambia_con_el_modo():
    datos, nombre = _documento("docx", titulo="T", autor="A", creado=datetime(2024, 1, 1, 0, 0, 0))
    assert (convertir(datos, nombre, metadatos="ninguno").markdown
            == convertir(datos, nombre, metadatos="completos").markdown)


# --- helpers para pruebas de la corrección 1 ---


def _pdf_con_lang(lang: str) -> tuple[bytes, str]:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_lang(lang)
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="contenido")
    return bytes(pdf.output()), "a.pdf"


def _pdf_sin_titulo_con_xmp(titulo_xmp: str) -> tuple[bytes, str]:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_xmp_metadata(
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<rdf:Description rdf:about=""><dc:title><rdf:Alt><rdf:li xml:lang="x-default">'
        + titulo_xmp +
        "</rdf:li></rdf:Alt></dc:title></rdf:Description></rdf:RDF>"
    )
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="contenido")
    return bytes(pdf.output()), "a.pdf"


def _pdf_hostil(titulo: str, creation_date: str) -> tuple[bytes, str]:
    import re

    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_title(titulo)
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="contenido")
    datos = bytes(pdf.output())
    datos = re.sub(
        rb"/CreationDate \([^)]*\)", b"/CreationDate (" + creation_date.encode() + b")", datos)
    return datos, "a.pdf"


def _odf_hostil(titulo: str, creado: str) -> bytes:
    content = _doc_odt("<office:text><text:p>contenido</text:p></office:text>")
    meta = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" office:version="1.3">'
        "<office:meta>"
        f"<dc:title>{titulo}</dc:title>"
        f"<meta:creation-date>{creado}</meta:creation-date>"
        "</office:meta>"
        "</office:document-meta>"
    )
    return _odf_zip("application/vnd.oasis.opendocument.text", content, meta)


def _eml_hostil(asunto: str, fecha: str) -> bytes:
    # Dos cabeceras cortas en la muestra inicial y asunto ASCII plegado.
    cabecera = f"From: ana@ejemplo.cl\r\nDate: {fecha}\r\nSubject: "
    plegado = "\r\n ".join(asunto[i:i + 900] for i in range(0, len(asunto), 900))
    return (cabecera + plegado + "\r\n\r\ncuerpo").encode("ascii")


# --- pruebas de la corrección 1 ---


def test_pdf_idioma_desde_lang():
    datos, nombre = _pdf_con_lang("es-CL")
    m = convertir(datos, nombre, metadatos="basicos").procedencia.metadatos
    assert m is not None and m["idioma"] == "es-CL"


def test_pdf_titulo_desde_xmp():
    datos, nombre = _pdf_sin_titulo_con_xmp("Titulo XMP")
    m = convertir(datos, nombre, metadatos="completos").procedencia.metadatos
    assert m is not None and m["titulo"] == "Titulo XMP"


def test_pdf_titulo_hostil_2mb():
    datos, nombre = _pdf_hostil("x" * 2_000_000, "basura")
    r = convertir(datos, nombre, metadatos="completos")
    assert r.estado == "ok"
    m = r.procedencia.metadatos
    assert m is not None
    assert 0 < len(m["titulo"]) <= 300
    assert "creado" not in m


def test_odf_titulo_hostil_2mb():
    datos = _odf_hostil("x" * 2_000_000, "basura")
    r = convertir(datos, "a.odt", metadatos="completos")
    assert r.estado == "ok"
    # La parte completa supera el tope de 1 MiB.
    assert r.procedencia.metadatos is None


def test_odf_titulo_hostil_bajo_tope_de_parte():
    datos = _odf_hostil("x" * 200_000, "basura")
    r = convertir(datos, "a.odt", metadatos="completos")
    assert r.estado == "ok"
    m = r.procedencia.metadatos
    assert m is not None and len(m["titulo"]) <= 300
    assert "creado" not in m


def test_eml_asunto_hostil_2mb():
    datos = _eml_hostil("x" * 2_000_000, "basura")
    r = convertir(datos, "c.eml", metadatos="completos")
    assert r.estado == "ok"
    m = r.procedencia.metadatos
    assert m is not None
    assert 0 < len(m["titulo"]) <= 300
    assert "creado" not in m


def test_core_xml_roto_no_pierde_empresa():
    core_xml = b"<cp:coreProperties><dc:title>\x01"
    app_xml = (
        b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
        b'extended-properties"><Company>Mi Empresa</Company></Properties>')
    datos = _docx_con_core(core_xml, app_xml)
    r = convertir(datos, "a.docx", metadatos="completos")
    assert r.estado == "ok"
    m = r.procedencia.metadatos
    assert m is not None
    assert m.get("empresa") == "Mi Empresa"


def test_msg_remitente_ilegible_en_metadatos(monkeypatch):
    from docintake import Limites
    from docintake.formatos import msg

    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    texto = msg._Lector.texto

    def texto_con_fallo(self, id_):
        # Solo falla el lector auxiliar, el del cuerpo lleva el contexto de adjuntos.
        if id_ == 0x0C1A and "omitidos" not in self.ctx:
            raise msg._Tope
        return texto(self, id_)

    monkeypatch.setattr(msg._Lector, "texto", texto_con_fallo)
    datos = _msg("Asunto", cuerpo="contenido", remitente="Ana")
    r = msg.convertir_msg(datos, registro.Contexto(Limites(), extension=".msg"))
    assert r.estado == "ok"
    assert "contenido" in r.tramos[0].texto
    assert r.metadatos == {}


def test_eml_parseo_unico():
    from unittest.mock import patch

    from docintake import Limites
    from docintake.formatos import eml

    datos = _eml_hostil("Asunto", "basura")
    with patch.object(
            eml.email, "message_from_bytes", wraps=eml.email.message_from_bytes) as parsear:
        eml.convertir_eml(datos, registro.Contexto(Limites()))
    assert parsear.call_count == 1


@pytest.mark.parametrize(("longitud", "carga"), [(2**20 + 1, 1), (1, 2**20 + 1)])
def test_pdf_xmp_excesivo_no_se_decodifica(longitud, carga):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from pdfminer.psparser import LIT

    from docintake.metadatos import de_pdf

    stream = Mock(rawdata=b"x" * carga)
    stream.get.return_value = longitud
    doc = SimpleNamespace(catalog={"Metadata": stream, "Lang": LIT("es-CL")})
    pdf = SimpleNamespace(doc=doc, metadata={"CreationDate": "basura", "ModDate": "basura"})
    assert de_pdf(pdf) == {"idioma": "es-CL"}
    stream.get_data.assert_not_called()


def test_libreoffice_dc():
    datos = _odf_documento(
        "Informe", "Autor", datetime(2018, 1, 1), "2019-01-10T09:42:18.326000000")
    assert convertir(datos, "a.odt").procedencia.metadatos == {
        "titulo": "Informe", "idioma": "es-CL", "creado": "2018-01-01T00:00:00",
        "modificado": "2019-01-10T09:42:18.326000",
    }


@pytest.mark.parametrize("entrada, salida", [
    ("2019-01-10T09:42:18.326000000", "2019-01-10T09:42:18.326000"),
    ("2019-01-10T09:42:18.123Z", "2019-01-10T09:42:18.123000+00:00"),
    ("D:20231201120000+03'00", "2023-12-01T12:00:00+03:00"),
    ("D:20231201120000Z00'00'", "2023-12-01T12:00:00+00:00"),
    ("D:2023", "2023-01-01"), ("D:202312", "2023-12-01"), ("D:20231201", "2023-12-01"),
    ("D:2023120112", "2023-12-01T12:00:00"), ("D:202312011230", "2023-12-01T12:30:00"),
    ("D:20231201120000+99'99'", None), ("D:20231201120000-14'01'", None),
    ("2019-01-10T09:42:18+14:01", None),
])
def test_variantes_fecha(entrada, salida):
    assert fecha_iso(entrada) == salida


def test_flate_acotado(monkeypatch):
    import zlib

    from pdfminer.pdftypes import PDFStream
    from pdfminer.psparser import LIT

    from docintake.metadatos import _titulo_xmp

    stream = PDFStream({"Filter": LIT("FlateDecode")}, zlib.compress(b"x" * (2**20 + 1)))
    monkeypatch.setattr(stream, "get_data", lambda: pytest.fail("descompresion sin limite"))
    assert _titulo_xmp(stream) is None


def test_flate_titulo_y_filtros_omitidos():
    import zlib

    from pdfminer.pdftypes import PDFStream
    from pdfminer.psparser import LIT

    from docintake.metadatos import _titulo_xmp

    xml = (b'<dc:title xmlns:dc="http://purl.org/dc/elements/1.1/" '
           b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           b'<rdf:Alt><rdf:li>Informe</rdf:li></rdf:Alt></dc:title>')
    datos = zlib.compress(b"<meta>" + xml + b"</meta>")
    flate = LIT("FlateDecode")
    assert _titulo_xmp(PDFStream({"Filter": flate}, datos)) == "Informe"
    for filtro in ([flate], LIT("LZWDecode")):
        assert _titulo_xmp(PDFStream({"Filter": filtro}, datos)) is None
