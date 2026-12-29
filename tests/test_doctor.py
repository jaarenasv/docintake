"""Diagnostico del OCR con binarios falsos (tesseract, ocrmypdf y Ghostscript generados aqui).

El PATH queda solo con los falsos y `ProgramFiles` apunta a una carpeta vacia: un Tesseract o un
Ghostscript reales instalados en la maquina no cambian el resultado."""

import json
import os
import sys
import time

import pytest

import docintake
from docintake import Componente, Diagnostico, diagnosticar, diagnosticar_ocr, ocr_disponible
from docintake import doctor
from ocr_falso import aislar, instalar_falsos, instalar_gs, quitar, quitar_ghostscript

windows = pytest.mark.skipif(os.name != "nt", reason="solo Windows")


@pytest.fixture
def bin_falso(tmp_path, monkeypatch):
    d = instalar_falsos(tmp_path, monkeypatch)
    aislar(d, tmp_path, monkeypatch)
    return d


def _por_nombre(d: Diagnostico) -> dict[str, Componente]:
    return {c.nombre: c for c in d.componentes}


def test_todo_presente_codigo_0(bin_falso):
    d = diagnosticar_ocr()
    assert [c.nombre for c in d.componentes] == [
        "tesseract", "spa", "eng", "osd", "ocrmypdf", "ghostscript"]
    assert all(c.estado == "ok" for c in d.componentes), d
    assert all(c.comando is None for c in d.componentes)
    assert d.codigo == 0


