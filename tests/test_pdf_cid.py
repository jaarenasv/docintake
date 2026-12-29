"""PDF con letras que su fuente no permite traducir a Unicode: pdfplumber las da como `(cid:N)`."""

import json

from docintake import Limites, convertir
from ocr_falso import textos as _textos

LEGIBLE = "texto legible de la pagina con mas de veinte letras"


def _pdf(*paginas: tuple[str, int]) -> bytes:
    """Cada pagina: (texto en Helvetica, cuantos caracteres sin traduccion en otra fuente)."""
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Rara /Encoding /Identity-H "
        b"/DescendantFonts [5 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Rara /DW 600 /FontDescriptor 6 0 R "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
        b"<< /Type /FontDescriptor /FontName /Rara /Flags 4 /FontBBox [0 0 600 700] "
        b"/ItalicAngle 0 /Ascent 700 /Descent 0 /CapHeight 700 /StemV 80 >>",
    ]
    hijos = []
    for texto, raros in paginas:
        cids = "".join(f"{i % 40 + 1:04X}" for i in range(raros))
        cuerpo = f"BT /F1 10 Tf 50 700 Td ({texto}) Tj ET\n"
        if cids:
            cuerpo += f"BT /F2 10 Tf 50 650 Td <{cids}> Tj ET\n"
        n = len(objetos) + 1
        hijos.append(f"{n} 0 R")
        objetos.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {n + 1} 0 R "
            "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>".encode())
        objetos.append(f"<< /Length {len(cuerpo)} >>\nstream\n{cuerpo}endstream".encode())
    objetos[1] = f"<< /Type /Pages /Kids [{' '.join(hijos)}] /Count {len(hijos)} >>".encode()
    salida, posiciones = b"%PDF-1.4\n", []
    for i, obj in enumerate(objetos, 1):
        posiciones.append(len(salida))
        salida += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(salida)
    salida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    salida += b"".join(b"%010d 00000 n \n" % p for p in posiciones)
    salida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objetos) + 1, xref)
    return salida


def _sin_ocr(tmp_path, monkeypatch):
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setenv("PATH", str(vacio))


def test_sin_letras_raras_no_avisa(tmp_path, monkeypatch):
    _sin_ocr(tmp_path, monkeypatch)
    r = convertir(_pdf((LEGIBLE, 0)), "a.pdf")
    assert r.estado == "ok" and r.avisos == ()


def test_pocas_avisan_y_no_van_a_ocr(falsos, monkeypatch, tmp_path):
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    r = convertir(_pdf((LEGIBLE, 0), (LEGIBLE, 19)), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "texto_ilegible:[2]" in r.avisos
    assert not reg.exists()
    assert LEGIBLE in r.markdown


def test_muchas_sin_ocr_salen_parcial_con_lo_legible(tmp_path, monkeypatch):
    _sin_ocr(tmp_path, monkeypatch)
    r = convertir(_pdf((LEGIBLE, 0), (LEGIBLE, 20)), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "texto_ilegible:[2]" in r.avisos and "ocr_no_disponible" in r.avisos
    assert not any(a.startswith("paginas_sin_texto") for a in r.avisos)
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:2"]


def test_muchas_con_ocr_se_reemplazan(falsos, monkeypatch):
    leido = LEGIBLE + " y ademas lo que antes no se podia leer"
    _textos(monkeypatch, p2=leido)
    r = convertir(_pdf((LEGIBLE, 0), (LEGIBLE, 200)), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "ocr:[2]" in r.avisos
    assert not any(a.startswith("texto_ilegible") for a in r.avisos)
    assert leido in r.markdown and "(cid:" not in r.markdown


def test_ocr_que_lee_menos_que_lo_legible_no_reemplaza(falsos, monkeypatch):
    # `(cid:N)` no cuenta como texto leido: solo se comparan las letras legibles.
    _textos(monkeypatch, p1="poco texto leido por ocr")
    r = convertir(_pdf((LEGIBLE, 200)), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "texto_ilegible:[1]" in r.avisos
    assert LEGIBLE in r.markdown


def test_ocr_fallido_conserva_el_texto(falsos, monkeypatch):
    monkeypatch.setenv("FALSO_FALLA", "1")
    r = convertir(_pdf((LEGIBLE, 50)), "a.pdf")
    assert r.estado == "parcial", r.avisos
    assert "ocr_fallido" in r.avisos and "texto_ilegible:[1]" in r.avisos
    assert LEGIBLE in r.markdown


def test_sin_tiempo_para_el_ocr_no_rechaza_el_documento(falsos, monkeypatch):
    # Antes de este aviso el documento salia completo: el OCR es una mejora, no puede perderlo.
    monkeypatch.setenv("FALSO_DEMORA", "60")
    r = convertir(_pdf((LEGIBLE, 50)), "a.pdf", limites=Limites(segundos=12))
    assert r.estado == "parcial", r.avisos
    assert "ocr_incompleto" in r.avisos and "texto_ilegible:[1]" in r.avisos
    assert LEGIBLE in r.markdown


def test_van_a_ocr_por_tandas_de_tres(falsos, monkeypatch, tmp_path):
    # Si el tiempo se acaba a mitad de un libro, se conservan las tandas ya leidas.
    leido = LEGIBLE + " y ademas lo que antes no se podia leer"
    _textos(monkeypatch, **{f"p{n}": leido for n in range(1, 5)})
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    r = convertir(_pdf(*[(LEGIBLE, 30)] * 4), "a.pdf")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1,2,3,4]" in r.avisos
    argv = json.loads(reg.read_text())["argv"]  # la ultima llamada
    assert argv[argv.index("--pages") + 1] == "4"


def test_primero_las_paginas_con_mas_letras_sin_traducir(falsos, monkeypatch, tmp_path):
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    convertir(_pdf((LEGIBLE, 30), (LEGIBLE, 90), (LEGIBLE, 60), (LEGIBLE, 40)), "a.pdf")
    argv = json.loads(reg.read_text())["argv"]  # la ultima tanda: la menos danada
    assert argv[argv.index("--pages") + 1] == "1"
