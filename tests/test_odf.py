import io
import zipfile

from docintake import Limites, convertir
from docintake.carpeta import convertir_carpeta

ODT = "application/vnd.oasis.opendocument.text"
ODS = "application/vnd.oasis.opendocument.spreadsheet"
ODP = "application/vnd.oasis.opendocument.presentation"

_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink"'
)


def _doc(cuerpo: str) -> str:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {_NS} office:version="1.3">'
        f"<office:body>{cuerpo}</office:body></office:document-content>"
    )


def _odf(mimetype: str, content_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content_xml, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


CONTENIDO_ODT = _doc(
    "<office:text>"
    '<text:h text:outline-level="1">Alcance</text:h>'
    "<text:p>Texto con<text:s text:c=\"2\"/>espacios y una nota"
    '<text:note text:note-class="footnote"><text:note-citation>1</text:note-citation>'
    "<text:note-body><text:p>Texto de la nota</text:p></text:note-body></text:note>.</text:p>"
    "<text:list><text:list-item><text:p>uno</text:p></text:list-item>"
    "<text:list-item><text:p>dos</text:p></text:list-item></text:list>"
    "<table:table table:name=\"T\">"
    "<table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>"
    "<table:table-cell><text:p>B</text:p></table:table-cell></table:table-row>"
    "<table:table-row><table:table-cell><text:p>1</text:p></table:table-cell>"
    "<table:table-cell><text:p>2</text:p></table:table-cell></table:table-row>"
    "</table:table></office:text>"
)

DOS_SECCIONES = _doc(
    "<office:text><text:p>Preambulo</text:p>"
    '<text:h text:outline-level="1">Uno</text:h><text:p>a</text:p>'
    '<text:h text:outline-level="2">Dos</text:h><text:p>b</text:p>'
    '<text:h text:outline-level="3">Tres</text:h><text:p>c</text:p></office:text>'
)

SOLO_IMAGEN = _doc(
    '<office:text><text:p><draw:frame><draw:image xlink:href="Pictures/a.png"/></draw:frame></text:p></office:text>'
)

HOJA_CON_REPETIDAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    "<table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>"
    "<table:table-cell><text:p>b</text:p></table:table-cell>"
    "<table:table-cell><text:p>c</text:p></table:table-cell></table:table-row>"
    '<table:table-row><table:table-cell table:number-columns-repeated="3"><text:p>x</text:p></table:table-cell>'
    "</table:table-row></table:table></office:spreadsheet>"
)

MILLON_DE_FILAS_VACIAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    "<table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>"
    '<table:table-cell table:number-columns-repeated="1048576"/></table:table-row>'
    '<table:table-row table:number-rows-repeated="1048576"><table:table-cell table:number-columns-repeated="16384"/>'
    "</table:table-row>"
    '<table:table-row table:number-rows-repeated="1048576"><table:table-cell table:number-columns-repeated="16384"/>'
    "</table:table-row></table:table></office:spreadsheet>"
)

CINCO_FILAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    + "".join(
        f"<table:table-row><table:table-cell><text:p>f{i}</text:p></table:table-cell></table:table-row>"
        for i in range(5)
    )
    + "</table:table></office:spreadsheet>"
)

DOS_DIAPOSITIVAS = _doc(
    "<office:presentation>"
    '<draw:page draw:name="p1"><draw:frame presentation:class="title"><draw:text-box>'
    "<text:p>Titulo uno</text:p></draw:text-box></draw:frame>"
    "<presentation:notes><draw:frame><draw:text-box><text:p>Nota uno</text:p></draw:text-box></draw:frame>"
    "</presentation:notes></draw:page>"
    '<draw:page draw:name="p2"><draw:frame><draw:text-box><text:p>Titulo dos</text:p></draw:text-box></draw:frame>'
    "</draw:page></office:presentation>"
)


