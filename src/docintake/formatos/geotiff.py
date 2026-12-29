"""GeoTIFF y BigTIFF: metadatos geograficos y del raster como tablas Markdown.

`leer` toma solo las etiquetas del primer directorio, sin decodificar pixeles. Una tabla lleva las
propiedades (tamano, tipo de dato, sistema de coordenadas, extension...) y otra, si los hay, los
metadatos GDAL. La extension va en el sistema de coordenadas del archivo, sin reproyectar.

Con una banda de mas de 8 bits se agregan minimo, maximo y promedio; si no se pueden calcular sale
el aviso `raster_sin_estadisticas`. Las de 8 bits o menos pasan ademas por OCR. De un archivo que
supera el tope de entrada salen solo los metadatos (`convertir_ruta`).
"""

from __future__ import annotations

import io
import math
import struct
import time
from dataclasses import dataclass

from docintake.formatos.tablas import tabla_markdown
from docintake.registro import Contexto, Conversion
from docintake.tipos import Tramo

_TOPE_VALOR = 1 << 20  # bytes por etiqueta: una mayor no se lee (tablas de tiras, no metadatos)
_FORMATOS = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q", 17: "q"}

# Etiquetas TIFF
_ANCHO, _ALTO, _BITS, _COMPRESION, _BANDAS, _FORMATO = 256, 257, 258, 259, 277, 339
_ESCALA, _PUNTOS, _MATRIZ = 33550, 33922, 34264
_DIRECTORIO, _TEXTOS = 34735, 34737
_XML_GDAL, _SIN_DATOS = 42112, 42113

# Claves geograficas: van dentro de _DIRECTORIO, no son etiquetas TIFF
_MODELO, _TIPO_PIXEL, _CITA = 1024, 1025, 1026
_GEOGRAFICO, _CITA_GEOGRAFICO, _UNIDAD_ANGULAR = 2048, 2049, 2054
_PROYECTADO, _CITA_PROYECTADO, _UNIDAD_LINEAL = 3072, 3073, 3076
_VERTICAL = 4096
_SIN_CODIGO = (None, 0, 32767)  # falta, sin definir o definido por el usuario

_COMPRESIONES = {
    1: "ninguna", 2: "CCITT", 3: "CCITT", 4: "CCITT", 5: "LZW", 7: "JPEG", 8: "deflate",
    32773: "PackBits", 32946: "deflate", 34887: "LERC", 50000: "ZSTD", 50001: "WebP",
}
_TIPOS = {1: "uint", 2: "int", 3: "float", 5: "complejo entero de ", 6: "complex"}
_UNIDADES = {9001: "metro", 9002: "pie", 9003: "pie topográfico (EE. UU.)", 9102: "grado"}


@dataclass(frozen=True)
class Geo:
    """Metadatos de un GeoTIFF: filas de las dos tablas y lo que necesitan las estadisticas."""

    filas: list[list[str | None]]
    gdal: list[list[str | None]]
    ancho: int
    alto: int
    bandas: int
    bits: int
    formato: int
    sin_datos: str


