"""Ejecucion de una funcion en un proceso hijo (spawn) con tiempo y memoria acotados."""

from __future__ import annotations

import multiprocessing as mp
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from multiprocessing.connection import wait as mp_wait
from typing import Any

from docintake import _temporales

MEMORIA_POR_DEFECTO = 1536 * 2**20  # 1,5 GiB
ARRANQUE_S = 30  # plazo para que el hijo salude; si no, algo le impide arrancar
_LISTO = "listo"

MENSAJE_GUARDA = (
    "docintake convierte en un proceso hijo iniciado con 'spawn', que vuelve a importar el script "
    "principal. Pon la llamada dentro de la guarda:\n\n"
    'if __name__ == "__main__":\n'
    "    ...\n\n"
    "docintake runs each conversion in a child process started with 'spawn', which re-imports "
    "the main "
    "script. Put the call inside the guard shown above."
)


def verificar_guarda() -> None:
    """Lanza RuntimeError si un hijo `spawn` esta reimportando el script principal.

    Pasa cuando el script no tiene la guarda `if __name__ == "__main__":`; sin ella, cada
    conversion se colgaria hasta el tope de tiempo. Es el mismo indicador que usa
    `multiprocessing` para su propio aviso."""
    if getattr(mp.current_process(), "_inheriting", False):
        raise RuntimeError(MENSAJE_GUARDA)


def _ruta_taskkill() -> str:
    """taskkill.exe de System32 por ruta absoluta: por nombre, Windows buscaria antes en el
    directorio de la aplicacion y en el actual."""
    raiz = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ""
    ruta = os.path.join(raiz, "System32", "taskkill.exe")
    return ruta if raiz and os.path.isfile(ruta) else "taskkill"


_TASKKILL = _ruta_taskkill() if os.name == "nt" else "taskkill"


@dataclass(frozen=True)
class Falla:
    """Fallo del aislamiento. codigo: tiempo | arranque | hijo_caido | memoria | error."""

    codigo: str


def _hijo(
    conn: Any, fn: Any, args: tuple, memoria_bytes: int | None, ignorar_sigint: bool = False,
) -> None:
    if ignorar_sigint:  # servidor MCP: el Ctrl+C de la consola lo decide solo el padre
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        conn.send(_LISTO)  # el hijo arranco y ya importo el modulo de `fn`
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


def terminar(proceso: Any, espera: float = 5) -> None:
    """Mata al hijo con su grupo o su arbol y espera hasta `espera` s a que termine."""
    _matar_grupo(proceso)
    if proceso.is_alive():
        proceso.kill()
    proceso.join(espera)


def _esperar(recibe: Any, proceso: Any, hasta: float) -> bool | None:
    """True si hay un mensaje; False si el hijo termino sin dejarlo; None si vencio el plazo.

    Espera tambien al `sentinel` del proceso: en Windows, un hijo que muere al arrancar no siempre
    cierra el pipe para el padre, y `poll` sola esperaria el plazo entero."""
    restante = max(0.0, hasta - time.monotonic())
    listos = mp_wait([recibe, proceso.sentinel], restante)
    if recibe.poll(0):  # el resultado gana aunque el hijo ya haya terminado
        return True
    return False if proceso.sentinel in listos or not proceso.is_alive() else None


def ejecutar_aislado(fn: Any, *args: Any, segundos: int, memoria_bytes: int | None) -> Any:
    """Devuelve lo que devuelva `fn(*args)` o una `Falla`. `fn` debe ser picklable."""
    ctx = mp.get_context("spawn")
    recibe, envia = ctx.Pipe(duplex=False)
    proceso = ctx.Process(
        target=_hijo, args=(envia, fn, args, memoria_bytes, _temporales.servidor), daemon=True)
    try:
        inicio = time.monotonic()
        proceso.start()
        # Si el servidor sale por Ctrl+C, su manejador lo termina: tras `os._exit` nadie mas
        # impondria el plazo.
        _temporales.registrar_proceso(proceso)
        envia.close()  # sin esta copia, un hijo caido da EOF en vez de colgar
        espera = min(ARRANQUE_S, segundos)
        hay = _esperar(recibe, proceso, inicio + espera)
        if hay is not True:
            # Sin saludo: el hijo no llego a correr `fn`. Si murio (p. ej. el script sin la guarda
            # __main__ lanza RuntimeError al reimportarse) se sabe en el acto, sin esperar el plazo.
            return Falla("tiempo" if hay is None and espera >= segundos else "arranque")
        try:
            primero = recibe.recv()
        except (EOFError, OSError):  # pipe cerrado sin saludo (POSIX da EOF): murio al arrancar
            return Falla("arranque")
        try:
            if primero != _LISTO:
                return primero
            hay = _esperar(recibe, proceso, inicio + segundos)
            if hay is None:
                return Falla("tiempo")
            if hay is False:
                return Falla("hijo_caido")
            return recibe.recv()
        except (EOFError, OSError):
            return Falla("hijo_caido")
    finally:
        recibe.close()
        try:
            terminar(proceso)
        finally:
            _temporales.olvidar_proceso(proceso)
