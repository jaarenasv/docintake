"""Registro de conversores por tipo detectado.

Un conversor es una funcion de MODULO (picklable) `(datos, contexto) -> Conversion`.
`convertir` lo resuelve en el padre y pasa la funcion al hijo, que la importa por su modulo.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from docintake.tipos import Estado, Limites, Tramo


@dataclass(frozen=True)
class Conversion:
    estado: Estado
    tramos: list[Tramo]
    avisos: list[str] = field(default_factory=list)
    paginas: int | None = None
    hojas: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Contexto:
    limites: Limites
    extension: str = ""
    contrasena: str | None = None
    trabajo: Path | None = None
    _fin: float = math.inf
    _registro: dict = field(default_factory=dict)
    _extra: dict = field(default_factory=dict)

    def segundos_restantes(self) -> float:
        if self._fin == math.inf:
            return math.inf
        return max(0.0, self._fin - time.monotonic())

    def _hijo(self, **cambios) -> "Contexto":
        return replace(self, **cambios)


Conversor = Callable[[bytes, Contexto], Conversion]

_CONVERSORES: dict[str, Conversor] = {}


def registrar(tipo: str, fn: Conversor) -> None:
    _CONVERSORES[tipo] = fn


def obtener(tipo: str) -> Conversor | None:
    return _CONVERSORES.get(tipo)
