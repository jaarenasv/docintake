"""7-Zip (`7z`/`7zz`/`NanaZipC`) falso para probar el motor de comprimidos sin el binario real."""

from pathlib import Path
import os

from ocr_falso import _instalar

_SIETEZ = '''#!{py}
import json, os, sys

args = sys.argv[1:]
if os.environ.get("FALSO_REGISTRO"):
    with open(os.environ["FALSO_REGISTRO"], "w", encoding="utf-8") as f:
        json.dump(args, f)

if not args:
    sys.exit(0)

cmd = args[0]
if cmd == "l":
    # Listar: imprime el contenido de FALSO_LISTADO
    listado = os.environ.get("FALSO_LISTADO", "")
    sys.stdout.write(listado)
    sys.exit(int(os.environ.get("FALSO_CODIGO", "0")))
elif cmd == "x":
    # Extraer: busca -o<destino> y crea lo que indique FALSO_CREAR
    destino = None
    for a in args:
        if a.startswith("-o"):
            destino = a[2:]
            break
    if destino is None:
        for i, a in enumerate(args):
            if a == "-o" and i + 1 < len(args):
                destino = args[i + 1]
                break
    if destino is None:
        sys.exit(1)
    crear = os.environ.get("FALSO_CREAR", "[]")
    try:
        items = json.loads(crear)
    except json.JSONDecodeError:
        items = []
    for ruta, tipo in items:
        ruta_abs = os.path.join(destino, ruta)
        os.makedirs(os.path.dirname(ruta_abs), exist_ok=True)
        if tipo == "archivo":
            with open(ruta_abs, "wb") as f:
                f.write(b"x")
        elif tipo == "enlace":
            # Intentar crear enlace simbolico a un archivo del sistema
            objetivo = "/etc/passwd" if os.name != "nt" else r"C:\\Windows\\win.ini"
            try:
                os.symlink(objetivo, ruta_abs)
            except (OSError, NotImplementedError):
                # Si no se puede, crear archivo normal para no romper el test
                with open(ruta_abs, "wb") as f:
                    f.write(b"enlace-falso")
    sys.exit(0)
else:
    sys.exit(0)
'''


def instalar_7z(tmp_path, monkeypatch) -> Path:
    """Instala el 7z falso y pone DOCINTAKE_7Z apuntando a el.

    En Windows usa el .cmd generado por _instalar.
    """
    d = tmp_path / "bin-7z"
    d.mkdir()
    _instalar(d, "7z", _SIETEZ)
    ruta = d / ("7z.cmd" if os.name == "nt" else "7z")
    monkeypatch.setenv("DOCINTAKE_7Z", str(ruta))
    return d