def _etiquetas(f) -> dict[int, tuple | str]:
    """Etiquetas del primer directorio de un TIFF o BigTIFF, sin leer pixeles. {} si no es TIFF.
    Lanza struct.error u OSError si esta truncado."""
    f.seek(0)
    cabecera = f.read(8)
    orden = {b"II": "<", b"MM": ">"}.get(cabecera[:2])
    if orden is None:
        return {}
    (version,) = struct.unpack(orden + "H", cabecera[2:4])
    if version == 42:
        (inicio,) = struct.unpack(orden + "I", cabecera[4:8])
        fmt_n, fmt_e, hueco = "H", "HHI", 4
    elif version == 43:
        (inicio,) = struct.unpack(orden + "Q", f.read(8))
        fmt_n, fmt_e, hueco = "Q", "HHQ", 8
    else:
        return {}
    f.seek(inicio)
    (n,) = struct.unpack(orden + fmt_n, f.read(struct.calcsize(orden + fmt_n)))
    paso = struct.calcsize(orden + fmt_e) + hueco
    crudo = f.read(min(n, 4096) * paso)
    salida: dict[int, tuple | str] = {}
    for i in range(len(crudo) // paso):
        trozo = crudo[i * paso:(i + 1) * paso]
        numero, tipo, cuenta = struct.unpack(orden + fmt_e, trozo[:-hueco])
        formato = "s" if tipo == 2 else _FORMATOS.get(tipo)
        if formato is None:
            continue
        largo = cuenta * struct.calcsize(orden + formato)
        if largo > _TOPE_VALOR:
            continue
        valor = trozo[-hueco:][:largo]
        if largo > hueco:
            f.seek(struct.unpack(orden + ("I" if hueco == 4 else "Q"), trozo[-hueco:])[0])
            valor = f.read(largo)
        if tipo == 2:
            salida[numero] = valor.split(b"\0")[0].decode("utf-8", "replace")
        else:
            salida[numero] = struct.unpack(f"{orden}{cuenta}{formato}", valor)
    return salida


def _numeros(etiquetas: dict[int, tuple | str], numero: int) -> tuple:
    """Valores numericos de una etiqueta; () si falta o es texto."""
    valor = etiquetas.get(numero, ())
    return () if isinstance(valor, str) else valor


def _texto(etiquetas: dict[int, tuple | str], numero: int) -> str:
    valor = etiquetas.get(numero, "")
    return valor if isinstance(valor, str) else ""


def _claves(etiquetas: dict[int, tuple | str]) -> dict[int, int | str]:
    """Claves geograficas: numero -> codigo o texto. Truncado, solo los grupos completos."""
    directorio = _numeros(etiquetas, _DIRECTORIO)
    textos = _texto(etiquetas, _TEXTOS)
    salida: dict[int, int | str] = {}
    for i in range(4, len(directorio) - 3, 4):
        clave, donde, cuenta, valor = directorio[i:i + 4]
        if donde == 0:
            salida[clave] = valor
        elif donde == _TEXTOS:
            salida[clave] = textos[valor:valor + cuenta].rstrip("|").strip()
    return salida


def _epsg(codigo: int | str | None) -> str | None:
    return None if codigo in _SIN_CODIGO or isinstance(codigo, str) else f"EPSG:{codigo}"


def _filas_sistema(claves: dict[int, int | str]) -> list[list[str | None]]:
    """Sistema de coordenadas, sistema vertical y unidad."""
    # Un proyectado sin codigo puede declarar ademas su geografico base: ese no es su sistema.
    proyectado = _PROYECTADO in claves or claves.get(_MODELO) == 1
    sistema, cita, unidad = (
        (_PROYECTADO, _CITA_PROYECTADO, _UNIDAD_LINEAL) if proyectado
        else (_GEOGRAFICO, _CITA_GEOGRAFICO, _UNIDAD_ANGULAR)
    )
    codigo = _epsg(claves.get(sistema))
    nombre = str(claves.get(cita) or claves.get(_CITA) or "")
    if codigo and nombre:
        texto = f"{codigo} ({nombre})"
    else:
        texto = codigo or nombre or "no declarado"
    filas: list[list[str | None]] = [["Sistema de coordenadas", texto]]
    if vertical := _epsg(claves.get(_VERTICAL)):
        filas.append(["Sistema vertical", vertical])
    medida = claves.get(unidad)
    if nombre_unidad := _UNIDADES.get(medida) or _epsg(medida):
        filas.append(["Unidad", nombre_unidad])
    return filas


def _afin(etiquetas: dict[int, tuple | str]) -> tuple[float, ...] | None:
    """(a, b, c, d, e, f): x = a*col + b*fila + c; y = d*col + e*fila + f. None si no hay."""
    m = _numeros(etiquetas, _MATRIZ)
    if len(m) == 16:
        return m[0], m[1], m[3], m[4], m[5], m[7]
    escala, puntos = _numeros(etiquetas, _ESCALA), _numeros(etiquetas, _PUNTOS)
    if len(escala) < 2 or len(puntos) < 6:
        return None
    sx, sy = escala[:2]
    col, fila, _, x, y, _ = puntos[:6]
    return sx, 0.0, x - col * sx, 0.0, -sy, y + fila * sy


def _filas_extension(
    etiquetas: dict[int, tuple | str], es_punto: bool, ancho: int, alto: int
) -> list[list[str | None]]:
    """Tamano de pixel y extension por los bordes, o la cantidad de puntos de control."""
    afin = _afin(etiquetas)
    if afin is None:
        puntos = len(_numeros(etiquetas, _PUNTOS)) // 6
        return [["Puntos de control", str(puntos)]] if puntos > 1 else []
    a, b, c, d, e, f = afin
    medio = 0.5 if es_punto else 0.0  # la coordenada es del centro del pixel
    esquinas = [(col, fila) for col in (-medio, ancho - medio) for fila in (-medio, alto - medio)]
    xs = [a * col + b * fila + c for col, fila in esquinas]
    ys = [d * col + e * fila + f for col, fila in esquinas]
    return [
        ["Tamaño de píxel", f"{math.hypot(a, d):.12g} × {math.hypot(b, e):.12g}"],
        ["Oeste", f"{min(xs):.12g}"], ["Sur", f"{min(ys):.12g}"],
        ["Este", f"{max(xs):.12g}"], ["Norte", f"{max(ys):.12g}"],
    ]


def _filas_gdal(xml: str) -> list[list[str | None]]:
    """Metadatos GDAL; [] si no hay o el XML es invalido o prohibido."""
    from xml.etree.ElementTree import ParseError

    from defusedxml.common import DefusedXmlException
    from defusedxml.ElementTree import fromstring

    if not xml.strip():
        return []
    try:
        raiz = fromstring(xml)
    except (ParseError, DefusedXmlException, ValueError):
        return []
    filas: list[list[str | None]] = []
    for item in raiz.iter("Item"):
        nombre, banda = item.get("name", ""), item.get("sample", "")
        if banda.isdecimal():
            nombre += f" (banda {int(banda) + 1})"
        filas.append([nombre, (item.text or "").strip()])
    return filas


def leer(f) -> Geo | None:
    """Metadatos de un archivo binario abierto; None si no es GeoTIFF o esta truncado."""
    try:
        etiquetas = _etiquetas(f)
    except (struct.error, OSError, OverflowError, ValueError):
        return None
    if not (_DIRECTORIO in etiquetas or _MATRIZ in etiquetas
            or (_ESCALA in etiquetas and _PUNTOS in etiquetas)):
        return None

    def uno(numero: int, defecto: int) -> int:
        return (_numeros(etiquetas, numero) or (defecto,))[0]

    ancho, alto, bandas = uno(_ANCHO, 0), uno(_ALTO, 0), uno(_BANDAS, 1)
    bits, formato, compresion = uno(_BITS, 1), uno(_FORMATO, 1), uno(_COMPRESION, 1)
    if not ancho or not alto:
        return None
    claves = _claves(etiquetas)
    sin_datos = _texto(etiquetas, _SIN_DATOS).strip()
    filas: list[list[str | None]] = [
        ["Tamaño", f"{ancho} × {alto} píxeles"],
        ["Bandas", str(bandas)],
        ["Tipo de dato", f"{_TIPOS.get(formato, 'desconocido de ')}{bits}"],
        ["Compresión", _COMPRESIONES.get(compresion, f"código {compresion}")],
        *_filas_sistema(claves),
        *_filas_extension(etiquetas, claves.get(_TIPO_PIXEL) == 2, ancho, alto),
    ]
    if sin_datos:
        filas.append(["Valor sin datos", sin_datos])
    return Geo(filas, _filas_gdal(_texto(etiquetas, _XML_GDAL)), ancho, alto, bandas, bits, formato,
               sin_datos)


def _estadisticas(geo: Geo, datos: bytes) -> list[list[str | None]] | None:
    """Minimo, maximo, promedio y pixeles sin datos; None si no se pudo medir."""
    import numpy as np
    from PIL import Image

    from docintake.formatos.imagen import _MAX_PIXELES

    if geo.ancho * geo.alto > _MAX_PIXELES:
        return None
    anterior = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None  # el tope propio manda
    try:
        with Image.open(io.BytesIO(datos), formats=["TIFF"]) as im:
            valores = np.asarray(im)
    except (OSError, ValueError, SyntaxError, TypeError, KeyError):
        return None
    finally:
        Image.MAX_IMAGE_PIXELS = anterior
    if valores.ndim != 2 or (geo.formato == 1 and valores.min() < 0):
        return None  # Pillow lee los uint32 como int32: los grandes salen negativos
    flotante = valores.dtype.kind == "f"
    validos = ~np.isnan(valores) if flotante else np.ones(valores.shape, dtype=bool)
    try:
        nulo = float(geo.sin_datos)
    except ValueError:
        nulo = math.nan  # sin valor declarado, o no es un numero
    with np.errstate(over="ignore"):
        validos &= valores != (valores.dtype.type(nulo) if flotante else nulo)
    filas: list[list[str | None]] = []
    vacios = int(validos.size - np.count_nonzero(validos))
    if vacios < validos.size:
        medidos = valores[validos]
        filas += [["Mínimo", f"{medidos.min():.12g}"], ["Máximo", f"{medidos.max():.12g}"],
                  ["Promedio", f"{medidos.mean(dtype='float64'):.6g}"]]
    if vacios or geo.sin_datos:
        filas.append(["Píxeles sin datos", f"{100 * vacios / validos.size:.3g} %"])
    return filas


def _tramo(geo: Geo, extra: list[list[str | None]]) -> Tramo:
    texto = tabla_markdown([["Propiedad", "Valor"], *geo.filas, *extra])[0]
    if geo.gdal:
        texto += "\n\n" + tabla_markdown([["Metadato", "Valor"], *geo.gdal])[0]
    return Tramo("geotiff", texto)


def _ocr(datos: bytes, contexto: Contexto) -> tuple[str, str]:
    """(aviso, texto) del primer cuadro: los demas de un GeoTIFF son vistas reducidas."""
    from docintake.formatos import imagen

    inicio = time.monotonic()
    codigo, pdf, _ = imagen._a_pdf(datos, contexto.limites, primera=True)
    if pdf is None:
        return codigo, ""
    fin = min(contexto._fin, inicio + contexto.limites.segundos)
    resultado = imagen.ocr_pdf(pdf, [1], segundos=fin - time.monotonic() - imagen._MARGEN_OCR,
                               trabajo=contexto.trabajo)
    if isinstance(resultado, str):
        return resultado, ""
    texto = resultado.get(1, "")
    if sum(c.isalnum() for c in texto) < imagen._MIN_ALNUM:
        return "ocr_sin_resultado", ""
    return "ocr:[1]", texto


def convertir(geo: Geo, datos: bytes, contexto: Contexto) -> Conversion:
    """Metadatos y, segun el raster, sus estadisticas (una banda de mas de 8 bits) u OCR (8 o
    menos). Si el OCR falta o falla, los metadatos salen igual (`parcial`)."""
    if geo.bits <= 8:
        aviso, texto = _ocr(datos, contexto)
        tramos = [_tramo(geo, [])] + ([Tramo("pagina:1", texto)] if texto else [])
        completo = aviso in ("ocr:[1]", "ocr_sin_resultado")
        return Conversion(estado="ok" if completo else "parcial", tramos=tramos, avisos=[aviso])
    medidas = _estadisticas(geo, datos) if geo.bandas == 1 else []
    avisos = ["raster_sin_estadisticas"] if medidas is None else []
    return Conversion(estado="ok", tramos=[_tramo(geo, medidas or [])], avisos=avisos)


def convertir_ruta(ruta: str, contexto: Contexto) -> Conversion | None:
    """Solo los metadatos de un archivo que supera el tope; None si no es GeoTIFF."""
    with open(ruta, "rb") as f:
        geo = leer(f)
    if geo is None:
        return None
    return Conversion(
        estado="parcial", tramos=[_tramo(geo, [])], avisos=["geotiff_solo_metadatos"])
