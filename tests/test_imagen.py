"""OCR de imagenes sueltas: orquestacion con ocrmypdf/tesseract falsos y pruebas con los
binarios reales (se saltan solo si no estan instalados)."""

import io
import time

import pytest
from docintake import Limites, convertir
from docintake import registro
from ocr_real import requiere_ocr_real
from ocr_falso import textos as _textos
from PIL import Image

from fixtures import _png_de_texto, _png_pequeno


TEXTO_UNO = "texto leido por el ocr de la imagen uno"


def _formato(formato: str, **kw) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(buf, format=formato, **kw)
    return buf.getvalue()


def _tiff(n: int, tam=(300, 200), **kw) -> bytes:
    cuadros = [Image.new("RGB", tam, (255 - 10 * i, 255, 255)) for i in range(n)]
    buf = io.BytesIO()
    cuadros[0].save(buf, format="TIFF", save_all=True, append_images=cuadros[1:], **kw)
    return buf.getvalue()


def test_imagen_png_ok(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO)
    r = convertir(_formato("PNG"), "foto.png")
    assert r.estado == "ok", r.avisos
    assert r.procedencia.tipo == "imagen" and r.procedencia.paginas == 1
    assert "ocr:[1]" in r.avisos
    assert [b.ref for b in r.bloques] == ["pagina:1"]
    assert TEXTO_UNO in r.markdown


def test_imagen_jpeg_sin_dpi_ok(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO)
    r = convertir(_formato("JPEG"), "foto.jpg")
    assert r.estado == "ok" and "ocr:[1]" in r.avisos


def test_imagen_sin_texto(falsos, monkeypatch):
    _textos(monkeypatch, p1="ab 12")
    r = convertir(_formato("PNG"), "foto.png")
    assert r.estado == "requiere_ocr"
    assert "ocr_sin_resultado" in r.avisos
    assert r.markdown == "" and r.bloques == ()


def test_imagen_ocr_no_disponible(tmp_path, monkeypatch):
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setenv("PATH", str(vacio))
    r = convertir(_formato("PNG"), "foto.png")
    assert r.estado == "requiere_ocr"
    assert "ocr_no_disponible" in r.avisos
    assert "ocr_sin_resultado" not in r.avisos


def test_imagen_ocr_fallido_no_lanza(falsos, monkeypatch):
    monkeypatch.setenv("FALSO_FALLA", "1")
    r = convertir(_formato("PNG"), "foto.png")
    assert r.estado == "requiere_ocr" and "ocr_fallido" in r.avisos


def test_imagen_sin_conversor_sigue_requiere_ocr(monkeypatch):
    monkeypatch.delitem(registro._CONVERSORES, "imagen")
    r = convertir(_formato("PNG"), "foto.png")
    assert r.estado == "requiere_ocr" and r.procedencia.tipo == "imagen"


def test_tiff_varias_paginas(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO, p3="texto leido por el ocr de la imagen tres")
    r = convertir(_tiff(3), "plano.tif")
    assert r.estado == "parcial", r.avisos
    assert r.procedencia.paginas == 3
    assert "ocr:[1,3]" in r.avisos and "paginas_sin_texto:[2]" in r.avisos
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:3"]


def test_tiff_todas_legibles(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO, p2="texto leido por el ocr de la imagen dos")
    r = convertir(_tiff(2), "plano.tif")
    assert r.estado == "ok" and "ocr:[1,2]" in r.avisos
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:2"]


def test_tiff_cuadros_sobre_el_tope(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO, p2="texto leido por el ocr de la imagen dos",
            p3="no debe leerse este tercer cuadro")  # fmt: skip
    r = convertir(_tiff(3), "plano.tif", limites=Limites(pdf_paginas=2))
    assert r.estado == "parcial"
    assert "paginas_truncadas:3" in r.avisos and "ocr:[1,2]" in r.avisos
    assert "tercer cuadro" not in r.markdown


