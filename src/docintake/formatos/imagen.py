"""Imagenes sueltas (JPG, PNG, TIFF) por OCR, con cada cuadro como pagina de un PDF temporal.

Se reutiliza `ocr_pdf` (una sola orquestacion de OCRmyPDF + Tesseract, mismos plazos y grupos de
procesos que los PDF escaneados).

- Tope de pixeles por cuadro (`_MAX_PIXELES`, igual que `render.renderizar_paginas`): se mide con la
  cabecera, sin decodificar los pixeles. Si lo supera: `rechazado` con aviso `imagen_grande`. El
  limite de bombas de descompresion de Pillow se desactiva solo durante la lectura (el tope propio
  lo reemplaza), de modo que `DecompressionBombError` nunca sale del conversor.
- Orientacion: se aplica EXIF Orientation a cada cuadro antes de pasarlo al PDF.
- Resolucion: la del archivo (`dpi`) si es creible (50 a 4800); si no hay, `_DPI_POR_DEFECTO`
  (300, la de un escaneo de oficina). Solo fija el tamano de pagina del PDF temporal.
- Cuadros (solo TIFF de varias paginas; MPO y APNG cuentan como una): uno por pagina,
  `pagina:<n>`. Mas de `limites.pdf_paginas`: los sobrantes no se procesan
  (`paginas_truncadas:<total>`, estado `parcial`).
- Un cuadro con >= 20 caracteres alfanumericos tras el OCR cuenta como texto (aviso `ocr:[n,...]`).
  Nada legible en todo el documento: `requiere_ocr` con `ocr_sin_resultado`; algunos cuadros:
  `parcial` con `paginas_sin_texto:[...]`. Sin los binarios: `requiere_ocr` + `ocr_no_disponible`.
  Fallo del OCR: `requiere_ocr` + `ocr_fallido`. Plazo vencido: `rechazado` + `tiempo`.
- Datos que no se pueden decodificar: `no_soportado` con aviso `imagen_corrupta`.

Corre dentro del hijo aislado. No registra ni devuelve texto del documento ni de las herramientas.
"""

from __future__ import annotations

import io
import time

from docintake.ocr import ocr_pdf
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Limites, Tramo

_MAX_PIXELES = 40_000_000  # por cuadro; igual que el tope por defecto de renderizar_paginas
_MIN_ALNUM = 20
_MARGEN_OCR = 2.0
_DPI_POR_DEFECTO = 300
_DPI_MIN, _DPI_MAX = 50, 4800  # fuera de este rango la resolucion declarada no es creible


def _dpi(im) -> int:
    """Resolucion declarada por el archivo, o `_DPI_POR_DEFECTO` si falta o no es creible."""
    try:
        x, y = im.info.get("dpi")
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return _DPI_POR_DEFECTO
    if _DPI_MIN <= x <= _DPI_MAX and _DPI_MIN <= y <= _DPI_MAX:
        return round((x + y) / 2)
    return _DPI_POR_DEFECTO


def _a_modo_pdf(im):
    """Convierte el cuadro a un modo que Pillow guarda en PDF (1, L o RGB), aplanando el alfa
    sobre blanco."""
    from PIL import Image

    if im.mode in ("1", "L", "RGB"):
        return im
    if im.mode.startswith("I;16") or im.mode in ("I", "F"):
        return im.convert("I").point(lambda v: v / 256).convert("L")
    if im.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in im.info:
        rgba = im.convert("RGBA")
        fondo = Image.new("RGB", rgba.size, "white")
        fondo.paste(rgba, mask=rgba.getchannel("A"))
        return fondo
    return im.convert("RGB")


def _unir_paginas(paginas: list[bytes]) -> bytes:
    import pypdfium2 as pdfium

    if len(paginas) == 1:
        return paginas[0]
    destino = pdfium.PdfDocument.new()
    for pdf in paginas:
        fuente = pdfium.PdfDocument(pdf)
        destino.import_pages(fuente)
        fuente.close()
    salida = io.BytesIO()
    destino.save(salida)
    destino.close()
    return salida.getvalue()


