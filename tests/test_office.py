import io
import types
import zipfile

import pytest
from ocr_falso import textos

from docintake import Limites, convertir
from docintake.formatos import imagen, incrustadas, markitdown_
from docintake.registro import Contexto
from docintake.zipguard import revisar_zip


def _docx() -> bytes:
    from docx import Document

    d = Document()
    d.add_heading("Informe de obra", level=1)
    d.add_paragraph("Texto del parrafo principal.")
    t = d.add_table(rows=3, cols=2)
    for i, fila in enumerate((("Item", "Cantidad"), ("Cemento", "10"), ("Fierro", "25"))):
        for j, v in enumerate(fila):
            t.cell(i, j).text = v
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_ok():
    r = convertir(_docx(), "a.docx")
    assert r.estado == "ok"
    assert [b.ref for b in r.bloques] == ["seccion:1"]
    assert "Informe de obra" in r.markdown and "Texto del parrafo principal." in r.markdown
    assert "| Item | Cantidad |" in r.markdown
    assert "| Cemento | 10 |" in r.markdown


def test_html_ok():
    html = (
        "<!DOCTYPE html><html><body><h1>Titulo</h1><p>Hola <b>mundo</b></p>"
        "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
        '<img src="http://ejemplo.invalid/x.png"><a href="http://ejemplo.invalid/">enlace</a>'
        "</body></html>"
    ).encode()
    r = convertir(html, "a.html")
    assert r.estado == "ok"
    assert [b.ref for b in r.bloques] == ["seccion:1"]
    assert "# Titulo" in r.markdown and "**mundo**" in r.markdown
    assert "| A | B |" in r.markdown


def test_csv_ok_cp1252():
    csv = "Descripción;Cantidad\nCañería;10\nÁrido;25\n".encode("cp1252")
    r = convertir(csv, "a.csv")
    assert r.estado == "ok", r.avisos
    assert "Descripción" in r.markdown and "Cañería" in r.markdown and "Árido" in r.markdown
    assert "| Cañería | 10 |" in r.markdown


def test_csv_ok_utf8_bom():
    csv = "﻿nombre;valor\nÑandú;1\nCóndor;2\n".encode("utf-8")
    r = convertir(csv, "a.csv")
    assert r.estado == "ok"
    assert "Ñandú" in r.markdown and "﻿" not in r.markdown


