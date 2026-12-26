import io
import zipfile

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement

from docintake import convertir

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(caso):
    d = Document()
    if caso == "margenes":
        for i in range(2):
            s = d.add_section() if i else d.sections[0]
            for margen, texto in [(s.header, "Licitación 123"), (s.footer, "Página")]:
                margen.is_linked_to_previous = False
                margen.paragraphs[0].text = texto
            for _ in range(3):
                d.add_paragraph("Cuerpo")
    elif caso == "comentario":
        p = d.add_paragraph("Antes ")
        d.add_comment(p.add_run("plazo de 30 días"), "revisar", author="Ana Pérez")
        p.add_run(" después")
    elif caso == "titulos":
        for nivel, titulo in [(1, "Uno"), (2, "Dos"), (3, "Tres"), (1, "Cuatro")]:
            d.add_heading(titulo, nivel)
    else:
        p = d.add_paragraph("Antes ")
        if caso == "notas":
            for nombre, texto, relacion in [
                ("endnote", "Ver anexo A", RT.ENDNOTES),
                ("footnote", "Norma NCh 430", RT.FOOTNOTES),
            ]:
                ref = OxmlElement(f"w:{nombre}Reference")
                ref.set(f"{{{_W}}}id", "1")
                p.add_run()._r.append(ref)
                xml = f"""<w:{nombre}s xmlns:w="{_W}">
                <w:{nombre} w:id="0" w:type="separator"><w:p><w:r><w:t>Omitir</w:t></w:r></w:p>\
</w:{nombre}>
                <w:{nombre} w:id="1"><w:p><w:r><w:t>{texto}</w:t></w:r></w:p></w:{nombre}>
                </w:{nombre}s>"""
                tipo = (
                    f"application/vnd.openxmlformats-officedocument.wordprocessingml.{nombre}s+xml"
                )
                parte = Part(PackURI(f"/word/{nombre}s.xml"), tipo, xml.encode(), d.part.package)
                d.part.relate_to(parte, relacion)
        elif caso == "cambios":
            for etiqueta, texto in [("ins", "nuevo plazo"), ("del", "viejo plazo")]:
                cambio = OxmlElement("w:" + etiqueta)
                p._p.append(cambio)
                run = p.add_run(texto)
                if etiqueta == "del":
                    run._r[0].tag = f"{{{_W}}}delText"
                cambio.append(run._r)
        elif caso == "cuadro":
            pict = OxmlElement("w:pict")
            p.add_run()._r.append(pict)
            caja = OxmlElement("w:txbxContent")
            pict.append(caja)
            caja.append(d.add_paragraph("Nota del cuadro")._p)
        p.add_run(" después")
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_encabezado_y_pie_una_vez():
    r = convertir(_docx("margenes"), "a.docx")
    assert r.markdown.count("Licitación 123") == r.markdown.count("Página") == 1
    assert [b.ref for b in r.bloques] == ["encabezado", "seccion:1", "pie"]


def test_notas_numeradas():
    md = convertir(_docx("notas"), "a.docx").markdown
    assert md.index("Notas:") < md.index("1. Norma NCh 430") < md.index("i. Ver anexo A")
    assert "[i]" in md and "[1]" in md
    assert md.count("Ver anexo A") == 1 and "Omitir" not in md


def test_comentarios_sin_autor_por_defecto():
    datos = _docx("comentario")
    for opciones in [{}, {"metadatos": "ninguno"}]:
        md = convertir(datos, "a.docx", **opciones).markdown
        assert "Comentarios:" in md and "- «plazo de 30 días»: revisar" in md
        assert "Ana Pérez" not in md
    md = convertir(datos, "a.docx", metadatos="completos").markdown
    assert "- «plazo de 30 días» (Ana Pérez): revisar" in md


def test_cambios_aceptados_y_aviso():
    r = convertir(_docx("cambios"), "a.docx")
    assert "nuevo plazo" in r.markdown and "viejo plazo" not in r.markdown
    assert "cambios_sin_aceptar" in r.avisos