def test_imagen_grande_se_rechaza_sin_decodificar(falsos, monkeypatch, tmp_path):
    # 7000 x 7000 = 49 M px > 40 M: el PNG es casi todo ceros y pesa poco.
    pids = tmp_path / "pids.txt"
    monkeypatch.setenv("FALSO_DORMIR", "1")  # si se llamara al OCR, dejaria el archivo
    monkeypatch.setenv("FALSO_PIDS", str(pids))
    buf = io.BytesIO()
    Image.new("1", (7000, 7000)).save(buf, format="PNG")
    r = convertir(buf.getvalue(), "enorme.png")
    assert r.estado == "rechazado" and "imagen_grande" in r.avisos
    assert not pids.exists()


def test_imagen_bomba_de_descompresion_no_lanza(falsos):
    # Mas de 2 x 89 M px: Pillow lanzaria DecompressionBombError al abrir.
    buf = io.BytesIO()
    Image.new("1", (20000, 20000)).save(buf, format="PNG")
    r = convertir(buf.getvalue(), "bomba.png")
    assert r.estado == "rechazado" and "imagen_grande" in r.avisos


def test_tiff_cuadro_grande_se_rechaza(falsos):
    cuadros = [Image.new("1", (100, 100)), Image.new("1", (7000, 7000))]
    buf = io.BytesIO()
    cuadros[0].save(buf, format="TIFF", save_all=True, append_images=cuadros[1:])
    r = convertir(buf.getvalue(), "t.tif")
    assert r.estado == "rechazado" and "imagen_grande" in r.avisos


@pytest.mark.parametrize("datos", [
    b"\x89PNG\r\n\x1a\n" + b"0" * 20,
    b"\xff\xd8\xff" + b"0" * 20,
    b"II*\x00" + b"0" * 20,
    _formato("PNG")[:200],  # truncada: cabecera valida, datos incompletos
], ids=["png_roto", "jpeg_roto", "tiff_roto", "png_truncado"])  # fmt: skip
def test_imagen_corrupta_no_soportada(falsos, datos):
    r = convertir(datos, "rota.png")
    assert r.estado == "no_soportado" and "imagen_corrupta" in r.avisos
    assert r.markdown == ""


def test_imagen_modos_raros_no_lanzan(falsos, monkeypatch):
    _textos(monkeypatch, p1=TEXTO_UNO)
    for modo in ("RGBA", "P", "L", "CMYK", "LA", "I;16"):
        buf = io.BytesIO()
        Image.new(modo, (100, 80)).save(buf, format="TIFF" if modo in ("CMYK", "I;16") else "PNG")
        r = convertir(buf.getvalue(), "m.png")
        assert r.estado == "ok", (modo, r.estado, r.avisos)


def test_imagen_tiempo_agotado(falsos, monkeypatch, tmp_path):
    pids = tmp_path / "pids.txt"
    monkeypatch.setenv("FALSO_DORMIR", "1")
    monkeypatch.setenv("FALSO_PIDS", str(pids))
    t = time.monotonic()
    r = convertir(_formato("PNG"), "foto.png", limites=Limites(segundos=8))
    assert r.estado == "rechazado" and "tiempo" in r.avisos
    assert time.monotonic() - t < 30


def test_imagen_dpi_del_archivo_o_300():
    from docintake.formatos.imagen import _dpi

    con = Image.new("RGB", (10, 10))
    con.info["dpi"] = (150.0, 150.0)
    assert _dpi(con) == 150
    for info in ({}, {"dpi": (1, 1)}, {"dpi": (0, 0)}, {"dpi": (9999, 9999)}, {"dpi": "x"}):
        sin = Image.new("RGB", (10, 10))
        sin.info.update(info)
        assert _dpi(sin) == 300


@requiere_ocr_real
def test_imagen_real_png():
    r = convertir(_png_de_texto("Presupuesto de construcción\nhormigón armado"), "p.png")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos
    bajo = r.markdown.lower()
    for palabra in ("presupuesto", "hormig"):
        assert palabra in bajo


