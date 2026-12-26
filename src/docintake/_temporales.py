"""Carpetas temporales de trabajo vivas que creo este proceso.

El servidor MCP las borra si sale a la fuerza (Ctrl+C a mitad de una llamada). Las que crean
los procesos hijos viven en el registro de cada hijo, no en este. Solo stdlib.
"""

from __future__ import annotations

import os
import shutil

_vivas: set[str] = set()
# Un bool y no un Event: lo cambia un manejador de senal, que no debe tomar candados.
saliendo = False


def comprobar_salida() -> None:
    """Lanza KeyboardInterrupt si el proceso esta saliendo.

    Se llama justo antes de escribir o borrar una salida: el hilo de la conversion sigue vivo
    mientras se borran sus temporales, y lo que calcule desde entonces puede ser falso.
    """
    if saliendo:
        raise KeyboardInterrupt


def registrar(ruta: str | os.PathLike[str]) -> None:
    """Agrega `ruta` al conjunto de carpetas temporales vivas."""
    _vivas.add(os.fspath(ruta))


def olvidar(ruta: str | os.PathLike[str]) -> None:
    """Saca `ruta` del conjunto de vivas (ya se borro o se reutiliza)."""
    _vivas.discard(os.fspath(ruta))


def borrar_vivas() -> None:
    """Marca el proceso como saliendo y borra todas las carpetas temporales vivas.

    La marca va antes del primer borrado. `shutil.rmtree` no sigue enlaces, ni el de la ruta
    misma ni los de dentro. Con `ignore_errors=True` no lanza ni imprime nada.
    """
    global saliendo
    saliendo = True
    for ruta in list(_vivas):
        shutil.rmtree(ruta, ignore_errors=True)
