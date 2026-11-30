"""Binarios falsos de ocrmypdf y tesseract (generados en un directorio temporal y puestos en el
PATH) para probar la orquestacion del OCR sin Tesseract real. Compartido por test_ocr e test_imagen."""

import json
import os
import stat
import sys

_OCRMYPDF = '''#!{py}
import json, os, subprocess, sys, time
import pypdfium2
from fpdf import FPDF

args = sys.argv[1:]
paginas = [int(x) for x in args[args.index("--pages") + 1].split(",")]
entrada, salida = args[-2], args[-1]
if os.environ.get("FALSO_REGISTRO"):
    with open(os.environ["FALSO_REGISTRO"], "w") as f:
        json.dump({{"argv": sys.argv, "modo": os.stat(entrada).st_mode & 0o777,
                   "modo_dir": os.stat(os.path.dirname(entrada)).st_mode & 0o777}}, f)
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
import os, sys
if "--list-langs" in sys.argv:
    if os.environ.get("FALSO_CONTEO"):
        with open(os.environ["FALSO_CONTEO"], "a") as f:
            f.write("x")
    langs = os.environ.get("FALSO_IDIOMAS", "eng,osd,spa").split(",")
    print("List of available languages (%d):\\n" % len(langs) + "\\n".join(langs))
'''


def instalar_falsos(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    for nombre, plantilla in (("ocrmypdf", _OCRMYPDF), ("tesseract", _TESSERACT)):
        p = d / nombre
        p.write_text(plantilla.format(py=sys.executable))
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        if os.name == "nt":  # sin shebang: un .cmd lanza el script con el Python actual
            (d / f"{nombre}.cmd").write_text(f'@"{sys.executable}" "%~dp0{nombre}" %*\r\n')
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")
    return d


def textos(monkeypatch, **por_pagina):
    monkeypatch.setenv("FALSO_TEXTOS", json.dumps({k.lstrip("p"): v for k, v in por_pagina.items()}))