@requiere_ocr_real
def test_imagen_real_jpeg_y_tiff():
    from PIL import Image as I

    png = I.open(io.BytesIO(_png_de_texto("Cantidad total\nfundación")))
    jpg = io.BytesIO()
    png.save(jpg, format="JPEG", quality=92)
    r = convertir(jpg.getvalue(), "p.jpg")
    assert r.estado == "ok", r.avisos
    assert "cantidad" in r.markdown.lower()
    tif = io.BytesIO()
    blanco = I.new("RGB", png.size, "white")
    png.save(tif, format="TIFF", save_all=True, append_images=[blanco], dpi=(200, 200))
    r = convertir(tif.getvalue(), "p.tif")
    assert r.estado == "parcial", r.avisos
    assert "ocr:[1]" in r.avisos and "paginas_sin_texto:[2]" in r.avisos


@requiere_ocr_real
def test_imagen_real_en_blanco_o_diminuta():
    r = convertir(_png_pequeno(), "p.png")
    assert r.estado == "requiere_ocr"
    assert "ocr_sin_resultado" in r.avisos or "ocr_fallido" in r.avisos
    r = convertir(_formato("PNG"), "blanca.png")
    assert r.estado == "requiere_ocr" and "ocr_sin_resultado" in r.avisos


@requiere_ocr_real
def test_imagen_real_jpeg_con_exif_orientation():
    """Foto de movil: pixeles de lado y Orientation=6; debe leerse como se ve."""
    vertical = Image.open(io.BytesIO(_png_de_texto("Presupuesto de construcción\nhormigón armado")))
    de_lado = vertical.convert("RGB").rotate(90, expand=True)  # CCW; Orientation=6 lo endereza
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    de_lado.save(buf, format="JPEG", quality=92, exif=exif)
    r = convertir(buf.getvalue(), "foto.jpg")
    assert r.estado == "ok", r.avisos
    assert "presupuesto" in r.markdown.lower()


def test_imagen_exif_se_aplica_al_pdf_temporal():
    import pypdfium2 as pdfium
    from docintake.formatos.imagen import _a_pdf

    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(buf, format="JPEG", exif=exif)
    codigo, pdf, _ = _a_pdf(buf.getvalue(), Limites())
    assert codigo == "ok"
    ancho, alto = pdfium.PdfDocument(pdf)[0].get_size()
    assert alto > ancho  # 300x200 con Orientation=6 queda vertical


def _apng() -> bytes:
    a = Image.new("RGB", (60, 40), (250, 0, 0))
    b = Image.new("RGB", (60, 40), (0, 0, 250))
    buf = io.BytesIO()
    a.save(buf, format="PNG", save_all=True, append_images=[b])
    return buf.getvalue()


def test_apng_no_cuenta_como_multipagina():
    from docintake.formatos.imagen import _a_pdf

    assert Image.open(io.BytesIO(_apng())).n_frames == 2  # Pillow la ve como 2 cuadros
    codigo, pdf, total = _a_pdf(_apng(), Limites())
    assert codigo == "ok" and total == 1


def test_tiff_multipagina_sigue_contando():
    from docintake.formatos.imagen import _a_pdf

    a, b = Image.new("RGB", (60, 40), "white"), Image.new("RGB", (60, 40), "black")
    buf = io.BytesIO()
    a.save(buf, format="TIFF", save_all=True, append_images=[b])
    assert _a_pdf(buf.getvalue(), Limites())[2] == 2


def test_pdf_temporal_usa_calidad_95(monkeypatch):
    from docintake.formatos.imagen import _a_pdf

    vistos = []
    original = Image.Image.save

    def espia(self, fp, format=None, **kw):
        if format == "PDF":
            vistos.append(kw.get("quality"))
        return original(self, fp, format, **kw)

    monkeypatch.setattr(Image.Image, "save", espia)
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(buf, format="JPEG")
    assert _a_pdf(buf.getvalue(), Limites())[0] == "ok"
    assert vistos == [95]
