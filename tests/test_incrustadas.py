import io

import pytest
from ocr_falso import aislar, quitar, textos
from PIL import Image

from docintake import Limites
from docintake.registro import Contexto


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_tandas_y_tope(falsos, monkeypatch):
    from docintake.formatos.incrustadas import leer

    textos(monkeypatch, p1="12345678901234567890", p2="1234567890123456789!")
    lectura = leer([_png()] * 21, Contexto(Limites(imagenes_ocr=11)))
    assert list(lectura.textos) == [1, 11]
    assert not lectura.incompleto


def test_sin_ocr(falsos, tmp_path, monkeypatch):
    from docintake.formatos.incrustadas import leer

    aislar(falsos, tmp_path, monkeypatch)
    quitar(falsos, "ocrmypdf")
    assert "ocr_no_disponible" in leer([_png()], Contexto(Limites())).avisos


def test_segunda_tanda_agota_plazo(falsos, monkeypatch):
    from docintake import ocr
    from docintake.formatos.incrustadas import avisos_y_estado, leer

    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    real = ocr.ocr_pdf

    def primera_tanda(*args, **kwargs):
        monkeypatch.setattr(ocr, "ocr_pdf", lambda *a, **kw: "tiempo")
        return real(*args, **kwargs)

    monkeypatch.setattr(ocr, "ocr_pdf", primera_tanda)
    lectura = leer([_png()] * 25, Contexto(Limites()))
    assert lectura.textos == {1: "Plano de planta escala 1:100 nivel 2"}
    estado, avisos = avisos_y_estado(lectura, 25, "")
    assert estado == "parcial" and "ocr_imagenes_incompleto" in avisos
    assert "imagenes_no_extraidas:24" in avisos


def test_indices_con_huecos(falsos, monkeypatch):
    from docintake.formatos.incrustadas import leer, reemplazar

    texto = "Cuadro de cantidades partida 3.1"
    textos(monkeypatch, p1=texto)
    lectura = leer([b"basura", _png()], Contexto(Limites()))
    assert reemplazar("@@ @@", "@@", lectura.textos) == f"[imagen] \n\n> [imagen 2] {texto}"


def test_decodificacion_acotada():
    from docintake.formatos.markitdown_ import _decodificar_imagen

    assert _decodificar_imagen("image/png;base64,YWJj", 2) == b""
    assert _decodificar_imagen("image/png;base64,YWJj", 3) == b"abc"
    assert _decodificar_imagen("image/png;base64,!!!!", 3) == b""


def test_consulta_de_idiomas_respeta_plazo(falsos, monkeypatch):
    from docintake import doctor
    from docintake.formatos.incrustadas import leer

    plazos = []
    monkeypatch.setattr(doctor, "_listar_idiomas", plazos.append)
    leer([_png()], Contexto(Limites(segundos=8)))
    assert len(plazos) == 1 and 0 < plazos[0] <= 6


@pytest.mark.parametrize("mime", ["postscript", "png"])
def test_eps_no_llega_al_plugin(monkeypatch, mime):
    import base64

    from PIL import EpsImagePlugin

    from docintake.formatos.markitdown_ import convertir_html

    def prohibido(*args, **kwargs):
        pytest.fail("Se intento abrir EPS")

    monkeypatch.setattr(EpsImagePlugin.EpsImageFile, "_open", prohibido)
    monkeypatch.setattr(EpsImagePlugin, "Ghostscript", prohibido)
    eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 30 30\n%%EndComments\nshowpage\n"
    uri = f"image/{mime};base64,{base64.b64encode(eps).decode()}"
    html = f'<html><body>Cuerpo<img src="data:{uri}"></body></html>'
    r = convertir_html(html.encode(), Contexto(Limites()))
    assert r.estado in ("ok", "parcial") and "[imagen]" in r.tramos[0].texto


