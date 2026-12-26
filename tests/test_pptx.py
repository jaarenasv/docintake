import io
import types
import zipfile

from ocr_falso import textos

from pptx import Presentation
from pptx.util import Inches

from docintake import Limites, convertir
from docintake.formatos import imagen, incrustadas
from docintake.formatos import pptx as conversor_pptx
from docintake.registro import Contexto


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _guardar(prs) -> bytes:
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _con_titulo(prs, titulo):
    s = prs.slides.add_slide(prs.slide_layouts[5])  # solo titulo
    s.shapes.title.text = titulo
    return s


def test_pptx_secciones():
    prs = Presentation()
    s1 = _con_titulo(prs, "Alcance")
    tb = s1.shapes.add_textbox(Inches(1), Inches(2), Inches(4), Inches(1))
    tb.text_frame.text = "Obra gruesa del edificio"
    s2 = _con_titulo(prs, "Precios")
    t = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for i, v in enumerate(["Item", "Valor", "Cemento", "100"]):
        t.cell(i // 2, i % 2).text = v
    s2.notes_slide.notes_text_frame.text = "Confirmar con proveedor"
    _con_titulo(prs, "Cierre")
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "ok", r.avisos
    assert r.procedencia.tipo == "pptx"
    assert [b.ref for b in r.bloques] == ["seccion:1", "seccion:2", "seccion:3"]
    assert r.markdown.index("Alcance") < r.markdown.index("Obra gruesa")
    assert "| Item | Valor |" in r.markdown and "| Cemento | 100 |" in r.markdown
    assert "Notas:" in r.markdown and "Confirmar con proveedor" in r.markdown


def test_pptx_vacia_no_es_ok():
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.slides.add_slide(prs.slide_layouts[6])
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "requiere_ocr"
    assert r.markdown.strip() == ""


def test_pptx_grupo_recursivo():
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    g = s.shapes.add_group_shape()
    g.shapes.add_textbox(0, 0, Inches(2), Inches(1)).text_frame.text = "Dentro del grupo"
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "ok" and "Dentro del grupo" in r.markdown


def test_pptx_diapositiva_con_imagen_sin_texto_es_parcial():
    prs = Presentation()
    _con_titulo(prs, "Con texto")
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    s2.shapes.add_picture(io.BytesIO(_png()), 0, 0)
    prs.slides.add_slide(prs.slide_layouts[6])  # vacia, sin aviso
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "parcial"
    assert "diapositivas_sin_texto:[2]" in r.avisos
    assert [b.ref for b in r.bloques] == ["seccion:1"]


def test_pptx_zip_corrupto_y_grande():
    r = convertir(b"PK\x03\x04" + b"x" * 50, "a.pptx")
    assert r.estado in ("no_soportado", "rechazado")
    prs = Presentation()
    _con_titulo(prs, "Hola")
    datos = _guardar(prs)
    r = convertir(datos, "a.pptx", limites=Limites(zip_bytes=1000))
    assert r.estado == "rechazado" and "zip_grande" in r.avisos


def _grafico(slide):
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE

    cd = CategoryChartData()
    cd.categories = ["Cemento", "Acero"]
    cd.add_series("Cantidad", (100, 250))
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), cd)
    return gf.chart


def test_pptx_grafico_se_extrae_como_tabla():
    prs = Presentation()
    _con_titulo(prs, "Texto")
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    ch = _grafico(s2)
    ch.has_title = True
    ch.chart_title.text_frame.text = "Compras"
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "ok", r.avisos
    assert [b.ref for b in r.bloques] == ["seccion:1", "seccion:2"]
    assert "Compras" in r.markdown
    assert "| Cemento | 100 |" in r.markdown and "| Acero | 250 |" in r.markdown
    assert "Cantidad" in r.markdown


def test_pptx_objeto_no_extraible_es_parcial():
    prs = Presentation()
    _con_titulo(prs, "Texto")
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    g = s2.shapes.add_group_shape()
    g.shapes.add_textbox(0, 0, Inches(2), Inches(1)).text_frame.text = "Rotulo"
    s2.shapes.add_ole_object(
        io.BytesIO(b"datos"), "Excel.Sheet.12", 0, Inches(2), Inches(1), Inches(1))
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "parcial"
    assert "contenido_no_extraido:[2]" in r.avisos


def test_pptx_imagen_grande_con_titulo_es_parcial():
    prs = Presentation()
    s = _con_titulo(prs, "Lista de precios vigente")
    s.shapes.add_picture(
        io.BytesIO(_png()), 0, 0, prs.slide_width, prs.slide_height
    )  # la imagen cubre toda la lamina: una tabla de precios fotografiada
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "parcial", r.avisos
    assert "contenido_no_extraido:[1]" in r.avisos
    assert "Lista de precios vigente" in r.markdown


