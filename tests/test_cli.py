"""CLI `python -m docintake doctor`, ejecutada como subproceso con los binarios falsos como unico PATH
(los reales de la maquina no se ven)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from docintake import __version__, diagnosticar_ocr
from docintake.__main__ import _descarga_windows, _texto
from ocr_falso import GS_REAL_EN_PROGRAM_FILES, aislar, instalar_falsos, quitar, quitar_ghostscript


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


@pytest.mark.skipif(GS_REAL_EN_PROGRAM_FILES, reason="el subproceso ve el Ghostscript real de ProgramFiles")
def test_doctor_falta_sale_1_y_muestra_comando(bin_falso):
    quitar_ghostscript(bin_falso)
    r = _correr("doctor")
    assert r.returncode == 1, r.stderr
    assert any(ln.startswith("[missing]") and "ghostscript" in ln for ln in r.stdout.splitlines())
    assert "To install:" in r.stdout
    assert ("apt-get install" in r.stdout) or ("brew install" in r.stdout) or ("instalar-ocr.ps1" in r.stdout)


def test_doctor_osd_opcional_sale_2(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    r = _correr("doctor")
    assert r.returncode == 2, r.stderr
    assert any(ln.startswith("[optional]") and "osd" in ln for ln in r.stdout.splitlines())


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


def test_texto_windows_script_una_sola_vez(bin_falso):
    quitar(bin_falso, "tesseract")
    quitar(bin_falso, "ocrmypdf")
    quitar_ghostscript(bin_falso)
    texto = _texto(diagnosticar_ocr(sistema="windows"))
    # Una vez la URL del script de esta version, una vez su ejecucion y una vez el clon.
    url = f"https://raw.githubusercontent.com/jaarenasv/docintake/v{__version__}/scripts/instalar-ocr.ps1"
    assert texto.count(url) == 1
    assert texto.count(r"-File .\instalar-ocr.ps1") == 1
    assert texto.count(r"-File scripts\instalar-ocr.ps1") == 1
    assert texto.count("instalar-ocr.ps1") == 4  # URL, -OutFile, ejecucion y clon
    assert "Tls12" in texto and "-UseBasicParsing" in texto
    assert "Or manually:" in texto
    assert texto.count("winget install UB-Mannheim.TesseractOCR") == 1
    assert "pip install --user ocrmypdf" in texto
    assert "https://ghostscript.com/releases/gsdnld.html" in texto
    assert "(or manually" not in texto


def test_descarga_windows_igual_al_readme():
    # Lo que muestra doctor es lo mismo que dice el README (ambos idiomas tienen el mismo bloque).
    raiz = Path(__file__).resolve().parent.parent
    readme = (raiz / "README.md").read_text(encoding="utf-8")
    assert "\n".join(_descarga_windows()) + "\n" in readme


def test_doctor_windows_muestra_url_de_la_version(bin_falso):
    quitar(bin_falso, "tesseract")  # tesseract solo se busca en el PATH (no en ProgramFiles)
    r = _correr("doctor")
    url = f"/jaarenasv/docintake/v{__version__}/scripts/instalar-ocr.ps1"
    if os.name == "nt":
        assert r.stdout.count(url) == 1
    else:
        assert url not in r.stdout


def test_texto_linux_comandos_unicos(bin_falso):
    quitar(bin_falso, "tesseract")
    quitar(bin_falso, "ocrmypdf")
    texto = _texto(diagnosticar_ocr(sistema="linux"))
    assert texto.count("apt-get install") == 1
    assert "Or manually" not in texto
