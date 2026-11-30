"""Comprobar si un proceso sigue vivo, en Linux, macOS y Windows (solo para las pruebas)."""

from __future__ import annotations

import os
import subprocess
import sys
import time


def vivo(pid: int) -> bool:
    """True si el proceso existe y no es un zombi. Nunca usa `os.kill(pid, 0)`: en Windows mata."""
    if os.name == "nt":
        return _vivo_windows(pid)
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    estado = r.stdout.strip()
    return r.returncode == 0 and bool(estado) and not estado.startswith("Z")


def _vivo_windows(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    sincronizar, consulta_limitada, sigue_activo = 0x00100000, 0x1000, 259
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k32.OpenProcess(sincronizar | consulta_limitada, False, pid)
    if not h:
        return False  # ya no existe
    try:
        codigo = wintypes.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(codigo)):
            return False
        return codigo.value == sigue_activo
    finally:
        k32.CloseHandle(h)


def esperar_muertos(pids: list[int], segundos: float = 5.0) -> list[int]:
    """Espera hasta `segundos` a que mueran; devuelve los que siguen vivos."""
    limite = time.monotonic() + segundos
    while True:
        quedan = [p for p in pids if vivo(p)]
        if not quedan or time.monotonic() > limite:
            return quedan
        time.sleep(0.1)