def test_pptx_imagen_pequena_con_titulo_sigue_ok():
    prs = Presentation()
    s = _con_titulo(prs, "Logo de la empresa")
    s.shapes.add_picture(io.BytesIO(_png()), Inches(1), Inches(3), Inches(1), Inches(1))
    r = convertir(_guardar(prs), "a.pptx")
    assert r.estado == "ok", r.avisos


def _pptx_con_imagen(titulo="Avance") -> bytes:
    prs = Presentation()
    s = _con_titulo(prs, titulo)
    s.shapes.add_picture(io.BytesIO(_png()), 0, 0)
    return _guardar(prs)


def test_pptx_imagen_leida(falsos, monkeypatch):
    textos(monkeypatch, p1="Cronograma de obra semana 12 hito 4")
    r = convertir(_pptx_con_imagen(titulo="Avance"), "a.pptx")
    assert "> [imagen 1] Cronograma de obra semana 12 hito 4" in r.markdown
    assert "ocr_imagenes:[1]" in r.avisos


def test_pptx_imagenes_lentas_no_se_rechazan_en_el_conversor(monkeypatch):
    # En proceso: el tope del proceso hijo no corre aqui. Lo cubren
    # test_incrustadas.py::test_plazo_correo (imagenes lentas) y test_aislamiento.py::test_tiempo.
    prs = Presentation()
    for _ in range(30):
        s = _con_titulo(prs, "Diapositiva")
        s.shapes.add_picture(io.BytesIO(_png()), 0, 0)
    datos = _guardar(prs)

    reloj = {"valor": 0.0}

    def monotonic():
        return reloj["valor"]

    monkeypatch.setattr(incrustadas, "time", types.SimpleNamespace(monotonic=monotonic))

    segundos_recibidos = []

    def falso_ocr_pdf(lote, paginas, *, segundos, trabajo):
        segundos_recibidos.append(segundos)
        reloj["valor"] += 100
        return {1: "Plano de planta escala 1:100 nivel 2"}

    monkeypatch.setattr(incrustadas.ocr, "_disponible_en", lambda restante: True)
    monkeypatch.setattr(incrustadas.ocr, "ocr_pdf", falso_ocr_pdf)

    r = conversor_pptx.convertir_pptx(datos, Contexto(Limites(segundos=8)))

    assert len(segundos_recibidos) == 1
    assert segundos_recibidos[0] == 8 - imagen._MARGEN_OCR
    assert r.estado == "parcial", r.avisos
    assert "ocr_imagenes_incompleto" in r.avisos
    assert "tiempo" not in r.avisos
    assert "> [imagen 1] Plano de planta" in r.tramos[0].texto


def test_pptx_imagen_hostil_queda_marcador(falsos, monkeypatch):
    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    prs = Presentation()
    s = _con_titulo(prs, "Reporte")
    s.shapes.add_picture(io.BytesIO(_png()), 0, 0)
    s.shapes.add_picture(io.BytesIO(_png() + b"segunda"), 0, 0)
    datos = _guardar(prs)
    # Corromper la primera imagen embebida
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(datos)) as z, zipfile.ZipFile(buf, "w") as nuevo:
        for nombre in z.namelist():
            if nombre == "ppt/media/image1.png":
                nuevo.writestr(nombre, b"basura_no_es_imagen")
            else:
                nuevo.writestr(nombre, z.read(nombre))
    r = convertir(buf.getvalue(), "a.pptx")
    assert r.estado in ("ok", "parcial"), r.avisos
    assert "[imagen]" in r.markdown
    assert "> [imagen 2] Plano de planta escala 1:100 nivel 2" in r.markdown
    assert "Reporte" in r.markdown


def test_pptx_ocr_global_y_cobertura(falsos, monkeypatch):
    textos(monkeypatch, p2="Cronograma de obra semana 12 hito 4")
    prs = Presentation()
    for _ in range(2):
        s = _con_titulo(prs, "Avance")
        s.shapes.add_picture(io.BytesIO(_png()), 0, 0, prs.slide_width, prs.slide_height)
    r = convertir(_guardar(prs), "a.pptx")
    assert "contenido_no_extraido:[1]" in r.avisos
    assert "> [imagen 2] Cronograma" in r.markdown


def test_pptx_tope_de_blobs(monkeypatch):
    from pptx.shapes.picture import Picture

    from docintake.formatos import pptx
    from docintake.registro import Contexto

    prs = Presentation()
    for _ in range(2):
        prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_picture(io.BytesIO(_png()), 0, 0)
    datos = _guardar(prs)
    original = Picture.image
    accesos = []

    def imagen(f):
        accesos.append(f)
        return original.__get__(f)

    monkeypatch.setattr(Picture, "image", property(imagen))
    for tope in (0, 1):
        accesos.clear()
        pptx.convertir_pptx(datos, Contexto(Limites(imagenes_ocr=tope)))
        assert len(accesos) == tope
