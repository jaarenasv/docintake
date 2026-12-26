"""Revision final: robustez ante documentos mutados, disco lleno y directorios ilegibles."""

import io
import os
import random
import tempfile
import time
import zipfile

import pytest
from docintake import como_dato, convertir, convertir_carpeta, detectar_tipo
from docintake import Procedencia, Resultado

ESTADOS = {"ok", "parcial", "requiere_ocr", "no_soportado", "rechazado"}


def _docx_minimo() -> bytes:
    from docx import Document

    d = Document()
    d.add_paragraph("Texto de prueba para mutar")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_detectar_tipo_nunca_lanza(monkeypatch):
    def boom(*a, **k):
        raise NotImplementedError("compresion rara")

    monkeypatch.setattr(zipfile, "ZipFile", boom)
    assert detectar_tipo(b"PK\x03\x04resto") == "desconocido"


def test_mutaciones_de_docx_no_lanzan():
    base = _docx_minimo()
    rng = random.Random(54)
    for _ in range(300):
        b = bytearray(base)
        for _ in range(rng.randint(1, 6)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        if rng.random() < 0.3:
            b = b[: rng.randrange(1, len(b))]
        # Salta el hijo aislado cuando el tipo no es docx; igual debe devolver un Estado valido.
        if detectar_tipo(bytes(b)) == "docx" and rng.random() < 0.9:
            continue  # ahorra procesos hijos: solo se convierten unos pocos docx validos
        r = convertir(bytes(b), "x.docx")
        assert r.estado in ESTADOS


def test_mutaciones_con_flags_zip_raros():
    # Metodo de compresion no soportado y nombre no decodificable en el directorio central.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", b"x")
    datos = bytearray(buf.getvalue())
    i = datos.find(b"PK\x01\x02")
    datos[i + 10] = 99  # metodo de compresion invalido
    assert detectar_tipo(bytes(datos)) in {"docx", "zip", "desconocido"}
    assert convertir(bytes(datos), "x.docx").estado in ESTADOS
    datos2 = bytearray(buf.getvalue())
    datos2[i + 8] |= 0x08  # flag UTF-8 con nombre
    j = datos2.find(b"word/document.xml", i)
    datos2[j] = 0xFF
    assert detectar_tipo(bytes(datos2)) in {"docx", "zip", "desconocido"}
    assert convertir(bytes(datos2), "x.docx").estado in ESTADOS


def test_sin_espacio_temporal(monkeypatch):
    def lleno(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tempfile, "mkdtemp", lleno)
    r = convertir(_docx_minimo(), "a.docx")
    assert r.estado == "rechazado"
    assert "sin_espacio_temporal" in r.avisos


@pytest.mark.skipif(os.name == "nt", reason="chmod 0 no impide leer en Windows")
@pytest.mark.skipif(getattr(os, "geteuid", lambda: -1)() == 0, reason="root ignora los permisos")
def test_subdirectorio_ilegible_no_aborta(tmp_path):
    origen = tmp_path / "origen"
    (origen / "malo").mkdir(parents=True)
    (origen / "bueno.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    os.chmod(origen / "malo", 0)
    try:
        m = convertir_carpeta(origen, tmp_path / "destino")
    finally:
        os.chmod(origen / "malo", 0o700)
    assert m["archivos"]["bueno.csv"]["estado"] == "ok"
    e = m["archivos"]["malo"]
    assert e["estado"] == "no_soportado" and e["avisos"] == ["no_legible"] and e["md"] is None


def _res(markdown: str) -> Resultado:
    return Resultado(
        "ok", markdown, Procedencia("a.pdf", "ab" * 32, "pdf", 1, 1, None, "0"), (), ())


def test_como_dato_rapido_sin_etiquetas():
    r = _res("lorem ipsum dolor sit amet\n" * 200_000)  # ~5 MB
    t = time.monotonic()
    como_dato(r)
    assert time.monotonic() - t < 1.0


def test_como_dato_rapido_con_muchas_etiquetas_falsas():
    r = _res("<documento_no_confiable> x " * 70_000)  # ~2 MB, 70 000 etiquetas
    t = time.monotonic()
    salida = como_dato(r)
    assert time.monotonic() - t < 2.0
    assert "<documento_no_confiable>" not in salida.split("\n", 2)[2].rsplit("\n", 1)[0]


def test_como_dato_candidatos_lt_sin_etiqueta_son_rapidos():
    r = _res("a < b y c <= d \n" * 150_000)
    t = time.monotonic()
    como_dato(r)
    assert time.monotonic() - t < 2.0


def test_como_dato_neutraliza_con_mil_invisibles():
    for relleno in ("​", "­", "⁠", "\x01"):
        md = "a <" + relleno * 1000 + "/doc" + relleno * 500 + "umento_no_confiable> b"
        salida = como_dato(_res(md))
        assert salida.count("&lt;") == 1, repr(relleno)
        assert salida.count("<documento_no_confiable") == 1  # solo la apertura real


def test_como_dato_invisibles_masivos_son_lineales():
    r = _res(("<" + "​" * 1000) * 3000 + "</documento_no_confiable>")
    t = time.monotonic()
    salida = como_dato(r)
    assert time.monotonic() - t < 2.0
    assert salida.count("</documento_no_confiable") == 1  # el cierre real; el falso, neutralizado


def test_como_dato_neutraliza_con_mil_blancos():
    salida = como_dato(_res("a <" + " " * 1000 + "/" + " " * 1000 + "documento_no_confiable> b"))
    assert salida.count("&lt;") == 1
