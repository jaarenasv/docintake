"""Registro de conversores por tipo detectado.

Un conversor es una funcion de MODULO (picklable) `(datos, limites, opciones) -> Conversion`.
`convertir` lo resuelve en el padre y pasa la funcion al hijo, que la importa por su modulo.
"""

from __future__ import annotations

from collections.abc import Callable

from docintake.tipos import Estado, Limites, Tramo

# (estado_base, tramos, avisos, paginas, hojas)
Conversion = tuple[Estado, list[Tramo], list[str], int | None, tuple[str, ...] | None]
Conversor = Callable[[bytes, Limites, dict], Conversion]

_CONVERSORES: dict[str, Conversor] = {}


def registrar(tipo: str, fn: Conversor) -> None:
    _CONVERSORES[tipo] = fn


def obtener(tipo: str) -> Conversor | None:
    return _CONVERSORES.get(tipo)
