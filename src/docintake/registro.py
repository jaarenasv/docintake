"""Registro de conversores por tipo detectado.

Un conversor es una funcion de MODULO (picklable) `(datos, contexto) -> Conversion`.
`convertir` lo resuelve en el padre y pasa la funcion al hijo, que la importa por su modulo.
"""

from __future__ import annotations

import importlib
import math
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from pathlib import Path

from docintake.tipos import Estado, Limites, Tramo


@dataclass(frozen=True)
class Conversion:
    """Resultado de una conversion.

    La firma de esta clase y sus campos son estables desde la version 0.3.0.
    """
    estado: Estado
    tramos: list[Tramo]
    avisos: list[str] = field(default_factory=list)
    paginas: int | None = None
    hojas: tuple[str, ...] | None = None
    metadatos: dict[str, str] | None = None


@dataclass(frozen=True)
class Contexto:
    """Contexto de conversion pasado al conversor en el proceso hijo.

    La firma de esta clase y sus campos son estables desde la version 0.3.0.
    """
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
_FIRMAS: dict[bytes, str] = {}
_EXTENSIONES_REGISTRADAS: dict[str, str] = {}
_INTERNOS: frozenset[str] = frozenset()


def registrar(
    tipo: str,
    fn: Conversor,
    *,
    extensiones: Sequence[str] = (),
    firma: bytes | None = None,
    reemplazar: bool = False,
) -> None:
    """Registra un conversor para un tipo de documento.

    El conversor se ejecuta en un proceso hijo aislado (spawn) que vuelve a importar
    el modulo original por su nombre; por eso `fn` debe ser una funcion de modulo
    (no lambda, no anidada). Los mismos topes de tiempo y memoria se aplican en el hijo.

    Args:
        tipo: Identificador del tipo (p. ej. "dwg"). Debe calzar con ``[a-z0-9_]+``.
        fn: Funcion de modulo ``(bytes, Contexto) -> Conversion``.
        extensiones: Extensiones asociadas (p. ej. [".dwg", ".dxf"]). Cada una debe
            empezar por "." y tener al menos dos caracteres. Se guardan en minusculas.
        firma: Bytes de cabecera (magic number) para deteccion por contenido.
            Longitud entre 2 y 64 bytes.
        reemplazar: Si ``True``, sobrescribe un registro previo del mismo ``tipo``.

    Raises:
        ValueError: ``tipo`` invalido, extension invalida, firma fuera de rango,
            ``tipo`` ya registrado sin ``reemplazar=True``, o se intenta cambiar
            extensiones/firma de un tipo interno.
        TypeError: ``fn`` no es una funcion de modulo (lambda, anidada, o no
            importable por ``modulo.nombre``).
    """
    # a) validar tipo
    if not re.fullmatch(r"[a-z0-9_]+", tipo):
        raise ValueError("tipo must match [a-z0-9_]+")

    # b) validar fn: funcion de modulo
    if not callable(fn):
        raise TypeError("fn must be a module-level function (importable by module.name)")
    qualname = getattr(fn, "__qualname__", "")
    if "<" in qualname:
        raise TypeError(
            "fn must be a module-level function (importable by module.name); "
            "lambdas and nested functions are not supported because the child process "
            "re-imports the module by name"
        )
    modulo = sys.modules.get(fn.__module__)
    if modulo is None or getattr(modulo, qualname, None) is not fn:
        raise TypeError(
            "fn must be a module-level function (importable by module.name); "
            "the function was not found in its module under its __qualname__"
        )

    # c) validar extensiones
    ext_lower: list[str] = []
    for ext in extensiones:
        if not isinstance(ext, str) or not ext.startswith(".") or len(ext) < 2:
            raise ValueError(
                "cada extension debe ser str que empiece por '.' y tenga al menos 2 caracteres")
        ext_lower.append(ext.lower())

    # d) validar firma
    if firma is not None:
        if not isinstance(firma, bytes) or not (2 <= len(firma) <= 64):
            raise ValueError("firma debe ser bytes con longitud entre 2 y 64")

    # e) tipo ya existe
    if tipo in _CONVERSORES and not reemplazar:
        raise ValueError(f"tipo '{tipo}' ya registrado; use reemplazar=True")

    # f) interno no se toca
    if tipo in _INTERNOS and (ext_lower or firma is not None):
        raise ValueError("los tipos internos no admiten extensiones ni firma personalizadas")

    # registrar
    _CONVERSORES[tipo] = fn
    if firma is not None:
        _FIRMAS[firma] = tipo
    for ext in ext_lower:
        _EXTENSIONES_REGISTRADAS[ext] = tipo


def obtener(tipo: str) -> Conversor | None:
    return _CONVERSORES.get(tipo)


def estado() -> dict:
    """Copia del registro. Los conversores van como (modulo, nombre) y no como funciones: asi un
    conversor que otro proceso no puede importar no rompe el arranque de los demas."""
    return {
        "conversores": {
            tipo: (fn.__module__, fn.__qualname__) for tipo, fn in _CONVERSORES.items()},
        "firmas": dict(_FIRMAS),
        "extensiones": dict(_EXTENSIONES_REGISTRADAS),
    }


def _resolver(referencia: tuple[str, str]) -> Callable:
    modulo, nombre = referencia
    objeto: Any = importlib.import_module(modulo)
    for parte in nombre.split("."):
        objeto = getattr(objeto, parte)
    return objeto


def restaurar(estado_dict: dict) -> None:
    """Restaura el registro a partir de un estado devuelto por ``estado()``.

    No reasigna los diccionarios globales; hace ``clear`` + ``update`` para que
    otros modulos que referencian los mismos objetos vean el cambio. Un conversor que no se puede
    importar aqui (p. ej. definido en un notebook) se omite: ese tipo sale sin conversor, el resto
    sigue; un tipo interno conserva el conversor interno.
    """
    conversores: dict[str, Callable] = {}
    for tipo, referencia in estado_dict.get("conversores", {}).items():
        try:
            conversores[tipo] = _resolver(referencia)
        # cualquier fallo al importar deja solo ese tipo sin conversor
        except Exception:  # noqa: BLE001
            if tipo in _INTERNOS and tipo in _CONVERSORES:
                conversores[tipo] = _CONVERSORES[tipo]
    _CONVERSORES.clear()
    _CONVERSORES.update(conversores)
    _FIRMAS.clear()
    _FIRMAS.update(estado_dict.get("firmas", {}))
    _EXTENSIONES_REGISTRADAS.clear()
    _EXTENSIONES_REGISTRADAS.update(estado_dict.get("extensiones", {}))