def test_cuadro_de_texto_en_su_lugar():
    assert convertir(_docx("cuadro"), "a.docx").markdown.count("Nota del cuadro") == 1


def test_bloque_por_titulo():
    r = convertir(_docx("titulos"), "a.docx")
    assert [b.ref for b in r.bloques] == ["seccion:1", "seccion:2", "seccion:3"]


def test_sin_titulos_una_seccion():
    assert [b.ref for b in convertir(_docx("simple"), "a.docx").bloques] == ["seccion:1"]


def test_partes_ilegibles():
    b = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_docx("margenes"))) as z, zipfile.ZipFile(b, "w") as nuevo:
        for ruta in z.namelist():
            datos = z.read(ruta)
            if ruta == "word/header1.xml":
                datos = b"<roto"
            if ruta == "word/header2.xml":
                datos += b" " * (5 * 2**20)
            nuevo.writestr(ruta, datos)
    r = convertir(b.getvalue(), "a.docx")
    assert r.estado == "parcial" and "parte_ilegible" in r.avisos
    assert "Licitación" not in r.markdown and "Cuerpo" in r.markdown and "Página" in r.markdown


def test_notas_con_imagenes_y_preambulo(monkeypatch):
    from PIL import Image

    from docintake import Limites
    from docintake.formatos import incrustadas
    from docintake.formatos.markitdown_ import convertir_docx
    from docintake.registro import Contexto

    d = Document(io.BytesIO(_docx("notas")))
    for titulo in ["Uno", "Dos"]:
        d.add_heading(titulo, 1)
        png = io.BytesIO()
        Image.new("RGB", (30, 30)).save(png, format="PNG")
        d.add_picture(png)
    b = io.BytesIO()
    d.save(b)

    def leer(imagenes, contexto):
        assert len(imagenes) == 2 and all(imagenes)
        return incrustadas.Lectura({1: "primera", 2: "segunda"})

    monkeypatch.setattr(incrustadas, "leer", leer)
    r = convertir_docx(b.getvalue(), Contexto(Limites()))
    assert [t.ref for t in r.tramos] == ["seccion:1", "seccion:2", "seccion:3", "notas"]
    assert "> [imagen 1] primera" in r.tramos[1].texto
    assert "> [imagen 2] segunda" in r.tramos[2].texto


def _paquete(d, cambios=None):
    original = io.BytesIO()
    d.save(original)
    salida = io.BytesIO()
    with zipfile.ZipFile(original) as z, zipfile.ZipFile(salida, "w") as nuevo:
        for ruta in z.namelist():
            datos = z.read(ruta)
            if cambios and ruta in cambios:
                datos = cambios[ruta](datos)
            nuevo.writestr(ruta, datos)
    return salida.getvalue()


def test_imagen_grande(falsos, monkeypatch):
    from ocr_falso import textos
    from PIL import Image

    from docintake import Limites
    from docintake.formatos import markitdown_
    from docintake.registro import Contexto

    textos(monkeypatch, p1="contenido de imagen grande")
    png = io.BytesIO()
    Image.new("RGB", (30, 30)).save(png, format="PNG")
    png.write(bytes(5 * 2**20))
    d = Document()
    d.add_picture(png)
    totales = []
    original = markitdown_._con_imagenes

    def comprobar(md, contexto, medios, crudos):
        totales.append(medios)
        return original(md, contexto, medios, crudos)

    monkeypatch.setattr(markitdown_, "_con_imagenes", comprobar)
    r = markitdown_.convertir_docx(_paquete(d), Contexto(Limites()))
    assert totales == [1] and r.estado == "ok"
    assert "> [imagen 1] contenido de imagen grande" in r.tramos[0].texto


def test_documento_grande():
    d = Document()
    d.add_paragraph("Inicio")
    d.add_paragraph("Final")
    relleno = b"<w:p><!--" + b"x" * 8192 + b"--></w:p>"
    datos = _paquete(
        d, {"word/document.xml": lambda x: x.replace(b"<w:body>", b"<w:body>" + relleno * 650)}
    )
    md = convertir(datos, "a.docx").markdown
    assert "Inicio" in md and "Final" in md


