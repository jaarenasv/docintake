"""Render de paginas de PDF a PNG (para planos y paginas escaneadas), en un hijo aislado."""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from pathlib import Path

from docintake.aislamiento import MEMORIA_POR_DEFECTO, Falla, ejecutar_aislado
from docintake.tipos import Limites

DPI_MAXIMO = 300


class RenderFallido(Exception):
    """El render no se pudo hacer por el documento o el entorno, no por mal uso.

    `motivo` es un codigo corto: archivo_grande | tiempo | hijo_caido | memoria | error |
    no_se_pudo_abrir. Nunca lleva contenido ni nombre del documento.
    """

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


def _tamano_final(ancho_pt: float, alto_pt: float, escala: float) -> tuple[int, int]:
    return math.ceil(ancho_pt * escala), math.ceil(alto_pt * escala)


def _escala_para(ancho_pt: float, alto_pt: float, dpi: int, max_pixeles: int) -> float:
    escala = dpi / 72
    ancho, alto = _tamano_final(ancho_pt, alto_pt, escala)
    if ancho * alto > max_pixeles:
        escala = math.sqrt(max_pixeles / (ancho_pt * alto_pt))
        while math.prod(_tamano_final(ancho_pt, alto_pt, escala)) > max_pixeles:
            escala *= 0.999  # el redondeo hacia arriba nunca debe pasar el tope
    return escala


def _renderizar(datos: bytes, paginas: list[int], dpi: int, max_pixeles: int) -> tuple:
    """Corre en el hijo. Devuelve ("ok", [png]) | ("pagina_inexistente",) |
    ("no_se_pudo_abrir",)."""
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(datos)
    except Exception:  # noqa: BLE001 - corrupto o con contrasena; sin detalle del documento
        return ("no_se_pudo_abrir",)
    try:
        if any(n < 1 or n > len(doc) for n in paginas):
            return ("pagina_inexistente",)
        salida: list[bytes] = []
        for n in paginas:
            pagina = doc[n - 1]
            try:
                ancho_pt, alto_pt = pagina.get_size()
                escala = _escala_para(ancho_pt, alto_pt, dpi, max_pixeles)
                buf = io.BytesIO()
                pagina.render(scale=escala).to_pil().save(buf, format="PNG")
                salida.append(buf.getvalue())
            finally:
                pagina.close()
        return ("ok", salida)
    finally:
        doc.close()


def renderizar_paginas(
    pdf: bytes | Path,
    paginas: Sequence[int],
    *,
    dpi: int = 150,
    max_paginas: int = 20,
    max_pixeles: int = 40_000_000,
) -> list[bytes]:
    """PNG de las paginas pedidas (1-indexadas), en el orden dado.

    Mal uso (`dpi` fuera de 1..300, `paginas` vacio, pagina < 1 o inexistente, mas de
    `max_paginas`, `max_pixeles` <= 0) lanza `ValueError`. Si una pagina excede `max_pixeles` al
    dpi pedido, se baja la escala de esa pagina para que quepa. Un documento que no se puede
    abrir (corrupto, con contrasena), un archivo mayor al tope por defecto, o un fallo del hijo
    (tiempo, memoria) lanza `RenderFallido` con un codigo corto.
    """
    if not isinstance(pdf, bytes | Path):
        raise TypeError("pdf debe ser bytes o Path")
    paginas = list(paginas)
    if not 0 < dpi <= DPI_MAXIMO:
        raise ValueError(f"dpi debe estar entre 1 y {DPI_MAXIMO}")
    if not paginas:
        raise ValueError("paginas no puede estar vacio")
    if len(paginas) > max_paginas:
        raise ValueError(f"mas de {max_paginas} paginas")
    if any(not isinstance(n, int) or n < 1 for n in paginas):
        raise ValueError("las paginas se numeran desde 1")
    if max_pixeles <= 0:
        raise ValueError("max_pixeles debe ser positivo")

    limites = Limites()
    if isinstance(pdf, Path):
        if pdf.stat().st_size > limites.archivo_bytes:
            raise RenderFallido("archivo_grande")
        datos = pdf.read_bytes()
    else:
        datos = pdf
    if len(datos) > limites.archivo_bytes:
        raise RenderFallido("archivo_grande")

    salida = ejecutar_aislado(
        _renderizar, datos, paginas, dpi, max_pixeles,
        segundos=limites.segundos, memoria_bytes=MEMORIA_POR_DEFECTO,
    )  # fmt: skip
    if isinstance(salida, Falla):
        raise RenderFallido(salida.codigo)
    if salida[0] == "pagina_inexistente":
        raise ValueError("pagina inexistente en el documento")
    if salida[0] != "ok":
        raise RenderFallido(salida[0])
    return salida[1]
