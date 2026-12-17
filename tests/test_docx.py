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
                <w:{nombre} w:id="0" w:type="separator"><w:p><w:r><w:t>Omitir</w:t></w:r></w:p></w:{nombre}>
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
    assert md.index("Notas:") < md.index("1. Ver anexo A") < md.index("2. Norma NCh 430")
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