def test_falta_osd_codigo_2(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    d = diagnosticar_ocr()
    assert d.codigo == 2
    assert _por_nombre(d)["osd"].estado == "opcional_falta"


def test_falta_spa_codigo_1(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,osd")
    d = diagnosticar_ocr()
    assert d.codigo == 1
    assert _por_nombre(d)["spa"].estado == "falta"
    assert _por_nombre(d)["spa"].comando


def test_falta_ghostscript_codigo_1(bin_falso):
    quitar_ghostscript(bin_falso)
    d = diagnosticar_ocr()
    assert d.codigo == 1
    gs = _por_nombre(d)["ghostscript"]
    assert gs.estado == "falta" and gs.comando


def test_ghostscript_opcional_con_ocrmypdf_17(bin_falso, monkeypatch):
    quitar_ghostscript(bin_falso)
    monkeypatch.setenv("FALSO_VERSION_OCRMYPDF", "17.0.0")
    d = diagnosticar_ocr()
    gs = _por_nombre(d)["ghostscript"]
    assert gs.estado == "opcional_falta" and "not needed" in gs.detalle
    assert gs.comando is None  # nada que instalar
    assert d.codigo == 0
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    assert diagnosticar_ocr().codigo == 2


@pytest.mark.parametrize("texto, basta", [
    ("17.0.0", True), ("17.16.1", True), ("18.0", True), ("ocrmypdf 17.2.0", True),
    ("17.0.0b1", False), ("16.13.0", False), ("", False), ("basura", False),
    ("17.1.0.dev3+g123", True), ("17.0", True), ("17.0.0rc1", False), ("17.1.0b1", True),
])
def test_version_de_ocrmypdf_que_no_necesita_ghostscript(texto, basta):
    assert doctor._version_sin_ghostscript(texto) is basta


@windows
@pytest.mark.parametrize("variable, resto", [("ProgramFiles", ""), ("LOCALAPPDATA", "Programs")])
def test_tesseract_instalado_fuera_del_path(bin_falso, tmp_path, monkeypatch, variable, resto):
    quitar(bin_falso, "tesseract")
    base = tmp_path / "otra"
    carpeta = base / resto / "Tesseract-OCR"
    carpeta.mkdir(parents=True)
    (carpeta / "tesseract.exe").write_bytes(b"")
    monkeypatch.setenv(variable, str(base))
    d = diagnosticar_ocr()
    t = _por_nombre(d)["tesseract"]
    assert t.estado == "falta" and d.codigo == 1
    assert "not in PATH" in t.detalle and str(carpeta) in t.detalle
    assert t.comando == f"add {carpeta} to PATH"


def test_falta_ocrmypdf_codigo_1(bin_falso):
    quitar(bin_falso, "ocrmypdf")
    d = diagnosticar_ocr()
    assert d.codigo == 1
    assert _por_nombre(d)["ocrmypdf"].estado == "falta"


def test_sin_tesseract_idiomas_faltan(bin_falso):
    quitar(bin_falso, "tesseract")
    c = _por_nombre(d := diagnosticar_ocr())
    assert [c[n].estado for n in ("tesseract", "spa", "eng", "osd")] == [
        "falta", "falta", "falta", "opcional_falta",
    ]  # fmt: skip
    assert d.codigo == 1


def test_comando_por_sistema(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,osd")
    spa = _por_nombre(diagnosticar_ocr(sistema="linux"))["spa"].comando
    assert "apt-get install" in spa and "tesseract-ocr-spa" in spa
    spa = _por_nombre(diagnosticar_ocr(sistema="macos"))["spa"].comando
    assert "brew install" in spa and "tesseract-lang" in spa
    d = diagnosticar_ocr(sistema="windows")
    assert d.sistema == "windows"
    assert "instalar-ocr.ps1" in _por_nombre(d)["spa"].comando


def test_comando_windows_tiene_equivalente_manual(bin_falso):
    quitar(bin_falso, "tesseract")
    quitar(bin_falso, "ocrmypdf")
    quitar_ghostscript(bin_falso)
    c = _por_nombre(diagnosticar_ocr(sistema="windows"))
    assert "winget install UB-Mannheim.TesseractOCR" in c["tesseract"].comando
    assert "pip install --user ocrmypdf" in c["ocrmypdf"].comando
    assert "https://ghostscript.com/releases/gsdnld.html" in c["ghostscript"].comando
    assert all("instalar-ocr.ps1" in c[n].comando for n in ("tesseract", "ocrmypdf", "ghostscript"))


def test_sistema_invalido_lanza():
    with pytest.raises(ValueError):
        diagnosticar_ocr(sistema="beos")


@windows
def test_ghostscript_windows_nombres(bin_falso):
    quitar(bin_falso, "gs")
    assert not (bin_falso / "gs.cmd").exists() and (bin_falso / "gswin64c.cmd").exists()
    assert "gswin64c" in (doctor._ghostscript() or "").lower()
    d = diagnosticar_ocr()
    assert _por_nombre(d)["ghostscript"].estado == "ok"
    assert d.codigo == 0


@windows
@pytest.mark.parametrize("nombre", ["gswin32c", "gs"])
def test_ghostscript_windows_sin_gswin64c_falta(bin_falso, nombre):
    # ocrmypdf en Windows solo ejecuta gswin64c: gswin32c o gs no le sirven.
    quitar_ghostscript(bin_falso)
    instalar_gs(bin_falso, nombre)
    assert doctor._ghostscript() is None
    assert ocr_disponible() is False
    d = diagnosticar_ocr()
    gs = _por_nombre(d)["ghostscript"]
    assert gs.estado == "falta" and "gswin64c" in gs.detalle and nombre in gs.detalle
    assert d.codigo == 1


@windows
def test_ghostscript_en_program_files_el_mas_nuevo(bin_falso, tmp_path, monkeypatch):
    quitar_ghostscript(bin_falso)
    pf = tmp_path / "pf2"
    for version in ("gs9.56.1", "gs10.04.0", "gs10.2.1"):
        b = pf / "gs" / version / "bin"
        b.mkdir(parents=True)
        (b / "gswin64c.exe").write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(pf))
    assert doctor._ghostscript() == str(pf / "gs" / "gs10.04.0" / "bin" / "gswin64c.exe")


def test_ghostscript_fuera_de_windows_no_mira_program_files(bin_falso, tmp_path, monkeypatch):
    quitar_ghostscript(bin_falso)
    b = tmp_path / "pf3" / "gs" / "gs10.04.0" / "bin"
    b.mkdir(parents=True)
    (b / "gswin64c.exe").write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf3"))
    monkeypatch.setattr(doctor, "_en_windows", lambda: False)
    assert doctor._ghostscript() is None


def _tessdata(tmp_path, *configs):
    """Carpeta tessdata falsa con los `configs/<nombre>` pedidos."""
    td = tmp_path / "td"
    td.mkdir(exist_ok=True)
    if configs:
        (td / "configs").mkdir(exist_ok=True)
    for nombre in configs:
        (td / "configs" / nombre).write_text("tessedit_create_" + nombre + " 1\n")
    return td


def test_tessdata_prefix_sin_spa_nombra_carpeta(bin_falso, tmp_path, monkeypatch):
    td = _tessdata(tmp_path, "hocr", "txt")
    monkeypatch.setenv("TESSDATA_PREFIX", str(td))
    monkeypatch.setenv("FALSO_IDIOMAS", "eng")
    c = _por_nombre(diagnosticar_ocr())
    assert c["tesseract"].estado == "ok"
    assert c["spa"].estado == "falta"
    assert str(td) in c["spa"].detalle


def test_tessdata_sin_configs_tesseract_falta(bin_falso, tmp_path, monkeypatch):
    # OCRmyPDF ejecuta Tesseract con los configs hocr y txt: sin ellos todo OCR falla.
    td = _tessdata(tmp_path)
    monkeypatch.setenv("FALSO_CARPETA", str(td))
    d = diagnosticar_ocr()
    t = _por_nombre(d)["tesseract"]
    assert t.estado == "falta"
    assert str(td) in t.detalle and "configs/hocr" in t.detalle and "configs/txt" in t.detalle
    assert "copy the configs folder" in t.detalle
    assert t.comando
    assert d.codigo == 1
    assert ocr_disponible() is False


def test_tessdata_con_configs_codigo_0(bin_falso, tmp_path, monkeypatch):
    td = _tessdata(tmp_path, "hocr")
    monkeypatch.setenv("FALSO_CARPETA", str(td))
    t = _por_nombre(d := diagnosticar_ocr())["tesseract"]
    assert t.estado == "falta" and "configs/txt" in t.detalle and "configs/hocr" not in t.detalle
    assert d.codigo == 1
    assert ocr_disponible() is False
    _tessdata(tmp_path, "hocr", "txt")
    d = diagnosticar_ocr()
    assert d.codigo == 0, d
    assert ocr_disponible() is True


def test_tessdata_acepta_configs_en_tessconfigs(bin_falso, tmp_path, monkeypatch):
    # Tesseract busca cada config en configs/ y, si no esta, en tessconfigs/.
    td = _tessdata(tmp_path, "hocr")
    (td / "tessconfigs").mkdir()
    (td / "tessconfigs" / "txt").write_text("tessedit_create_txt 1\n")
    monkeypatch.setenv("FALSO_CARPETA", str(td))
    d = diagnosticar_ocr()
    assert d.codigo == 0, d
    assert ocr_disponible() is True


def test_tessdata_prefix_sin_configs_si_la_cabecera_no_trae_ruta(bin_falso, tmp_path, monkeypatch):
    td = _tessdata(tmp_path)
    monkeypatch.setenv("TESSDATA_PREFIX", str(td))
    t = _por_nombre(diagnosticar_ocr())["tesseract"]
    assert t.estado == "falta" and str(td) in t.detalle
    assert ocr_disponible() is False


def test_carpeta_de_list_langs_se_nombra(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng")
    monkeypatch.setenv("FALSO_CARPETA", "/opt/td/tessdata/")
    assert "/opt/td/tessdata/" in _por_nombre(diagnosticar_ocr())["spa"].detalle


def test_list_langs_cuelga(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_DORMIR_LANGS", "1")
    t = time.monotonic()
    d = diagnosticar_ocr()
    assert time.monotonic() - t < 20
    assert _por_nombre(d)["tesseract"].estado == "falta"
    assert d.codigo == 1


def test_list_langs_basura_es_falta(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_BASURA_LANGS", "1")
    d = diagnosticar_ocr()
    assert _por_nombre(d)["tesseract"].estado == "falta"
    assert d.codigo == 1


def test_to_json_es_serializable(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    d = diagnosticar_ocr()
    j = json.loads(json.dumps(d.to_json()))
    assert j["codigo"] == d.codigo == 2
    assert j["sistema"] == d.sistema
    assert [c["nombre"] for c in j["componentes"]][0] == "tesseract"
    assert set(j["componentes"][0]) == {"nombre", "estado", "detalle", "comando"}


def test_sistema_detectado():
    esperado = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, "otro")
    assert doctor._sistema() == esperado


def test_exportadas():
    for nombre in ("diagnosticar", "diagnosticar_ocr", "Diagnostico", "Componente"):
        assert nombre in docintake.__all__


def test_diagnosticar_incluye_herramientas(bin_falso, monkeypatch):
    monkeypatch.setenv("DOCINTAKE_7Z", "")
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    d = docintake.diagnosticar()
    assert tuple(c.nombre for c in d.componentes)[-2:] == ("libreoffice", "7zip")
    assert d.codigo == diagnosticar_ocr().codigo


@pytest.mark.parametrize("sistema, comando", [
    ("linux", "sudo apt-get install 7zip 7zip-rar"),
    ("macos", "brew install sevenzip"),
    ("windows", "winget install 7zip.7zip"),
])
def test_7zip_falta_comando_por_sistema(bin_falso, monkeypatch, sistema, comando):
    monkeypatch.setenv("DOCINTAKE_7Z", "")
    d = diagnosticar(sistema=sistema)
    c = _por_nombre(d)["7zip"]
    assert c.estado == "opcional_falta"
    assert c.comando == comando


def test_codigo_ignora_herramientas(bin_falso, monkeypatch):
    monkeypatch.setenv("DOCINTAKE_7Z", "")
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    assert diagnosticar().codigo == 0


def test_detalle_nombra_nanazip(bin_falso, tmp_path, monkeypatch):
    from ocr_falso import _instalar
    nz = tmp_path / "nz"
    nz.mkdir()
    plantilla = "#!{py}\nimport sys\nprint('NanaZip 7.0, version 2610.2')\nsys.exit(0)\n"
    _instalar(nz, "NanaZipC", plantilla)
    if os.name == "nt":
        ruta = nz / "NanaZipC.cmd"
    else:
        ruta = nz / "NanaZipC"
    monkeypatch.setenv("DOCINTAKE_7Z", str(ruta))
    d = diagnosticar()
    c = _por_nombre(d)["7zip"]
    assert c.estado == "ok"
    assert "NanaZip 7.0" in c.detalle


def test_doctor_explica_variable_relativa(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_7Z", "7z.exe")
    c = {x.nombre: x for x in diagnosticar().componentes}["7zip"]
    assert c.estado == "opcional_falta"
    assert c.detalle == "DOCINTAKE_7Z ignored: not an absolute path"


def test_doctor_explica_soffice_relativo(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "soffice")
    c = {x.nombre: x for x in diagnosticar().componentes}["libreoffice"]
    assert c.estado == "opcional_falta"
    assert c.detalle == "DOCINTAKE_SOFFICE ignored: not an absolute path"
