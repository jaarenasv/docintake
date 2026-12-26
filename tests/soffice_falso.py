"""LibreOffice (`soffice`) falso para probar el conversor de formatos antiguos sin el binario
real."""

import os

from ocr_falso import _instalar

_SOFFICE = '''#!{py}
import json, os, shutil, subprocess, sys, time
args = sys.argv[1:]
if os.environ.get("FALSO_REGISTRO"):
    with open(os.environ["FALSO_REGISTRO"], "w", encoding="utf-8") as f:
        json.dump(args, f)
if os.environ.get("FALSO_DORMIR"):
    nieto = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.environ["FALSO_PIDS"], "w") as f:
        f.write(f"{{os.getpid()}} {{nieto.pid}}")
    time.sleep(60)
if os.environ.get("FALSO_PERFIL"):
    from urllib.request import url2pathname
    from urllib.parse import urlparse
    uri = next(a for a in args if a.startswith("-env:UserInstallation="))\
[len("-env:UserInstallation="):]
    p = urlparse(uri)
    shutil.copy(os.path.join(url2pathname(p.netloc + p.path), "user", \
"registrymodifications.xcu"), os.environ["FALSO_PERFIL"])
formato = args[args.index("--convert-to") + 1]
salida = args[args.index("--outdir") + 1]
entrada = args[-1]
base = os.path.splitext(os.path.basename(entrada))[0]
if os.environ.get("FALSO_DOCX") and (not os.environ.get("FALSO_SOLO_SI") \
or os.environ["FALSO_SOLO_SI"].encode() in open(entrada, "rb").read()):
    shutil.copy(os.environ["FALSO_DOCX"], os.path.join(salida, base + "." + formato))
'''


def instalar_soffice(tmp_path, monkeypatch, docx: bytes | None = None):
    """Pone un `soffice` falso como unico LibreOffice visible y devuelve su carpeta."""
    d = tmp_path / "bin-soffice"
    d.mkdir()
    _instalar(d, "soffice", _SOFFICE)
    ruta = d / ("soffice.cmd" if os.name == "nt" else "soffice")
    monkeypatch.setenv("DOCINTAKE_SOFFICE", str(ruta))
    if docx is not None:
        archivo = tmp_path / "salida-falsa.docx"
        archivo.write_bytes(docx)
        monkeypatch.setenv("FALSO_DOCX", str(archivo))
    return d
