"""OCR de paginas escaneadas: orquestacion con ocrmypdf/tesseract falsos (generados aqui) y
pruebas con los binarios reales (se saltan si no estan instalados)."""

import json
import os
import time

import pytest
from docintake import Limites, convertir, ocr_disponible

from ocr_real import requiere_ocr_real
from ocr_falso import GS_REAL_EN_PROGRAM_FILES, aislar, quitar_ghostscript
from ocr_falso import textos as _textos
from fixtures import VECTOR, pdf_con_vectores, pdf_escaneado, pdf_sintetico
from procesos import esperar_muertos


def test_ocr_lee_pagina_escaneada(falsos, monkeypatch):
    _textos(monkeypatch, p2="texto leido por el ocr de la pagina dos")
    r = convertir(pdf_sintetico(["texto alfa uno", None, "texto gamma tres"]), "a.pdf")
    assert r.estado == "ok"
    assert "ocr:[2]" in r.avisos
    assert not any(a.startswith("paginas_sin_texto") for a in r.avisos)
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:2", "pagina:3"]
    assert "texto leido por el ocr de la pagina dos" in r.markdown


def test_ocr_lee_poco(falsos, monkeypatch):
    _textos(monkeypatch, p2="ab 12")
    r = convertir(pdf_sintetico(["texto alfa uno", None, "texto gamma tres"]), "a.pdf")
    assert r.estado == "parcial"
    assert "paginas_sin_texto:[2]" in r.avisos
    assert not any(a.startswith("ocr:") for a in r.avisos)
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:3"]


def test_ocr_no_disponible(tmp_path, monkeypatch):
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setenv("PATH", str(vacio))
    r = convertir(pdf_sintetico(["texto alfa uno", None]), "a.pdf")
    assert r.estado == "parcial"
    assert "ocr_no_disponible" in r.avisos and "paginas_sin_texto:[2]" in r.avisos
    r = convertir(pdf_sintetico([None, None]), "a.pdf")
    assert r.estado == "requiere_ocr" and "ocr_no_disponible" in r.avisos


def test_ocr_disponible_exige_ghostscript(falsos, monkeypatch, tmp_path):
    aislar(falsos, tmp_path, monkeypatch)
    assert ocr_disponible() is True
    quitar_ghostscript(falsos)
    assert ocr_disponible() is False
    if GS_REAL_EN_PROGRAM_FILES:
        pytest.skip(
            "el trabajador de convertir es otro proceso y ve el Ghostscript real de ProgramFiles")
    r = convertir(pdf_sintetico([None]), "a.pdf")
    assert r.estado == "requiere_ocr" and "ocr_no_disponible" in r.avisos