def test_comentarios_ilegibles():
    d = Document(io.BytesIO(_docx("comentario")))
    for cambio in (lambda _: b"<roto", lambda x: x + b" " * (5 * 2**20)):
        r = convertir(_paquete(d, {"word/comments.xml": cambio}), "a.docx")
        assert r.estado == "parcial" and "parte_ilegible" in r.avisos
        assert "Antes" in r.markdown and "Comentarios:" not in r.markdown


def test_orden_y_pasajes():
    d = Document()
    a, b, c = [d.add_paragraph(t).runs[0] for t in ("Uno", "Dos", "Tres")]
    d.add_comment(c, "segundo", author="B")
    d.add_comment([a, b], "primero", author="A")
    d.add_comment(c, "suelto", author="C")

    def quitar_rango(xml):
        import re

        return re.sub(rb'<w:commentRange(?:Start|End) w:id="2"\s*/>', b"", xml)

    datos = _paquete(d, {"word/document.xml": quitar_rango})
    md = convertir(datos, "a.docx").markdown
    assert "- «Uno Dos»: primero\n- «Tres»: segundo\n- suelto" in md
    assert "- (C): suelto" in convertir(datos, "a.docx", metadatos="completos").markdown


def test_codigo_cercado():
    from docintake.formatos.docx_partes import secciones

    for marca in ("~~~", "```"):
        bloque = f"{marca}python\n# Uno\n## Dos\n{marca}"
        assert [s.texto for s in secciones(bloque + "\n# Fin")] == [bloque, "# Fin"]


def test_lectura_unica(monkeypatch):
    from docintake import Limites
    from docintake.formatos import docx_partes
    from docintake.formatos.markitdown_ import convertir_docx
    from docintake.registro import Contexto

    original = docx_partes.fromstring
    lecturas = []

    def contar(*args, **kwargs):
        raiz = original(*args, **kwargs)
        lecturas.append(raiz.tag)
        return raiz

    monkeypatch.setattr(docx_partes, "fromstring", contar)
    convertir_docx(_docx("comentario"), Contexto(Limites()))
    assert lecturas.count(f"{{{_W}}}document") == 1


def test_cuadro_alternativo():
    from docx.oxml import parse_xml

    d = Document()
    p = d.add_paragraph("Antes")
    caja = "<w:txbxContent><w:p><w:r><w:t>Nota del cuadro</w:t></w:r></w:p></w:txbxContent>"
    p.add_run()._r.append(
        parse_xml(f"""
    <mc:AlternateContent xmlns:w="{_W}" xmlns:v="urn:schemas-microsoft-com:vml"
        xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
        xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
        xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
        xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
      <mc:Choice Requires="wps"><w:drawing><wp:inline><a:graphic>
        <a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
          <wps:wsp><wps:txbx>{caja}</wps:txbx></wps:wsp>
        </a:graphicData></a:graphic></wp:inline></w:drawing></mc:Choice>
      <mc:Fallback><w:pict><v:shape><v:textbox>{caja}</v:textbox></v:shape></w:pict></mc:Fallback>
    </mc:AlternateContent>""")
    )
    d.add_paragraph("Final")
    md = convertir(_paquete(d), "a.docx").markdown
    assert md.count("Nota del cuadro") == 1
    assert md.index("Antes") < md.index("Nota del cuadro") < md.index("Final")


def test_logo_margen(falsos, monkeypatch):
    from ocr_falso import textos
    from PIL import Image

    from test_incrustadas import _png

    textos(monkeypatch, p1="Texto de imagen suficientemente largo")
    d = Document()
    d.add_paragraph("Texto del cuerpo suficientemente largo")
    d.add_picture(io.BytesIO(_png()))
    logo = io.BytesIO()
    Image.new("RGB", (40, 40)).save(logo, format="PNG")
    d.sections[0].header.paragraphs[0].add_run().add_picture(logo)
    r = convertir(_paquete(d), "a.docx")
    assert r.estado == "ok" and "[imagen 1]" in r.markdown