def _docx_con_entrada_grande(tamano: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:document/>")
        with z.open("word/relleno.bin", "w", force_zip64=True) as f:
            bloque = b"\0" * 2**20
            for _ in range(tamano // 2**20):
                f.write(bloque)
    return buf.getvalue()


def test_zip_bomba():
    datos = _docx_con_entrada_grande(101 * 2**20)
    assert len(datos) < 50 * 2**20
    r = convertir(datos, "a.docx")
    assert r.estado == "rechazado"
    assert "zip_grande" in r.avisos and r.markdown == ""


def test_revisar_zip_razon_y_total():
    datos = _docx_con_entrada_grande(5 * 2**20)
    assert revisar_zip(datos, 100 * 2**20) == "zip_grande"  # razon > 100:1
    assert revisar_zip(_docx(), 100 * 2**20) is None
    assert revisar_zip(_docx(), 10) == "zip_grande"  # suma sobre el limite
    assert revisar_zip(b"PK\x03\x04basura", 100 * 2**20) == "zip_corrupto"


def test_docx_truncado():
    datos = _docx()
    r = convertir(datos[: len(datos) * 6 // 10], "a.docx")
    assert r.estado in ("rechazado", "no_soportado")
    assert "zip_corrupto" in r.avisos
    assert r.markdown == ""
    assert convertir(_docx(), "b.docx", limites=Limites()).estado == "ok"  # el padre sigue vivo


def test_zip_basura_con_firma():
    r = convertir(b"PK\x03\x04" + b"\x00" * 50, "a.docx")
    assert r.estado == "no_soportado" and "zip_corrupto" in r.avisos


def test_zip_valido_sin_office_no_es_corrupto():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.txt", "hola")
    r = convertir(buf.getvalue(), "a.zip")
    assert r.estado == "no_soportado" and "zip_corrupto" not in r.avisos


def test_solo_un_conversor_registrado():
    from docintake.formatos.markitdown_ import _crear

    for ext, clase in ((".docx", "DocxConverter"), (".html", "HtmlConverter"),
                       (".csv", "CsvConverter")):  # fmt: skip
        md = _crear(ext)
        nombres = [type(r.converter).__name__ for r in md._converters]
        assert nombres == [clase]


def test_docx_con_zip_anidado_no_se_extrae():
    anidado = io.BytesIO()
    with zipfile.ZipFile(anidado, "w") as z:
        z.writestr("secreto.txt", "CONTENIDO-ANIDADO")
    buf = io.BytesIO(_docx())
    with zipfile.ZipFile(buf, "a") as z:
        z.writestr("word/media/x.zip", anidado.getvalue())
    r = convertir(buf.getvalue(), "a.docx")
    assert r.estado == "ok" and "CONTENIDO-ANIDADO" not in r.markdown


def test_csv_tope_de_filas():
    csv = "a;b\n" + "".join(f"x{i};{i}\n" for i in range(30))
    r = convertir(csv.encode(), "a.csv", limites=Limites(filas_hoja=10))
    assert r.estado == "parcial" and "filas_truncadas:csv" in r.avisos
    assert "x9" in r.markdown and "x10" not in r.markdown


def _png_b64() -> str:
    import base64

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (30, 30), (10, 120, 200)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _docx_con_imagen(texto: str | None, n: int = 1) -> bytes:
    from docx import Document
    from PIL import Image

    png = io.BytesIO()
    Image.new("RGB", (30, 30), (10, 120, 200)).save(png, format="PNG")
    png.seek(0)
    d = Document()
    if texto:
        d.add_paragraph(texto)
    for _ in range(n):
        d.add_picture(png)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_solo_imagen_requiere_ocr_sin_base64(falsos):
    r = convertir(_docx_con_imagen(None), "a.docx")
    assert r.estado == "requiere_ocr", r.avisos
    assert "imagenes_no_extraidas:1" in r.avisos
    assert r.markdown == ""


def test_docx_texto_e_imagen_parcial_sin_base64(falsos):
    r = convertir(_docx_con_imagen("Texto del informe de obra con suficientes letras"), "a.docx")
    assert r.estado == "parcial", r.avisos
    assert "imagenes_no_extraidas:1" in r.avisos
    assert "[imagen]" in r.markdown and "base64" not in r.markdown
    assert "Texto del informe de obra" in r.markdown


def test_html_solo_imagen_requiere_ocr(falsos):
    html = f'<html><body><img src="data:image/png;base64,{_png_b64()}"></body></html>'.encode()
    r = convertir(html, "a.html")
    assert r.estado == "requiere_ocr", r.avisos
    assert "imagenes_no_extraidas:1" in r.avisos


def test_html_texto_e_imagen_parcial_sin_base64(falsos):
    html = (
        "<html><body><p>Texto largo del documento de prueba</p>"
        f'<img src="data:image/png;base64,{_png_b64()}"></body></html>'
    ).encode()
    r = convertir(html, "a.html")
    assert r.estado == "parcial", r.avisos
    assert "imagenes_no_extraidas:1" in r.avisos
    assert "[imagen]" in r.markdown and "base64" not in r.markdown


def test_docx_imagen_con_texto_se_cita(falsos, monkeypatch):
    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    r = convertir(_docx_con_imagen("Antes"), "a.docx")
    assert "> [imagen 1] Plano de planta escala 1:100 nivel 2" in r.markdown
    assert "ocr_imagenes:[1]" in r.avisos and r.estado == "ok"


def test_texto_corto_queda_marcador(falsos, monkeypatch):
    textos(monkeypatch, p1="ab")
    r = convertir(_docx_con_imagen("Antes"), "a.docx")
    assert "[imagen]" in r.markdown and "imagenes_no_extraidas:1" in r.avisos


def test_html_data_uri(falsos, monkeypatch):
    textos(monkeypatch, p1="Cuadro de cantidades partida 3.1")
    html = f'<html><body><img src="data:image/png;base64,{_png_b64()}"></body></html>'.encode()
    r = convertir(html, "a.html")
    assert "> [imagen 1] Cuadro de cantidades partida 3.1" in r.markdown
    assert r.estado == "ok"


def test_imagenes_ocr_cero_apaga(falsos, monkeypatch):
    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    r = convertir(_docx_con_imagen("Antes"), "a.docx", limites=Limites(imagenes_ocr=0))
    assert "[imagen]" in r.markdown and not any(a.startswith("ocr_imagenes") for a in r.avisos)


def test_plazo_deja_parcial_e_incompleto(monkeypatch):
    # En proceso: el tope del proceso hijo no corre aqui. Lo cubren
    # test_incrustadas.py::test_plazo_correo (imagenes lentas) y test_aislamiento.py::test_tiempo.
    # Reloj falso: el primer lote de OCR agota el plazo, sin depender de la carga de la maquina.
    reloj = {"valor": 0.0}
    monkeypatch.setattr(
        incrustadas, "time", types.SimpleNamespace(monotonic=lambda: reloj["valor"]))
    segundos_recibidos = []

    def falso_ocr_pdf(lote, paginas, *, segundos, trabajo):
        segundos_recibidos.append(segundos)
        reloj["valor"] += 100
        return {1: "Plano de planta escala 1:100 nivel 2"}

    monkeypatch.setattr(incrustadas.ocr, "_disponible_en", lambda restante: True)
    monkeypatch.setattr(incrustadas.ocr, "ocr_pdf", falso_ocr_pdf)

    r = markitdown_.convertir_docx(_docx_con_imagen("Texto", 25), Contexto(Limites(segundos=8)))

    assert segundos_recibidos == [8 - imagen._MARGEN_OCR]
    assert r.estado == "parcial", r.avisos
    assert "ocr_imagenes_incompleto" in r.avisos and "tiempo" not in r.avisos
    markdown = "\n".join(tramo.texto for tramo in r.tramos)
    assert "Texto" in markdown and "> [imagen 1] Plano de planta" in markdown


@pytest.mark.parametrize("rara", ["emf", "wmf", "svg", "corrupta", "vacia", "gigante"])
def test_imagen_rara_queda_marcador(falsos, monkeypatch, rara):
    from PIL import Image

    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    datos = {"emf": b"\x01\0\0\0" + bytes(36) + b" EMF", "wmf": b"\xd7\xcd\xc6\x9a",
             "svg": b"<svg/>", "corrupta": b"basura", "vacia": b""}
    buf = io.BytesIO()
    if rara == "gigante":
        Image.new("1", (7000, 7000)).save(buf, format="PNG")
    salida = io.BytesIO()
    with (zipfile.ZipFile(io.BytesIO(_docx_con_imagen("Cuerpo"))) as z,
          zipfile.ZipFile(salida, "w") as nuevo):
        for nombre in z.namelist():
            contenido = (datos.get(rara, buf.getvalue())
                         if nombre.startswith("word/media/") else z.read(nombre))
            nuevo.writestr(nombre, contenido)
    r = convertir(salida.getvalue(), "a.docx")
    assert r.estado in ("ok", "parcial") and "[imagen]" in r.markdown and "Cuerpo" in r.markdown
