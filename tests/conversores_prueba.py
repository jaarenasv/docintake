"""Conversores de prueba a nivel de modulo: el hijo (spawn) los importa por nombre."""

import os
import subprocess
import sys
import time

from docintake.registro import Conversion
from docintake.tipos import Tramo


def dormir_con_nieto(datos, contexto):
    """Lanza un nieto dormido, anota ambos PID y se queda dormido: el padre debe matar el arbol."""
    nieto = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    ruta = contexto._extra["pids"]
    with open(ruta + ".tmp", "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {nieto.pid}")
    os.replace(ruta + ".tmp", ruta)
    time.sleep(60)
    return Conversion(
        estado="ok", tramos=[Tramo("pagina:1", "x")], avisos=[], paginas=None, hojas=None)


def dormir(datos, contexto):
    time.sleep(60)
    return Conversion(
        estado="ok", tramos=[Tramo("pagina:1", "x")], avisos=[], paginas=None, hojas=None)


def morir(datos, contexto):
    os._exit(1)


def texto_como_tramo(datos, contexto):
    return Conversion(
        estado="ok", tramos=[Tramo("hoja:Datos", datos.decode("utf-8"))], avisos=[],
        paginas=None, hojas=("Datos",))


def explotar(datos, contexto):
    raise RuntimeError("SECRETO-XYZ")


def llamado(datos, contexto):  # pragma: no cover - no debe correr
    raise AssertionError("no debia llamarse")


def solo_espacios(datos, contexto):
    return Conversion(
        estado="ok", tramos=[Tramo("pagina:1", "  \n")], avisos=[], paginas=1, hojas=None)


def dormir_con_trabajo(datos, contexto):
    """Deja un archivo en el directorio de trabajo del padre y se queda dormido (SIGKILL)."""
    trabajo = contexto.trabajo
    if trabajo is not None:
        with open(os.path.join(trabajo, "secreto.pdf"), "wb") as f:
            f.write(b"datos descifrados")
    time.sleep(60)


def dwg_de_prueba(datos, contexto):
    return Conversion("ok", [Tramo("pagina:1", "plano " + str(len(datos)))])


def meta_prueba(datos, contexto):
    return Conversion("ok", [Tramo("seccion:1", "x")],
                      metadatos={"titulo": "Informe\x07 final", "autor": "Ana",
                                 "empresa": "X", "creado": "2024-01-02T03:04:05",
                                 "inventada": "no", "idioma": "es-CL"})


def meta_lista(datos, contexto):
    """Conversor de terceros que devuelve metadatos como lista (no dict)."""
    return Conversion("ok", [Tramo("seccion:1", "x")], metadatos=["x"])


def ruido_en_stdout(datos, contexto):
    """Conversor de prueba que escribe ruido en stdout (fd 1) antes de convertir."""
    print("ruido", flush=True)
    os.write(1, b"ruido\n")
    return Conversion(estado="ok", tramos=[Tramo("p:1", "x")])