def test_ocr_sin_ghostscript_con_ocrmypdf_17(falsos, monkeypatch, tmp_path):
    # Desde la 17.0.0, ocrmypdf rasteriza con pypdfium2 y `--output-type pdf` no usa Ghostscript.
    aislar(falsos, tmp_path, monkeypatch)
    quitar_ghostscript(falsos)
    monkeypatch.setenv("FALSO_VERSION_OCRMYPDF", "17.0.0")
    assert ocr_disponible() is True
    _textos(monkeypatch, p1="texto leido por el ocr de la pagina uno")
    r = convertir(pdf_sintetico([None]), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos


def test_ocr_fallido_no_lanza(falsos, monkeypatch):
    monkeypatch.setenv("FALSO_FALLA", "1")
    r = convertir(pdf_sintetico(["texto alfa uno", None]), "a.pdf")
    assert r.estado == "parcial"
    assert "ocr_fallido" in r.avisos and "paginas_sin_texto:[2]" in r.avisos


def test_ocr_tiempo_mata_el_grupo(falsos, monkeypatch, tmp_path):
    pids = tmp_path / "pids.txt"
    monkeypatch.setenv("FALSO_DORMIR", "1")
    monkeypatch.setenv("FALSO_PIDS", str(pids))
    t = time.monotonic()
    r = convertir(pdf_sintetico(["texto alfa uno", None]), "a.pdf", limites=Limites(segundos=8))
    assert r.estado == "rechazado" and "tiempo" in r.avisos
    assert time.monotonic() - t < 30
    assert pids.exists(), "el ocrmypdf falso no llego a correr"
    vivos = [int(p) for p in pids.read_text().split()]
    assert len(vivos) == 2
    assert esperar_muertos(vivos) == [], "quedaron procesos hijos vivos"


def test_ocr_no_toca_el_original(falsos, monkeypatch):
    _textos(monkeypatch, p2="texto leido por el ocr de la pagina dos")
    datos = pdf_sintetico(["texto alfa uno", None])
    antes = bytes(datos)
    convertir(datos, "a.pdf")
    assert datos == antes


def test_ocr_vectorial_no_va_a_ocr(falsos, monkeypatch, tmp_path):
    pids = tmp_path / "pids.txt"
    monkeypatch.setenv("FALSO_DORMIR", "1")  # si se llamara a ocrmypdf, dejaria el archivo
    monkeypatch.setenv("FALSO_PIDS", str(pids))
    r = convertir(pdf_con_vectores(["texto alfa uno", VECTOR]), "a.pdf")
    assert r.estado == "parcial" and "paginas_sin_texto:[2]" in r.avisos
    assert not any(a.startswith("ocr") for a in r.avisos)
    assert not pids.exists()


def test_ocr_solo_paginas_dentro_del_tope(falsos, monkeypatch):
    _textos(monkeypatch, p2="texto leido por el ocr de la pagina dos")
    r = convertir(pdf_sintetico(["texto alfa uno", None, None, None]), "a.pdf",
                  limites=Limites(pdf_paginas=2))  # fmt: skip
    assert "ocr:[2]" in r.avisos and "paginas_truncadas:4" in r.avisos
    assert r.estado == "parcial"





@requiere_ocr_real
def test_ocr_real_pdf_escaneado():
    t = time.monotonic()
    r = convertir(
        pdf_escaneado(
            ["Presupuesto de construcción\nhormigón armado", "Cantidad total\nfundación"]),
        "a.pdf",
    )
    print(f"OCR real 2 paginas: {time.monotonic() - t:.1f}s")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1,2]" in r.avisos
    bajo = r.markdown.lower()
    for palabra in ("presupuesto", "hormig", "cantidad", "total"):
        assert palabra in bajo


