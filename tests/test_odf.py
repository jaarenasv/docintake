import io
import zipfile

import pytest
from ocr_falso import textos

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
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {_NS} office:version="1.3">'
        f"<office:body>{cuerpo}</office:body></office:document-content>"
    )


def _odf(mimetype: str, content_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content_xml, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _png_pequeno() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _odt_con_imagen(href: str, datos: bytes | None) -> bytes:
    content = _doc(
        '<office:text><text:p>Detalle del informe de obra <draw:frame>'
        f'<draw:image xlink:href="{href}"/></draw:frame></text:p></office:text>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), ODT, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        if datos is not None:
            z.writestr(href, datos)
    return buf.getvalue()


CONTENIDO_ODT = _doc(
    "<office:text>"
    '<text:h text:outline-level="1">Alcance</text:h>'
    '<text:p>Texto con<text:s text:c="2"/>espacios y una nota'
    '<text:note text:note-class="footnote"><text:note-citation>1</text:note-citation>'
    "<text:note-body><text:p>Texto de la nota</text:p></text:note-body></text:note>.</text:p>"
    "<text:list><text:list-item><text:p>uno</text:p></text:list-item>"
    "<text:list-item><text:p>dos</text:p></text:list-item></text:list>"
    '<table:table table:name="T">'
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
    '<office:text><text:p><draw:frame><draw:image xlink:href="Pictures/a.png"/>'
    '</draw:frame></text:p></office:text>'
)

HOJA_CON_REPETIDAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    "<table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>"
    "<table:table-cell><text:p>b</text:p></table:table-cell>"
    "<table:table-cell><text:p>c</text:p></table:table-cell></table:table-row>"
    '<table:table-row><table:table-cell table:number-columns-repeated="3"><text:p>x</text:p>'
    "</table:table-cell>"
    "</table:table-row></table:table></office:spreadsheet>"
)

MILLON_DE_FILAS_VACIAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    "<table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>"
    '<table:table-cell table:number-columns-repeated="1048576"/></table:table-row>'
    '<table:table-row table:number-rows-repeated="1048576">'
    '<table:table-cell table:number-columns-repeated="16384"/>'
    "</table:table-row>"
    '<table:table-row table:number-rows-repeated="1048576">'
    '<table:table-cell table:number-columns-repeated="16384"/>'
    "</table:table-row></table:table></office:spreadsheet>"
)

CINCO_FILAS = _doc(
    '<office:spreadsheet><table:table table:name="Precios">'
    + "".join(
        f"<table:table-row><table:table-cell><text:p>f{i}</text:p></table:table-cell>"
        "</table:table-row>"
        for i in range(5)
    )
    + "</table:table></office:spreadsheet>"
)

