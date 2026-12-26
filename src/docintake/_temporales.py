"""Carpetas temporales de trabajo y procesos hijos aislados vivos que creo este proceso.

El servidor MCP termina esos hijos y borra esas carpetas si sale a la fuerza (Ctrl+C a mitad de
una llamada). Las que crean los procesos hijos viven en el registro de cada hijo, no en este.
Solo stdlib.
"""

from __future__ import annotations

import os
import shutil
from typing import Any

_vivas: set[str] = set()
_procesos: set[Any] = set()  # `multiprocessing.Process` de `ejecutar_aislado` aun sin terminar
# True mientras corre `python -m docintake mcp`: sus workers e hijos aislados ignoran SIGINT y
# solo el proceso principal decide la salida.
servidor = False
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


def registrar_proceso(proceso: Any) -> None:
    """Agrega un hijo aislado ya iniciado al conjunto de procesos vivos."""
    _procesos.add(proceso)


def olvidar_proceso(proceso: Any) -> None:
    """Saca un hijo aislado del conjunto de vivos (ya termino)."""
    _procesos.discard(proceso)


def borrar_vivas() -> None:
    """Marca el proceso como saliendo, termina los hijos aislados vivos y borra las carpetas.

    La marca va antes de todo: un hijo muerto hace que su llamada siga con una falla falsa, y
    `comprobar_salida` la detiene antes de escribir. Los hijos caen antes de borrar, para que no
    sigan escribiendo en sus carpetas. Solo se terminan procesos que este proceso registro.
    `shutil.rmtree` no sigue enlaces, ni el de la ruta misma ni los de dentro. Con
    `ignore_errors=True` no lanza ni imprime nada.
    """
    global saliendo
    saliendo = True
    if _procesos:
        # Ya importado: solo `aislamiento` registra procesos.
        from docintake.aislamiento import terminar

        for proceso in list(_procesos):
            terminar(proceso, espera=1)
    for ruta in list(_vivas):
        shutil.rmtree(ruta, ignore_errors=True)