def test_odt_titulos_parrafos_listas_tabla_y_notas():
    r = convertir(_odf(ODT, CONTENIDO_ODT), "a.odt")
    assert r.estado == "ok" and r.procedencia.tipo == "odt"
    assert "# Alcance" in r.markdown and "- uno" in r.markdown and "| A | B |" in r.markdown
    assert "Notas:" in r.markdown and "[1]" in r.markdown
    assert "Texto con  espacios" in r.markdown


def test_odt_un_bloque_por_titulo_1_o_2():
    r = convertir(_odf(ODT, DOS_SECCIONES), "a.odt")
    assert [b.ref for b in r.bloques] == ["seccion:1", "seccion:2", "seccion:3"]


def test_odt_imagen_sin_texto_requiere_ocr():
    assert convertir(_odf(ODT, SOLO_IMAGEN), "a.odt").estado == "requiere_ocr"


def test_ods_hojas_y_celdas_repetidas():
    r = convertir(_odf(ODS, HOJA_CON_REPETIDAS), "a.ods")
    assert r.procedencia.tipo == "ods" and [b.ref for b in r.bloques] == ["hoja:Precios"]
    assert "| x | x | x |" in r.markdown


def test_ods_vacias_repetidas_por_millones_no_se_materializan():
    r = convertir(_odf(ODS, MILLON_DE_FILAS_VACIAS), "a.ods")
    assert r.estado == "ok" and r.markdown.count("\n|") < 10


def test_ods_tope_de_filas():
    r = convertir(_odf(ODS, CINCO_FILAS), "a.ods", limites=Limites(filas_hoja=2))
    assert r.estado == "parcial" and "filas_truncadas:Precios" in r.avisos


def test_odp_diapositivas_y_notas():
    r = convertir(_odf(ODP, DOS_DIAPOSITIVAS), "a.odp")
    assert [b.ref for b in r.bloques] == ["seccion:1", "seccion:2"] and "Notas:" in r.markdown


def test_odt_ya_no_se_expande_como_zip(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.odt").write_bytes(_odf(ODT, CONTENIDO_ODT))
    m = convertir_carpeta(o, d)
    assert m["archivos"]["a.odt"]["estado"] == "ok"
    assert not any(k.startswith("a.odt/") for k in m["archivos"])


# --- extras: seguridad y documentos danados ---



def test_ods_columnas_repetidas_no_vacias_se_truncan():
    xml = _doc(
        '<office:spreadsheet><table:table table:name="H"><table:table-row>'
        '<table:table-cell table:number-columns-repeated="5000"><text:p>x</text:p></table:table-cell>'
        "</table:table-row></table:table></office:spreadsheet>"
    )
    r = convertir(_odf(ODS, xml), "a.ods")
    assert r.estado == "parcial" and "columnas_truncadas:H" in r.avisos


def test_odf_entidades_xml_se_rechazan():
    xml = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "bomba">]>'
        + _doc("<office:text><text:p>&a;</text:p></office:text>").split("?>", 1)[1]
    )
    r = convertir(_odf(ODT, xml), "a.odt")
    assert r.estado == "no_soportado" and "xml_invalido" in r.avisos


def test_odf_xml_roto_y_sin_content():
    assert "xml_invalido" in convertir(_odf(ODT, "<a><b>"), "a.odt").avisos
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), ODT, compress_type=zipfile.ZIP_STORED)
    r = convertir(buf.getvalue(), "a.odt")
    assert r.estado == "no_soportado" and "sin_content_xml" in r.avisos


def test_ods_millon_de_filas_vacias_antes_de_contenido_se_trunca():
    xml = MILLON_DE_FILAS_VACIAS.replace(
        "</table:table></office:spreadsheet>",
        "<table:table-row><table:table-cell><text:p>z</text:p></table:table-cell></table:table-row>"
        "</table:table></office:spreadsheet>",
    )
    r = convertir(_odf(ODS, xml), "a.ods")
    assert r.estado == "parcial" and "filas_truncadas:Precios" in r.avisos
    assert r.markdown.count("\n|") < 10
