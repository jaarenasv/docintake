"""Binarios falsos de ocrmypdf, tesseract y Ghostscript para probar la orquestacion del OCR.

Se generan en un directorio temporal y se ponen en el PATH, sin binarios reales. Compartido por
test_ocr, test_imagen y test_doctor."""

import glob
import json
import os
import stat
import sys

# Windows vuelve a poner `ProgramFiles` en cada proceso nuevo: `aislar` lo oculta en este proceso,
# pero un subproceso (la CLI, el trabajador de `convertir`) ve el Ghostscript real si la maquina lo
# tiene instalado. Las pruebas que quitan el Ghostscript falso y miran un subproceso lo consultan.
GS_REAL_EN_PROGRAM_FILES = os.name == "nt" and bool(
    glob.glob(os.path.join(os.environ.get("ProgramFiles", ""), "gs", "gs*", "bin", "gswin64c.exe"))
)

_OCRMYPDF = '''#!{py}
import json, os, subprocess, sys, time
if "--version" in sys.argv:
    if os.environ.get("FALSO_CONTEO_VERSION"):
        with open(os.environ["FALSO_CONTEO_VERSION"], "a") as f:
            f.write("x")
    print(os.environ.get("FALSO_VERSION_OCRMYPDF", "16.0.0"))
    sys.exit(0)
import pypdfium2
from fpdf import FPDF

args = sys.argv[1:]
paginas = [int(x) for x in args[args.index("--pages") + 1].split(",")]
entrada, salida = args[-2], args[-1]
if os.environ.get("FALSO_REGISTRO"):
    with open(os.environ["FALSO_REGISTRO"], "w") as f:
        json.dump({{"argv": sys.argv, "modo": os.stat(entrada).st_mode & 0o777,
                   "modo_dir": os.stat(os.path.dirname(entrada)).st_mode & 0o777}}, f)
time.sleep(float(os.environ.get("FALSO_DEMORA", "0")))
if os.environ.get("FALSO_DORMIR"):
    nieto = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.environ["FALSO_PIDS"], "w") as f:
        f.write(f"{{os.getpid()}} {{nieto.pid}}")
    time.sleep(60)
if os.environ.get("FALSO_FALLA"):
    sys.exit(2)
textos = json.loads(os.environ.get("FALSO_TEXTOS", "{{}}"))
n = len(pypdfium2.PdfDocument(entrada))
pdf = FPDF()
pdf.set_font("Helvetica", size=12)
for i in range(1, n + 1):
    pdf.add_page()
    if i in paginas and str(i) in textos:
        pdf.cell(text=textos[str(i)])
open(salida, "wb").write(bytes(pdf.output()))
'''
_TESSERACT = '''#!{py}
import os, sys, time
if "--version" in sys.argv:
    print("tesseract 5.3.0")
    sys.exit(0)
if "--list-langs" in sys.argv:
    if os.environ.get("FALSO_CONTEO"):
        with open(os.environ["FALSO_CONTEO"], "a") as f:
            f.write("x")
    if os.environ.get("FALSO_DORMIR_LANGS"):
        time.sleep(60)
    if os.environ.get("FALSO_BASURA_LANGS"):
        print("basura sin cabecera")
        sys.exit(0)
    langs = os.environ.get("FALSO_IDIOMAS", "eng,osd,spa").split(",")
    carpeta = os.environ.get("FALSO_CARPETA")
    donde = ' in "%s"' % carpeta if carpeta else ""
    print("List of available languages%s (%d):\\n" % (donde, len(langs)) + "\\n".join(langs))
'''
_GS = '''#!{py}
import sys
if "--version" in sys.argv:
    print("10.04.0")
'''


def _instalar(d, nombre, plantilla):
    p = d / nombre
    p.write_text(plantilla.format(py=sys.executable))
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    if os.name == "nt":  # sin shebang: un .cmd lanza el script con el Python actual
        (d / f"{nombre}.cmd").write_text(f'@"{sys.executable}" "%~dp0{nombre}" %*\r\n')


def instalar_falsos(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    falsos = [("ocrmypdf", _OCRMYPDF), ("tesseract", _TESSERACT), ("gs", _GS)]
    if os.name == "nt":  # el Ghostscript de consola de Windows se llama asi
        falsos.append(("gswin64c", _GS))
    for nombre, plantilla in falsos:
        _instalar(d, nombre, plantilla)
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")
    return d


def instalar_gs(d, nombre):
    """Un Ghostscript falso con otro nombre (p. ej. `gswin32c`)."""
    _instalar(d, nombre, _GS)


def quitar(d, nombre):
    """Quita el falso `nombre` (y su .cmd en Windows)."""
    for p in (d / nombre, d / f"{nombre}.cmd"):
        p.unlink(missing_ok=True)


def quitar_ghostscript(d):
    quitar(d, "gs")
    quitar(d, "gswin64c")


def aislar(d, tmp_path, monkeypatch):
    """PATH solo con los falsos y `ProgramFiles` en una carpeta vacia: los binarios reales de la
    maquina (Tesseract, Ghostscript) no se ven. Sin `TESSDATA_PREFIX` heredado."""
    vacio = tmp_path / "programfiles"
    vacio.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(d))
    monkeypatch.setenv("ProgramFiles", str(vacio))
    monkeypatch.setenv("LOCALAPPDATA", str(vacio))
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)


def textos(monkeypatch, **por_pagina):
    monkeypatch.setenv(
        "FALSO_TEXTOS", json.dumps({k.lstrip("p"): v for k, v in por_pagina.items()}))