def _a_pdf(
    datos: bytes, limites: Limites, *, primera: bool = False
) -> tuple[str, bytes | None, int]:
    """("ok", pdf, total_cuadros) | ("imagen_grande"|"imagen_corrupta", None, 0).

    Con primera=True se trata la imagen incrustada como una sola pagina.
    Solo se convierten los primeros `limites.pdf_paginas` cuadros; `total_cuadros` es el real.
    """
    from PIL import Image, ImageOps

    anterior = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None  # el tope propio manda; Pillow no debe lanzar por tamano
    try:
        with Image.open(
            io.BytesIO(datos), formats=["PNG", "JPEG", "TIFF", "GIF", "BMP", "WEBP"]
        ) as im:
            # solo el TIFF es de varias paginas; MPO (varias vistas) y APNG (animacion) no.
            total = max(1, getattr(im, "n_frames", 1)) if not primera and im.format == "TIFF" else 1
            procesar = min(total, limites.pdf_paginas)
            for n in range(total):  # solo cabeceras: seek no decodifica los pixeles
                im.seek(n)
                if im.width * im.height > _MAX_PIXELES:
                    return "imagen_grande", None, 0
            paginas: list[bytes] = []
            for n in range(procesar):
                im.seek(n)
                dpi = _dpi(im)
                cuadro = _a_modo_pdf(ImageOps.exif_transpose(im))  # fotos de movil: Orientation
                cuadro.load()
                buf = io.BytesIO()
                cuadro.save(buf, format="PDF", resolution=dpi, quality=95)
                paginas.append(buf.getvalue())
                del cuadro
        return "ok", _unir_paginas(paginas), total
    except Exception:  # noqa: BLE001 - datos rotos o truncados; sin detalle del documento
        return "imagen_corrupta", None, 0
    finally:
        Image.MAX_IMAGE_PIXELS = anterior


def convertir_imagen(datos: bytes, contexto: Contexto) -> Conversion:
    from docintake.formatos import geotiff

    geo = geotiff.leer(io.BytesIO(datos))
    if geo is not None:
        return geotiff.convertir(geo, datos, contexto)
    inicio = time.monotonic()
    codigo, pdf, total = _a_pdf(datos, contexto.limites)
    if pdf is None:
        estado = "rechazado" if codigo == "imagen_grande" else "no_soportado"
        return Conversion(estado=estado, tramos=[], avisos=[codigo], paginas=None, hojas=None)
    procesadas = min(total, contexto.limites.pdf_paginas)
    avisos: list[str] = []
    fin = min(contexto._fin, inicio + contexto.limites.segundos)
    restante = fin - time.monotonic() - _MARGEN_OCR
    resultado = ocr_pdf(pdf, range(1, procesadas + 1), segundos=restante,
                       trabajo=contexto.trabajo)
    if isinstance(resultado, str):
        if resultado == "tiempo":
            return Conversion(
                estado="rechazado", tramos=[], avisos=["tiempo"], paginas=total, hojas=None)
        return Conversion(
            estado="requiere_ocr", tramos=[], avisos=[resultado], paginas=total,
            hojas=None)  # ocr_no_disponible | ocr_fallido
    tramos: list[Tramo] = []
    leidas: list[int] = []
    for n in range(1, procesadas + 1):
        texto = resultado.get(n, "")
        if sum(c.isalnum() for c in texto) >= _MIN_ALNUM:
            leidas.append(n)
            tramos.append(Tramo(f"pagina:{n}", texto))
    sin_texto = [n for n in range(1, procesadas + 1) if n not in leidas]
    if leidas:
        avisos.append("ocr:[" + ",".join(map(str, leidas)) + "]")
    if not leidas:
        avisos.append("ocr_sin_resultado")
    elif sin_texto:
        avisos.append("paginas_sin_texto:[" + ",".join(map(str, sin_texto)) + "]")
    if total > procesadas:
        avisos.append(f"paginas_truncadas:{total}")
    if not leidas:
        return Conversion(
            estado="requiere_ocr", tramos=[], avisos=avisos, paginas=total, hojas=None)
    parcial = bool(sin_texto) or total > procesadas
    return Conversion(
        estado="parcial" if parcial else "ok", tramos=tramos, avisos=avisos, paginas=total,
        hojas=None)


registrar("imagen", convertir_imagen)
