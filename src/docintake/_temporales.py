"""Carpetas temporales de trabajo vivas que creo este proceso.

El servidor MCP las borra si sale a la fuerza (Ctrl+C a mitad de una llamada). Las que crean
los procesos hijos viven en el registro de cada hijo, no en este. Solo stdlib.
"""

from __future__ import annotations

import os
import shutil

_vivas: set[str] = set()


def registrar(ruta: str | os.PathLike[str]) -> None:
    """Agrega `ruta` al conjunto de carpetas temporales vivas."""
    _vivas.add(os.fspath(ruta))


def olvidar(ruta: str | os.PathLike[str]) -> None:
    """Saca `ruta` del conjunto de vivas (ya se borro o se reutiliza)."""
    _vivas.discard(os.fspath(ruta))


def borrar_vivas() -> None:
    """Borra todas las carpetas temporales vivas.

    No sigue enlaces: si la ruta misma es un enlace, no toca su destino.
    `shutil.rmtree` con `ignore_errors=True` no sigue enlaces internos.
    Nunca lanza ni imprime nada.
    """
    for ruta in list(_vivas):
        if os.path.islink(ruta):
            continue
        shutil.rmtree(ruta, ignore_errors=True)