DOS_DIAPOSITIVAS = _doc(
    "<office:presentation>"
    '<draw:page draw:name="p1"><draw:frame presentation:class="title"><draw:text-box>'
    "<text:p>Titulo uno</text:p></draw:text-box></draw:frame>"
    "<presentation:notes><draw:frame><draw:text-box><text:p>Nota uno</text:p></draw:text-box>"
    "</draw:frame>"
    "</presentation:notes></draw:page>"
    '<draw:page draw:name="p2"><draw:frame><draw:text-box><text:p>Titulo dos</text:p>'
    "</draw:text-box></draw:frame>"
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
        '<table:table-cell table:number-columns-repeated="5000"><text:p>x</text:p>'
        "</table:table-cell>"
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


def _corromper_content(datos: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        info = z.getinfo("content.xml")
        ini = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    b = bytearray(datos)
    b[ini : ini + 8] = b"\xff" * 8
    return bytes(b)


def test_odf_deflate_corrupto_no_lanza():
    for mime, nombre in ((ODT, "a.odt"), (ODS, "a.ods"), (ODP, "a.odp")):
        r = convertir(_corromper_content(_odf(mime, CONTENIDO_ODT)), nombre)
        assert r.estado == "no_soportado" and "xml_invalido" in r.avisos


def _anidado(profundidad: int) -> str:
    # atributos distintos por nivel: el zip no comprime 100:1 (si no, zipguard lo rechaza antes)
    abre = "".join(f'<text:span text:style-name="s{i}">' for i in range(profundidad))
    return abre + "x" + "</text:span>" * profundidad


def test_odf_anidamiento_profundo_no_lanza():
    n = 20_000
    casos = (
        (ODT, "a.odt", _doc(f"<office:text><text:p>{_anidado(n)}</text:p></office:text>")),
        (
            ODS,
            "a.ods",
            _doc(
                '<office:spreadsheet><table:table table:name="H"><table:table-row>'
                "<table:table-cell>"
                f"<text:p>{_anidado(n)}</text:p></table:table-cell></table:table-row>"
                "</table:table></office:spreadsheet>"
            ),
        ),
        (
            ODP,
            "a.odp",
            _doc(
                f"<office:presentation><draw:page><text:p>{_anidado(n)}</text:p></draw:page>"
                "</office:presentation>"
            ),
        ),
    )
    for mime, nombre, xml in casos:
        r = convertir(_odf(mime, xml), nombre)
        assert r.estado == "no_soportado" and "xml_invalido" in r.avisos, nombre


def _hoja_larga(nombre: str, texto: str, cols: int, filas: int) -> str:
    return (
        f'<table:table table:name="{nombre}"><table:table-row table:number-rows-repeated="{filas}">'
        f'<table:table-cell table:number-columns-repeated="{cols}"><text:p>{texto}</text:p>'
        "</table:table-cell>"
        "</table:table-row></table:table>"
    )


def test_ods_celda_larga_repetida_no_amplifica_sin_limite():
    texto = "y" * 2000
    xml = _doc(
        "<office:spreadsheet>"
        + "".join(_hoja_larga(f"H{i}", texto, 1000, 20000) for i in range(3))
        + "</office:spreadsheet>"
    )
    assert len(xml) < 10_000
    r = convertir(_odf(ODS, xml), "a.ods")
    assert r.estado == "parcial"
    assert any(a.startswith(("filas_truncadas:", "columnas_truncadas:")) for a in r.avisos)
    assert len(r.markdown) < 40 * 2**20


def test_ods_presupuesto_de_documento_con_varias_hojas(monkeypatch):
    from types import SimpleNamespace

    from docintake.formatos import odf

    monkeypatch.setattr(odf, "_PRESUPUESTO", 200_000)
    xml = _doc(
        "<office:spreadsheet>"
        + "".join(_hoja_larga(f"H{i}", "z" * 100, 50, 500) for i in range(5))
        + "</office:spreadsheet>"
    )
    c = odf.convertir_ods(_odf(ODS, xml), SimpleNamespace(limites=Limites()))
    assert c.estado == "parcial"
    assert sum(len(t.texto) for t in c.tramos) < 400_000


def test_odt_ignora_cambios_registrados_borrados():
    xml = _doc(
        "<office:text><text:tracked-changes><text:changed-region><text:deletion>"
        "<office:change-info/>"
        "<text:p>Texto secreto borrado</text:p></text:deletion></text:changed-region>"
        "</text:tracked-changes>"
        "<text:p>Texto vigente del documento final</text:p></office:text>"
    )
    r = convertir(_odf(ODT, xml), "a.odt")
    assert "vigente" in r.markdown and "secreto" not in r.markdown


def test_odp_notas_al_pie_se_emiten():
    xml = _doc(
        "<office:presentation><draw:page><draw:frame><draw:text-box><text:p>Hola<text:note>"
        "<text:note-citation>1"
        "</text:note-citation><text:note-body><text:p>Pie de la diapositiva</text:p>"
        "</text:note-body></text:note>"
        "</text:p></draw:text-box></draw:frame></draw:page></office:presentation>"
    )
    r = convertir(_odf(ODP, xml), "a.odp")
    assert "[1]" in r.markdown and "Pie de la diapositiva" in r.markdown


def test_ods_relleno_de_celdas_vacias_se_cobra_al_presupuesto(monkeypatch):
    from types import SimpleNamespace

    from docintake.formatos import odf

    fila = (
        '<table:table-row><table:table-cell table:number-columns-repeated="999"/>'
        "<table:table-cell><text:p>x</text:p></table:table-cell></table:table-row>"
    )
    hojas = "".join(f'<table:table table:name="H{i}">{fila * 300}</table:table>' for i in range(5))
    xml = _doc(f"<office:spreadsheet>{hojas}</office:spreadsheet>")
    monkeypatch.setattr(odf, "_PRESUPUESTO", 100_000)
    c = odf.convertir_ods(_odf(ODS, xml), SimpleNamespace(limites=Limites()))
    assert c.estado == "parcial"
    assert any(a.startswith(("filas_truncadas:", "columnas_truncadas:")) for a in c.avisos)
    # Cota derivada del presupuesto: lo materializado nunca supera un pequeno multiplo de el.
    assert sum(len(t.texto) for t in c.tramos) < 2 * 100_000


def test_ods_filas_estrechas_con_una_ancha_se_cobran_al_ancho_final(monkeypatch):
    from types import SimpleNamespace

    from docintake.formatos import odf

    ancha = (
        '<table:table-row><table:table-cell table:number-columns-repeated="900"><text:p>w</text:p>'
        "</table:table-cell></table:table-row>")
    estrecha = (
        "<table:table-row><table:table-cell><text:p>n</text:p></table:table-cell></table:table-row>"
    )
    hojas = "".join(
        f'<table:table table:name="H{i}">{ancha}{estrecha * 1500}</table:table>' for i in range(4)
    )
    xml = _doc(f"<office:spreadsheet>{hojas}</office:spreadsheet>")
    monkeypatch.setattr(odf, "_PRESUPUESTO", 150_000)
    c = odf.convertir_ods(_odf(ODS, xml), SimpleNamespace(limites=Limites()))
    assert c.estado == "parcial" and any(a.startswith("filas_truncadas:") for a in c.avisos)
    assert sum(len(t.texto) for t in c.tramos) < 2 * 150_000


def test_odt_imagen_leida(falsos, monkeypatch):
    textos(monkeypatch, p1="Detalle de armadura viga V-12 estribos")
    r = convertir(_odt_con_imagen("Pictures/a.png", _png_pequeno()), "a.odt")
    assert "> [imagen 1] Detalle de armadura viga V-12 estribos" in r.markdown


@pytest.mark.parametrize("href", [
    "../../secreto.png", "%2e%2e/x", "http://x/a.png", "/x.png", r"C:\x.png", "C:/x.png",
])
def test_odt_href_fuera_del_paquete_no_se_lee(href):
    from unittest.mock import Mock

    from docintake.formatos import odf

    paquete = Mock()
    assert odf._leer_imagen(paquete, href) == b""
    paquete.read.assert_not_called()
    r = convertir(_odt_con_imagen(href, None), "a.odt")
    assert "[imagen]" in r.markdown
    assert r.estado == "parcial"


def _odp_con_imagen_y_texto() -> bytes:
    content = _doc(
        "<office:presentation>"
        '<draw:page draw:name="p1"><draw:frame presentation:class="title"><draw:text-box>'
        "<text:p>Titulo uno</text:p></draw:text-box></draw:frame></draw:page>"
        '<draw:page draw:name="p2"><draw:frame><draw:text-box>'
        "<text:p><draw:frame><draw:image xlink:href=\"Pictures/a.png\"/></draw:frame></text:p>"
        "</draw:text-box></draw:frame></draw:page>"
        "</office:presentation>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), ODP, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("Pictures/a.png", _png_pequeno())
    return buf.getvalue()


def test_odp_imagen_y_diapositiva_sin_texto(falsos, monkeypatch):
    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    r = convertir(_odp_con_imagen_y_texto(), "a.odp")
    assert "diapositivas_sin_texto" not in " ".join(r.avisos), r.avisos
    assert "> [imagen 1] Plano de planta escala 1:100 nivel 2" in r.markdown
    assert "Titulo uno" in r.markdown


@pytest.mark.parametrize("tope", [0, 1])
def test_odp_logo(tope):
    xml = _doc(
        '<office:presentation><draw:page><draw:frame><draw:text-box>'
        '<text:p>Informe</text:p></draw:text-box></draw:frame>'
        '<draw:frame><draw:image xlink:href="logo.png"/></draw:frame>'
        '</draw:page></office:presentation>'
    )
    r = convertir(_odf(ODP, xml), "a.odp", limites=Limites(imagenes_ocr=tope))
    assert r.estado == "ok"
    assert list(r.avisos) == (["imagenes_no_extraidas:1"] if tope else [])


def test_odt_imagen_descartada(monkeypatch):
    from docintake.formatos import odf
    from docintake.registro import Contexto

    def recorrer(el, st, salida, tope, avisos):
        st.hrefs.append("logo.png")
        salida.append(("p", "Breve", 0))

    monkeypatch.setattr(odf, "_recorrer", recorrer)
    r = odf.convertir_odt(_odf(ODT, SOLO_IMAGEN), Contexto(Limites()))
    assert r.estado == "ok"


def test_odt_href_codificado():
    from docintake.formatos import odf

    datos = _odt_con_imagen("Pictures/mi img.png", b"png")
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        assert odf._leer_imagen(z, "Pictures/mi%20img.png") == b"png"


def test_odt_imagen_en_celda(falsos, monkeypatch):
    textos(monkeypatch, p1="Detalle de armadura | viga estribos")
    xml = _doc(
        '<office:text><table:table><table:table-row><table:table-cell>'
        '<text:p><draw:frame><draw:image xlink:href="a.png"/></draw:frame></text:p>'
        '</table:table-cell></table:table-row></table:table></office:text>'
    )
    buf = io.BytesIO(_odf(ODT, xml))
    with zipfile.ZipFile(buf, "a") as z:
        z.writestr("a.png", _png_pequeno())
    r = convertir(buf.getvalue(), "a.odt")
    assert r"| [imagen 1] Detalle de armadura \| viga estribos |" in r.markdown


@pytest.mark.parametrize("modo", ["basicos", "completos"])
def test_comentario_odt(modo):
    xml = _doc(
        """<office:text><text:p>Antes<office:annotation \
xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:creator>Ana</dc:creator><dc:date>2019-01-10</dc:date><text:p>Revisar</text:p>
    </office:annotation> despues<office:annotation-end/></text:p></office:text>""")
    r = convertir(_odf(ODT, xml), "a.odt", metadatos=modo)
    assert "Antes despues" in r.markdown and "2019" not in r.markdown
    assert "Comentarios:\n- Revisar" in r.markdown
    assert ("Ana" in str(r)) == (modo == "completos")
    if modo == "completos":
        assert "(Ana)" in r.markdown


def test_odt_nota_anidada_en_orden():
    xml = _doc(
        "<office:text>"
        '<text:p>Texto<text:note text:note-class="footnote">'
        "<text:note-citation>1</text:note-citation>"
        "<text:note-body><text:p>Madre<text:note text:note-class=\"footnote\">"
        "<text:note-citation>2</text:note-citation>"
        "<text:note-body><text:p>Hija</text:p></text:note-body></text:note>"
        "</text:p></text:note-body></text:note></text:p>"
        "</office:text>"
    )
    r = convertir(_odf(ODT, xml), "a.odt")
    lineas = r.markdown.split("\n")
    assert "Texto[1]" in r.markdown
    notas = [linea for linea in lineas if linea.startswith("[")]
    assert notas[0] == "[1] Madre[2]"
    assert notas[1] == "[2] Hija"


def test_odt_tabla_con_barras_respeta_el_tope(monkeypatch):
    from types import SimpleNamespace

    from docintake import Limites
    from docintake.formatos import odf

    monkeypatch.setattr(odf, "_PRESUPUESTO", 2000)
    filas = [
        "<table:table-row>" + "".join(
            '<table:table-cell><text:p>a|b|c|d</text:p></table:table-cell>' for _ in range(3)
        ) + "</table:table-row>"
        for _ in range(200)
    ]
    xml = _doc("<office:text><table:table>" + "".join(filas) + "</table:table></office:text>")
    c = odf.convertir_odt(_odf(ODT, xml), SimpleNamespace(limites=Limites()))
    texto = "\n".join(t.texto for t in c.tramos)
    bloque = "\n".join(linea for linea in texto.split("\n") if linea.startswith("|"))
    fila = max(len(linea) for linea in bloque.split("\n"))
    assert len(bloque) <= 2000 + fila
    assert "filas_truncadas:tabla" in c.avisos


def test_odt_tope_corta_filas_no_columnas(monkeypatch):
    from types import SimpleNamespace

    from docintake import Limites
    from docintake.formatos import odf

    monkeypatch.setattr(odf, "_PRESUPUESTO", 2010)
    filas = [
        "<table:table-row>" + "".join(
            '<table:table-cell><text:p>x</text:p></table:table-cell>' for _ in range(3)
        ) + "</table:table-row>"
        for _ in range(200)
    ]
    xml = _doc("<office:text><table:table>" + "".join(filas) + "</table:table></office:text>")
    c = odf.convertir_odt(_odf(ODT, xml), SimpleNamespace(limites=Limites()))
    texto = "\n".join(t.texto for t in c.tramos)
    assert "filas_truncadas:tabla" in c.avisos
    assert "columnas_truncadas:tabla" not in c.avisos
    lineas_datos = [
        linea
        for linea in texto.split("\n")
        if linea.startswith("|") and not linea.startswith("| ---")
    ]
    assert 1 <= len(lineas_datos) < 200
    for linea in lineas_datos:
        assert linea == "| x | x | x |"


def test_odt_tabla_pequena_sin_cambios():
    from docintake.formatos.tablas import tabla_markdown

    filas = [["A", "B", "C"], ["1", "2", "3"]]
    xml = _doc(
        "<office:text><table:table>"
        "<table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>"
        "<table:table-cell><text:p>B</text:p></table:table-cell>"
        "<table:table-cell><text:p>C</text:p></table:table-cell></table:table-row>"
        "<table:table-row><table:table-cell><text:p>1</text:p></table:table-cell>"
        "<table:table-cell><text:p>2</text:p></table:table-cell>"
        "<table:table-cell><text:p>3</text:p></table:table-cell></table:table-row>"
        "</table:table></office:text>"
    )
    r = convertir(_odf(ODT, xml), "a.odt")
    assert not any("truncada" in a for a in r.avisos)
    lineas = r.markdown.split("\n")
    inicio = next(i for i, linea in enumerate(lineas) if linea.startswith("|"))
    assert "\n".join(lineas[inicio:]).rstrip("\n") == tabla_markdown(filas)[0]


def test_odt_celda_repetida_sin_presupuesto_no_es_columnas(monkeypatch):
    from types import SimpleNamespace

    from docintake import Limites
    from docintake.formatos import odf

    monkeypatch.setattr(odf, "_PRESUPUESTO", 1000)
    celda = (
        '<table:table-cell table:number-columns-repeated="500">'
        "<text:p>x</text:p></table:table-cell>"
    )
    filas = [
        "<table:table-row>" + celda + "</table:table-row>"
        for _ in range(200)
    ]
    xml = _doc("<office:text><table:table>" + "".join(filas) + "</table:table></office:text>")
    c = odf.convertir_odt(_odf(ODT, xml), SimpleNamespace(limites=Limites()))
    assert "filas_truncadas:tabla" in c.avisos
    assert "columnas_truncadas:tabla" not in c.avisos


def _odt_tabla(*filas: str):
    xml = "".join("<table:table-row>" + f + "</table:table-row>" for f in filas)
    return _odf(ODT, _doc("<office:text><table:table>" + xml + "</table:table></office:text>"))


def _celda(texto: str, repetida: int = 1) -> str:
    return (
        f'<table:table-cell table:number-columns-repeated="{repetida}">'
        f"<text:p>{texto}</text:p></table:table-cell>"
    )


def _convertir_con_presupuesto(monkeypatch, presupuesto: int, datos: bytes):
    """Llama al conversor en este proceso: `convertir` usa un hijo que no ve el monkeypatch."""
    from types import SimpleNamespace

    from docintake.formatos import odf

    monkeypatch.setattr(odf, "_PRESUPUESTO", presupuesto)
    return odf.convertir_odt(datos, SimpleNamespace(limites=Limites()))


def test_odt_fila_que_no_cabe_entera_no_sale_a_medias(monkeypatch):
    datos = _odt_tabla(
        _celda("h1") + _celda("h2") + _celda("h3"),
        _celda("a") + _celda("b") + _celda("y" * 1000),
    )
    c = _convertir_con_presupuesto(monkeypatch, 500, datos)
    assert c.avisos == ["filas_truncadas:tabla"]
    assert [t.texto for t in c.tramos] == ["| h1 | h2 | h3 |\n| --- | --- | --- |"]


def test_odt_columnas_y_presupuesto_a_la_vez(monkeypatch):
    # La repeticion pasa el maximo de columnas y ademas solo caben 3 celdas de 97 caracteres:
    # deben salir los dos avisos y la fila cortada no se muestra.
    datos = _odt_tabla(_celda("a") + _celda("b"), _celda("x" * 97, repetida=20000))
    c = _convertir_con_presupuesto(monkeypatch, 350, datos)
    assert c.avisos == ["columnas_truncadas:tabla", "filas_truncadas:tabla"]
    assert [t.texto for t in c.tramos] == ["| a | b |\n| --- | --- |"]


def test_odt_sin_tramos_conserva_el_aviso_de_truncado(monkeypatch):
    datos = _odt_tabla(_celda("y" * 1000))
    c = _convertir_con_presupuesto(monkeypatch, 500, datos)
    assert c.estado == "no_soportado"
    assert c.tramos == []
    assert c.avisos == ["sin_texto", "filas_truncadas:tabla"]


def test_odt_tablas_anchas_de_una_fila_respetan_el_tope(monkeypatch):
    # La fila separadora "| --- | ... |" mide 6 x ancho + 2 con su salto de linea: si se cobra de
    # menos, muchas tablas anchas de una sola fila pasan el tope por mucho mas que una fila.
    tabla = "<table:table><table:table-row>" + _celda("x") * 50 + "</table:table-row></table:table>"
    xml = _doc("<office:text><text:p>Texto inicial</text:p>" + tabla * 400 + "</office:text>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:  # sin comprimir: comprimido pareceria un zip bomba
        z.writestr("mimetype", ODT)
        z.writestr("content.xml", xml)
    c = _convertir_con_presupuesto(monkeypatch, 20_000, buf.getvalue())
    assert "filas_truncadas:tabla" in c.avisos
    lineas = [linea for t in c.tramos for linea in t.texto.split("\n") if linea.startswith("|")]
    largo = sum(len(linea) + 1 for linea in lineas)
    fila = max(len(linea) + 1 for linea in lineas)
    assert largo <= 20_000 + fila, f"{largo} caracteres de tabla"
