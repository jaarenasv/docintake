"""Ejecucion de una funcion en un proceso hijo (spawn) con tiempo y memoria acotados."""

from __future__ import annotations

import multiprocessing as mp
import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

MEMORIA_POR_DEFECTO = 1536 * 2**20  # 1,5 GiB


def _ruta_taskkill() -> str:
    """taskkill.exe de System32 por ruta absoluta: por nombre, Windows buscaria antes en el
    directorio de la aplicacion y en el actual."""
    raiz = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ""
    ruta = os.path.join(raiz, "System32", "taskkill.exe")
    return ruta if raiz and os.path.isfile(ruta) else "taskkill"


_TASKKILL = _ruta_taskkill() if os.name == "nt" else "taskkill"


@dataclass(frozen=True)
class Falla:
    """Fallo del aislamiento. codigo: tiempo | hijo_caido | memoria | error."""

    codigo: str


def _hijo(conn: Any, fn: Any, args: tuple, memoria_bytes: int | None) -> None:
    try:
        if hasattr(os, "setsid"):
            try:
                os.setsid()  # lider de su grupo: el padre mata el grupo con los nietos (OCR)
            except OSError:
                pass
        if memoria_bytes is not None and sys.platform.startswith("linux"):
            import resource

            try:
                _, duro = resource.getrlimit(resource.RLIMIT_AS)
                tope = memoria_bytes if duro == resource.RLIM_INFINITY else min(memoria_bytes, duro)
                resource.setrlimit(resource.RLIMIT_AS, (tope, duro))
            except (ValueError, OSError):
                pass
        try:
            salida: Any = fn(*args)
        except MemoryError:
            salida = Falla("memoria")
        except Exception:  # noqa: BLE001 - nunca se propaga texto del documento
            salida = Falla("error")
        conn.send(salida)
    finally:
        conn.close()


def _matar_grupo(proceso: Any) -> None:
    """SIGKILL al grupo del hijo (es su lider): caen tambien ocrmypdf y tesseract. En Windows, sin
    grupos POSIX, `taskkill /T` baja el arbol del hijo si este no termino por si solo. El objeto
    `Process` mantiene abierto el handle del hijo, asi que su PID no se reutiliza mientras tanto."""
    if proceso.pid is None:
        return
    if os.name == "nt":
        proceso.join(0.5)
        if proceso.is_alive():
            try:
                subprocess.run(
                    [_TASKKILL, "/F", "/T", "/PID", str(proceso.pid)],
                    capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                )  # fmt: skip
            except (OSError, subprocess.SubprocessError):
                pass
        return
    if not hasattr(os, "killpg"):
        return
    try:
        if os.getpgid(proceso.pid) == proceso.pid:  # nunca el grupo del padre
            os.killpg(proceso.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def ejecutar_aislado(fn: Any, *args: Any, segundos: int, memoria_bytes: int | None) -> Any:
    """Devuelve lo que devuelva `fn(*args)` o una `Falla`. `fn` debe ser picklable."""
    ctx = mp.get_context("spawn")
    recibe, envia = ctx.Pipe(duplex=False)
    proceso = ctx.Process(target=_hijo, args=(envia, fn, args, memoria_bytes), daemon=True)
    try:
        proceso.start()
        envia.close()  # sin esta copia, un hijo caido da EOF en vez de colgar
        if not recibe.poll(segundos):
            return Falla("tiempo")
        try:
            return recibe.recv()
        except (EOFError, OSError):
            return Falla("hijo_caido")
    finally:
        recibe.close()
        _matar_grupo(proceso)
        if proceso.is_alive():
            proceso.kill()
        proceso.join(5)