@requiere_ocr_real
def test_ocr_real_pagina_vacia():
    r = convertir(pdf_escaneado(["Presupuesto de construcción\nhormigón armado", ""]), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "ocr:[1]" in r.avisos and "paginas_sin_texto:[2]" in r.avisos


def _pdf_imagen_con_pie() -> bytes:
    """Pagina 2 con imagen y una capa de texto minima (un numero de pagina)."""
    import io

    from fixtures import _png_pequeno
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    pdf.add_page()
    pdf.cell(text="texto alfa uno")
    pdf.add_page()
    pdf.image(io.BytesIO(_png_pequeno()), x=20, y=20, w=60)
    pdf.set_y(270)
    pdf.cell(text="2")
    return bytes(pdf.output())


def test_ocr_reemplaza_el_texto_minimo_de_la_pagina(falsos, monkeypatch):
    _textos(monkeypatch, p2="texto leido por el ocr de la pagina dos")
    r = convertir(_pdf_imagen_con_pie(), "a.pdf")
    refs = [b.ref for b in r.bloques]
    assert refs == ["pagina:1", "pagina:2"], refs
    assert "ocr:[2]" in r.avisos
    assert "texto leido por el ocr de la pagina dos" in r.markdown


def test_ocr_tiempo_compartido_en_el_correo(falsos, monkeypatch, tmp_path):
    from test_eml import _adjuntar, _correo

    monkeypatch.setenv("FALSO_DORMIR", "1")
    monkeypatch.setenv("FALSO_PIDS", str(tmp_path / "pids.txt"))
    m = _correo()
    for i in (1, 2):
        _adjuntar(m, pdf_sintetico(["texto alfa uno", None]), f"e{i}.pdf", "application/pdf")
    t = time.monotonic()
    r = convertir(bytes(m), "c.eml", limites=Limites(segundos=10))
    assert r.estado == "parcial", (r.estado, r.avisos)
    assert "adjunto:1:tiempo" in r.avisos and "adjunto:2:tiempo" in r.avisos
    assert time.monotonic() - t < 15


@requiere_ocr_real
def test_ocr_real_pdf_escaneado_rotado():
    """Pagina escaneada de lado (texto girado 90 grados): --rotate-pages la endereza."""
    import io

    from fixtures import _fuente_ocr
    from fpdf import FPDF
    from PIL import Image, ImageDraw

    # La deteccion de orientacion de Tesseract necesita varias lineas de texto.
    lineas = ["Presupuesto de construcción", "hormigón armado para fundación",
              "cantidad total de cemento y fierro", "obra civil edificio de oficinas",
              "partida de excavación y relleno", "estructura de muros y losas",
              "terminaciones interiores y pintura", "instalación eléctrica y sanitaria",
              "revisión de planos y especificaciones",
              "programa de trabajo y recepción final"]  # fmt: skip
    img = Image.new("RGB", (1600, 1100), "white")
    dib = ImageDraw.Draw(img)
    for i, linea in enumerate(lineas):
        dib.text((60, 40 + i * 100), linea, fill="black", font=_fuente_ocr())
    buf = io.BytesIO()
    img.rotate(90, expand=True).save(buf, format="PNG")
    pdf = FPDF()
    pdf.add_page()
    pdf.image(buf, x=5, y=3, w=200)
    r = convertir(bytes(pdf.output()), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "presupuesto" in r.markdown.lower()


# --- PDF con contrasena de apertura: OCR sobre una copia descifrada privada ---

CLAVE = "clave-ultra-secreta-987"


def _tmp_aislado(tmp_path, monkeypatch):
    import tempfile

    d = tmp_path / "tmpdir"
    d.mkdir()
    monkeypatch.setenv("TMPDIR", str(d))
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


@requiere_ocr_real
def test_ocr_real_pdf_con_contrasena():
    datos = pdf_escaneado(["Presupuesto de construcción\nhormigón armado"], clave=CLAVE)
    r = convertir(datos, "a.pdf", contrasena=CLAVE)
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos
    assert "presupuesto" in r.markdown.lower()


def test_ocr_contrasena_no_aparece_en_argv_ni_logs(falsos, monkeypatch, tmp_path, caplog):
    import logging

    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    _textos(monkeypatch, p1="texto leido por el ocr de la pagina uno")
    with caplog.at_level(logging.DEBUG):
        r = convertir(pdf_escaneado(["hola"], clave=CLAVE), "a.pdf", contrasena=CLAVE)
    assert r.estado == "ok", r.avisos  # el falso abre la entrada SIN clave: llego descifrada
    assert "ocr:[1]" in r.avisos
    registro = json.loads(reg.read_text())
    assert CLAVE not in " ".join(registro["argv"])
    assert CLAVE not in caplog.text
    assert CLAVE not in " ".join(r.avisos) and CLAVE not in json.dumps(r.to_json())


@pytest.mark.skipif(os.name == "nt", reason="modos POSIX 0o600/0o700")
def test_ocr_copia_descifrada_es_privada(falsos, monkeypatch, tmp_path):
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    _textos(monkeypatch, p1="texto leido por el ocr de la pagina uno")
    convertir(pdf_escaneado(["hola"], clave=CLAVE), "a.pdf", contrasena=CLAVE)
    registro = json.loads(reg.read_text())
    assert registro["modo"] == 0o600
    assert registro["modo_dir"] == 0o700


def test_ocr_no_deja_temporales_normal(falsos, monkeypatch, tmp_path):
    d = _tmp_aislado(tmp_path, monkeypatch)
    _textos(monkeypatch, p1="texto leido por el ocr de la pagina uno")
    convertir(pdf_escaneado(["hola"], clave=CLAVE), "a.pdf", contrasena=CLAVE)
    assert list(d.iterdir()) == []


def test_ocr_no_deja_temporales_por_tiempo(falsos, monkeypatch, tmp_path):
    d = _tmp_aislado(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_DORMIR", "1")
    monkeypatch.setenv("FALSO_PIDS", str(tmp_path / "pids.txt"))
    r = convertir(pdf_escaneado(["hola"], clave=CLAVE), "a.pdf", contrasena=CLAVE,
                  limites=Limites(segundos=6))  # fmt: skip
    assert r.estado == "rechazado" and "tiempo" in r.avisos
    assert list(d.iterdir()) == []


def test_trabajo_del_padre_se_borra_si_el_hijo_muere_a_sigkill(monkeypatch, tmp_path):
    """El hijo no alcanza a limpiar (SIGKILL del padre al vencer): limpia el padre."""
    import conversores_prueba as cp
    from docintake import registro

    d = _tmp_aislado(tmp_path, monkeypatch)
    monkeypatch.setitem(registro._CONVERSORES, "csv", cp.dormir_con_trabajo)
    r = convertir(b"a,b\n1,2\n", "a.csv", limites=Limites(segundos=3))
    assert r.estado == "rechazado" and "tiempo" in r.avisos
    assert list(d.iterdir()) == []


@requiere_ocr_real
@pytest.mark.parametrize("clave", [None, CLAVE])
def test_ocr_real_tiempo_no_deja_intermedios_de_ocrmypdf(monkeypatch, tmp_path, clave):
    """ocrmypdf crea su propio ocrmypdf.io.* en TMPDIR y, muerto a SIGKILL, no lo limpia: su TMPDIR
    debe ser el directorio privado que borra el padre (incluida la copia descifrada)."""
    d = _tmp_aislado(tmp_path, monkeypatch)
    datos = pdf_escaneado(["Presupuesto de construcción\nhormigón armado"] * 25, clave=clave)
    r = convertir(datos, "a.pdf", contrasena=clave, limites=Limites(segundos=6))
    assert r.estado == "rechazado" and "tiempo" in r.avisos, r.avisos
    assert list(d.iterdir()) == []


SELLO = "Firmado digitalmente por Fulano de Tal"


def _sin_binarios(tmp_path, monkeypatch):
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setenv("PATH", str(vacio))


def test_pagina_imagen_grande_con_texto_sin_ocr_va_a_sin_texto(tmp_path, monkeypatch):
    from fixtures import pdf_pagina_escaneada_con_sello

    _sin_binarios(tmp_path, monkeypatch)
    r = convertir(pdf_pagina_escaneada_con_sello("Presupuesto de obra"), "a.pdf")
    # Unica pagina y sin OCR: lo extraido se entrega y la pagina consta como no leida.
    assert r.estado == "parcial", r.avisos
    assert "ocr_no_disponible" in r.avisos and "paginas_sin_texto:[1]" in r.avisos
    assert SELLO in r.markdown


def test_escaneo_con_capa_de_texto_conserva_todo_si_el_ocr_falla(falsos, monkeypatch):
    from fixtures import pdf_pagina_escaneada_con_sello

    monkeypatch.setenv("FALSO_FALLA", "1")
    r = convertir(pdf_pagina_escaneada_con_sello("Presupuesto de obra"), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "ocr_fallido" in r.avisos and "paginas_sin_texto:[1]" in r.avisos
    assert SELLO in r.markdown


def test_pagina_imagen_grande_con_texto_parcial_sin_ocr(tmp_path, monkeypatch):
    import io

    from fixtures import pdf_pagina_escaneada_con_sello
    from pypdfium2 import PdfDocument

    _sin_binarios(tmp_path, monkeypatch)
    doc = PdfDocument(pdf_sintetico(["texto alfa uno beta gamma"]))
    doc.import_pages(PdfDocument(pdf_pagina_escaneada_con_sello("Presupuesto de obra")))
    buf = io.BytesIO()
    doc.save(buf)
    r = convertir(buf.getvalue(), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "paginas_sin_texto:[2]" in r.avisos and "ocr_no_disponible" in r.avisos
    # El texto del sello extraido se conserva aunque la pagina conste como no leida.
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:2"]


def test_pagina_imagen_grande_ocr_reemplaza_si_lee_mas(falsos, monkeypatch):
    from fixtures import pdf_pagina_escaneada_con_sello

    _textos(monkeypatch, p1="texto leido por el ocr de toda la pagina escaneada")
    r = convertir(pdf_pagina_escaneada_con_sello("Presupuesto de obra"), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos
    assert "texto leido por el ocr" in r.markdown and SELLO not in r.markdown
    assert [b.ref for b in r.bloques] == ["pagina:1"]


def test_pagina_imagen_grande_ocr_conserva_texto_si_lee_menos(falsos, monkeypatch):
    from fixtures import pdf_pagina_escaneada_con_sello

    _textos(monkeypatch, p1="ab")
    r = convertir(pdf_pagina_escaneada_con_sello("Presupuesto de obra"), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert SELLO in r.markdown
    assert not any(a.startswith("ocr:") for a in r.avisos)


@requiere_ocr_real
def test_ocr_real_escaneo_con_sello_de_texto():
    from fixtures import pdf_pagina_escaneada_con_sello

    r = convertir(
        pdf_pagina_escaneada_con_sello(
            "Presupuesto de construcción\nhormigón armado\ncantidad total"),
        "a.pdf",
    )
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos
    bajo = r.markdown.lower()
    for palabra in ("presupuesto", "hormig", "cantidad"):
        assert palabra in bajo