@pytest.mark.parametrize("ext", ["html", "docx"])
def test_cita_separa_texto_en_linea(monkeypatch, ext):
    import base64

    from docx import Document

    from docintake.formatos import markitdown_

    texto = "Plano de planta escala 1:100 nivel 2"
    monkeypatch.setattr("docintake.ocr._disponible_en", lambda s: True)
    monkeypatch.setattr("docintake.ocr.ocr_pdf", lambda *a, **kw: {1: texto})
    contexto = Contexto(Limites())
    if ext == "html":
        uri = base64.b64encode(_png()).decode()
        html = f'<html><body><p>Antes<img src="data:image/png;base64,{uri}">Luego</p></body></html>'
        r = markitdown_.convertir_html(html.encode(), contexto)
    else:
        doc = Document()
        p = doc.add_paragraph("Antes")
        p.add_run().add_picture(io.BytesIO(_png()))
        p.add_run("Luego")
        buf = io.BytesIO()
        doc.save(buf)
        r = markitdown_.convertir_docx(buf.getvalue(), contexto)
    assert f"Antes\n\n> [imagen 1] {texto}\n\nLuego" in r.tramos[0].texto


def test_sondeo_acotado_fallido_no_se_guarda(falsos, monkeypatch):
    from docintake import doctor, ocr

    plazos = []

    def listar(segundos):
        plazos.append(segundos)
        return None if segundos < 15 else frozenset(("spa", "eng"))

    monkeypatch.setattr(doctor, "_listar_idiomas", listar)
    assert not ocr._disponible_en(0.01)
    assert ocr._disponible_en(15)
    assert plazos == [0.01, 15]


def test_sondeo_inconcluso_marca_lectura_incompleta(falsos, monkeypatch):
    from docintake import doctor
    from docintake.formatos.incrustadas import avisos_y_estado, leer

    monkeypatch.setattr(doctor, "_listar_idiomas", lambda s: None)
    lectura = leer([_png()], Contexto(Limites(segundos=8)))
    _, avisos = avisos_y_estado(lectura, 1, "Cuerpo")
    assert "ocr_imagenes_incompleto" in avisos and "ocr_no_disponible" not in avisos


def test_rechaza_carga_cruda_excesiva_y_mime_no_admitido():
    from docintake.formatos.markitdown_ import _decodificar_imagen

    assert not _decodificar_imagen("image/png;base64," + " " * 10000 + "YWJj", 3)
    assert not _decodificar_imagen("image/postscript;base64,YWJj", 3)


def test_dos_imagenes_en_fila():
    from docintake.formatos.incrustadas import reemplazar

    md = reemplazar("| @ | @ |", "@", {1: "a\nb", 2: "c|d"})
    assert md == r"| [imagen 1] a b | [imagen 2] c\|d |"


@pytest.mark.parametrize("extension", ["eml", "msg"])
def test_plazo_correo(extension, falsos, monkeypatch):
    import base64
    from email.message import EmailMessage

    from docintake import convertir
    from test_msg import _msg

    monkeypatch.setenv("FALSO_DEMORA", "20")
    uri = base64.b64encode(_png()).decode()
    html = ('<html><body>Contenido suficientemente largo'
            f'<img src="data:image/png;base64,{uri}"></body></html>')
    msg = EmailMessage()
    msg["Subject"] = "Informe"
    msg.set_content(html, subtype="html")
    datos = msg.as_bytes() if extension == "eml" else _msg("Informe", html=html)
    r = convertir(datos, "a." + extension, limites=Limites(segundos=8))
    assert r.estado == "parcial" and "ocr_imagenes_incompleto" in r.avisos
    assert "tiempo" not in r.avisos


@pytest.mark.parametrize("ext", ["html", "docx"])
def test_sin_base64(monkeypatch, ext):
    from markitdown import MarkItDown

    from docintake.formatos.markitdown_ import convertir_docx, convertir_html

    real = MarkItDown.convert_stream
    opciones = []

    def observar(self, *args, **kw):
        opciones.append(kw.get("keep_data_uris"))
        return real(self, *args, **kw)

    monkeypatch.setattr(MarkItDown, "convert_stream", observar)
    html = (b'<html><body>Contenido suficientemente largo'
            b'<img src="data:image/png;base64,AAAA"></body></html>')
    contexto = Contexto(Limites(imagenes_ocr=0))
    if ext == "html":
        r = convertir_html(html, contexto)
    else:
        from docx import Document

        doc = Document()
        doc.add_paragraph("Contenido suficientemente largo")
        doc.add_picture(io.BytesIO(_png()))
        buf = io.BytesIO()
        doc.save(buf)
        r = convertir_docx(buf.getvalue(), contexto)
    assert "[imagen]" in r.tramos[0].texto and "imagenes_no_extraidas:1" in r.avisos
    assert opciones == [False]
