"""CLI `python -m docintake doctor`, ejecutada como subproceso con los binarios falsos como unico PATH
(los reales de la maquina no se ven)."""

import json
import os
import subprocess
import sys

import pytest

from ocr_falso import aislar, instalar_falsos, quitar_ghostscript


@pytest.fixture
def bin_falso(tmp_path, monkeypatch):
    d = instalar_falsos(tmp_path, monkeypatch)
    aislar(d, tmp_path, monkeypatch)
    return d


def _correr(*args):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "docintake", *args],
        capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=120,
    )  # fmt: skip


def test_doctor_ok_sale_0(bin_falso):
    r = _correr("doctor")
    assert r.returncode == 0, r.stderr
    lineas = [ln for ln in r.stdout.splitlines() if ln.startswith("[ok]")]
    assert len(lineas) == 6
    for nombre in ("tesseract", "spa", "eng", "osd", "ocrmypdf", "ghostscript"):
        assert any(nombre in ln for ln in lineas), nombre
    assert "To install" not in r.stdout


def test_doctor_falta_sale_1_y_muestra_comando(bin_falso):
    quitar_ghostscript(bin_falso)
    r = _correr("doctor")
    assert r.returncode == 1, r.stderr
    assert any(ln.startswith("[falta]") and "ghostscript" in ln for ln in r.stdout.splitlines())
    assert "To install:" in r.stdout
    assert ("apt-get install" in r.stdout) or ("brew install" in r.stdout) or ("instalar-ocr.ps1" in r.stdout)


def test_doctor_osd_opcional_sale_2(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    r = _correr("doctor")
    assert r.returncode == 2, r.stderr
    assert any(ln.startswith("[opcional]") and "osd" in ln for ln in r.stdout.splitlines())


def test_doctor_json(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    r = _correr("doctor", "--json")
    j = json.loads(r.stdout)
    assert j["codigo"] == r.returncode == 2
    assert [c["nombre"] for c in j["componentes"]][0] == "tesseract"


def test_sin_subcomando_sale_64(bin_falso):
    r = _correr()
    assert r.returncode == 64
    assert "usage" in r.stderr.lower() and r.stdout == ""


def test_subcomando_desconocido_sale_64(bin_falso):
    r = _correr("nada")
    assert r.returncode == 64
    assert "usage" in r.stderr.lower()
