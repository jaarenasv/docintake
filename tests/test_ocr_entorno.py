"""Firmas digitales, osd opcional, cache de idiomas y obligatoriedad del OCR real."""

import json

import docintake
from docintake import convertir, ocr_disponible
from docintake import ocr as modocr
from fixtures import pdf_escaneado
from ocr_falso import aislar, quitar_ghostscript
from ocr_falso import textos as _textos
from ocr_real import marca_ocr_real


def _argv(monkeypatch, tmp_path):
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FALSO_REGISTRO", str(reg))
    _textos(monkeypatch, p1="texto leido por el ocr de la pagina uno")
    r = convertir(pdf_escaneado(["hola"]), "a.pdf")
    assert r.estado == "ok", r.avisos
    return json.loads(reg.read_text())["argv"]


def test_ocrmypdf_recibe_invalidate_digital_signatures(falsos, monkeypatch, tmp_path):
    assert "--invalidate-digital-signatures" in _argv(monkeypatch, tmp_path)


def test_con_osd_se_endereza(falsos, monkeypatch, tmp_path):
    assert "--rotate-pages" in _argv(monkeypatch, tmp_path)


def test_sin_osd_se_omite_rotate_pages(falsos, monkeypatch, tmp_path):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    argv = _argv(monkeypatch, tmp_path)
    assert "--rotate-pages" not in argv
    assert ocr_disponible()


def test_ocr_disponible_exportada():
    assert "ocr_disponible" in docintake.__all__


def test_idiomas_se_consultan_una_vez_por_path(falsos, monkeypatch, tmp_path):
    conteo = tmp_path / "conteo"
    monkeypatch.setenv("FALSO_CONTEO", str(conteo))
    modocr._idiomas.cache_clear()
    for _ in range(5):
        assert ocr_disponible()
    assert conteo.read_text() == "x"


def test_idiomas_se_reconsultan_si_cambia_tessdata_prefix(falsos, monkeypatch, tmp_path):
    # El instalador cambia TESSDATA_PREFIX: la cache no debe ocultar los idiomas nuevos.
    conteo = tmp_path / "conteo"
    monkeypatch.setenv("FALSO_CONTEO", str(conteo))
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    modocr._idiomas.cache_clear()
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,osd")
    assert not ocr_disponible()
    assert not ocr_disponible()
    assert conteo.read_text() == "x"
    td = tmp_path / "td"
    (td / "configs").mkdir(parents=True)
    for nombre in ("hocr", "txt"):
        (td / "configs" / nombre).write_text("x")
    monkeypatch.setenv("TESSDATA_PREFIX", str(td))
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,osd,spa")
    assert ocr_disponible()
    assert conteo.read_text() == "xx"


def test_version_de_ocrmypdf_solo_se_consulta_sin_ghostscript_y_una_vez(
    falsos, monkeypatch, tmp_path
):
    conteo = tmp_path / "conteo"
    monkeypatch.setenv("FALSO_CONTEO_VERSION", str(conteo))
    monkeypatch.setenv("FALSO_VERSION_OCRMYPDF", "17.16.0")
    aislar(falsos, tmp_path, monkeypatch)
    modocr._sin_ghostscript.cache_clear()
    assert ocr_disponible()
    assert not conteo.exists()
    quitar_ghostscript(falsos)
    for _ in range(3):
        assert ocr_disponible()
    assert conteo.read_text() == "x"


def test_sondeo_corto_de_version_no_queda_en_cache(falsos, monkeypatch, tmp_path):
    aislar(falsos, tmp_path, monkeypatch)
    quitar_ghostscript(falsos)
    monkeypatch.setenv("FALSO_VERSION_OCRMYPDF", "17.16.0")
    modocr._sin_ghostscript.cache_clear()
    assert modocr._disponible_en(0.001) is None
    assert ocr_disponible()


def test_marca_ocr_real():
    assert marca_ocr_real(obligatorio=False, disponible=False).name == "skip"
    m = marca_ocr_real(obligatorio=True, disponible=False)
    assert m.name == "usefixtures" and m.args == ("ocr_obligatorio_ausente",)
    assert marca_ocr_real(obligatorio=True, disponible=True).args == (False,)


def test_fixture_obligatoria_falla():
    import pytest
    from conftest import ocr_obligatorio_ausente

    with pytest.raises(pytest.fail.Exception):
        ocr_obligatorio_ausente.__wrapped__()
