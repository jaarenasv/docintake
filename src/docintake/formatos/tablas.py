"""Tablas Markdown compartidas por los formatos (PDF, XLSX)."""

from __future__ import annotations


def _celda(valor: object) -> str:
    texto = "" if valor is None else " ".join(str(valor).split())
    return texto.replace("|", "\\|")


def tabla_markdown(filas: list[list[str | None]]) -> tuple[str, bool]:
    """Tabla Markdown y si es dudosa. Dudosa = filas de largo distinto, o encabezado con
    alguna celda vacia (pdfplumber no pudo reconstruir bien la rejilla)."""
    ancho = max(len(f) for f in filas)
    dudosa = any(len(f) != ancho for f in filas) or any(
        c is None or not str(c).strip() for c in filas[0]
    )
    norm = [[_celda(c) for c in f] + [""] * (ancho - len(f)) for f in filas]
    lineas = ["| " + " | ".join(norm[0]) + " |", "| " + " | ".join(["---"] * ancho) + " |"]
    lineas += ["| " + " | ".join(f) + " |" for f in norm[1:]]
    return "\n".join(lineas), dudosa
