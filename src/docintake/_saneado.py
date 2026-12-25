"""Saneado de texto para salida: escapa controles y nombres no UTF-8."""

from __future__ import annotations


def visible(texto: str) -> str:
    """Escapa los caracteres no imprimibles (ESC, controles, nombres no UTF-8): un nombre de archivo
    nunca manda secuencias a la terminal."""
    return "".join(
        c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in texto
    )
