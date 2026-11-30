"""Conversores de prueba a nivel de modulo: el hijo (spawn) los importa por nombre."""

import os
import subprocess
import sys
import time

from docintake.tipos import Tramo


def dormir_con_nieto(datos, limites, opciones):
    """Lanza un nieto dormido, anota ambos PID y se queda dormido: el padre debe matar el arbol."""
    nieto = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    ruta = opciones["pids"]
    with open(ruta + ".tmp", "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {nieto.pid}")
    os.replace(ruta + ".tmp", ruta)
    time.sleep(60)
    return ("ok", [Tramo("pagina:1", "x")], [], None, None)


def dormir(datos, limites, opciones):
    time.sleep(60)
    return ("ok", [Tramo("pagina:1", "x")], [], None, None)


def morir(datos, limites, opciones):
    os._exit(1)


def texto_como_tramo(datos, limites, opciones):
    return ("ok", [Tramo("hoja:Datos", datos.decode("utf-8"))], [], None, ("Datos",))


def explotar(datos, limites, opciones):
    raise RuntimeError("SECRETO-XYZ")


def llamado(datos, limites, opciones):  # pragma: no cover - no debe correr
    raise AssertionError("no debia llamarse")


def solo_espacios(datos, limites, opciones):
    return ("ok", [Tramo("pagina:1", "  \n")], [], 1, None)


def dormir_con_trabajo(datos, limites, opciones):
    """Deja un archivo en el directorio de trabajo del padre y se queda dormido (SIGKILL)."""
    with open(os.path.join(opciones["trabajo"], "secreto.pdf"), "wb") as f:
        f.write(b"datos descifrados")
    time.sleep(60)
