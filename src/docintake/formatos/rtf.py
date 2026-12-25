"""RTF: texto con striprtf; las imagenes (`\\pict`) no se extraen y se avisan."""

from __future__ import annotations

import re

from striprtf.striprtf import rtf_to_text

from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo

_ANSICPG = re.compile(rb"\\ansicpg(\d{3,5})")
_BIN = re.compile(rb"\\bin(\d+)")
_CONTROL = re.compile(rb"\\([a-zA-Z]+)(-?\d{1,10})? ?")
_UC_SIN_ARG = re.compile(r"\\uc(?![-\d])")
_U_FUERA_DE_RANGO = re.compile(r"\\u-?\d{7,}\??")
_MIN_ALNUM = 20
# Copias de respaldo que Word escribe junto a cada imagen: no son imagenes distintas.
_COPIAS = (b"nonshppict", b"shprslt")


def _imagenes(datos: bytes, incluir_copias: bool = False) -> list[tuple[int, int]]:
    """Tramos (inicio, fin) de los grupos con `\\pict` que son imagenes distintas.

    Recorre las llaves respetando escapes (`\\\\`, `\\{`, `\\}`) y los `\\binN`; ignora los `\\pict` que
    estan dentro de `\\nonshppict` o `\\shprslt` (copias) y no cuenta un `\\\\pict` escapado."""
    n = len(datos)
    i, profundidad = 0, 0
    copia = None  # profundidad del grupo de copia en que estamos
    abiertos: list[tuple[int, int]] = []  # (profundidad, inicio) de picts abiertos
    llaves: list[int] = []  # posicion de cada "{" abierta
    salida: list[tuple[int, int]] = []
    while i < n:
        c = datos[i : i + 1]
        if c == b"{":
            profundidad += 1
            llaves.append(i)
            i += 1
        elif c == b"}":
            if abiertos and abiertos[-1][0] == profundidad:
                salida.append((abiertos.pop()[1], i + 1))
            if copia == profundidad:
                copia = None
            profundidad -= 1
            if llaves:
                llaves.pop()
            i += 1
        elif c == b"\\":
            m = _CONTROL.match(datos, i)
            if m is None:  # escape de un solo caracter: \\ \{ \} \' etc.
                i += 2
                continue
            nombre = m.group(1)
            if nombre in _COPIAS and copia is None and not incluir_copias:
                copia = profundidad
            elif nombre == b"pict" and copia is None:
                abiertos.append((profundidad, llaves[-1] if llaves else i))
            elif nombre == b"bin" and m.group(2) and not m.group(2).startswith(b"-"):
                i = max(m.end(), min(m.end() + int(m.group(2)), n))
                continue
            i = m.end()
        else:
            i += 1
    # picts sin cerrar (RTF truncado): llegan hasta el final
    salida.extend((ini, n) for _, ini in abiertos)
    return salida


def _sin_imagenes(rtf: str) -> str:
    """Quita los grupos `\\pict` (y los `\\bin` inutilizables) para reintentar con striprtf."""
    datos = rtf.encode("latin-1", errors="replace")
    trozos, pos = [], 0
    for ini, fin in sorted(_imagenes(datos, incluir_copias=True)):
        if ini >= pos:
            trozos.append(datos[pos:ini])
            pos = fin
    trozos.append(datos[pos:])
    return b"".join(trozos).decode("latin-1")


def rtf_a_texto(rtf: str, codificacion: str = "cp1252") -> str:
    """Texto plano de un RTF ya decodificado (ASCII con escapes). Nunca lanza: si striprtf
    falla con un RTF mal formado, reintenta sin imagenes y sin tokens invalidos; si aun asi
    falla, devuelve "". `codificacion` solo rige si el RTF no declara `\\ansicpgNNNN`."""
    try:
        return rtf_to_text(rtf, encoding=codificacion, errors="replace")
    except (ValueError, TypeError, OverflowError, LookupError, IndexError):
        pass
    try:
        limpio = _U_FUERA_DE_RANGO.sub("", _UC_SIN_ARG.sub("", _sin_imagenes(rtf)))
        return rtf_to_text(limpio, encoding=codificacion, errors="replace")
    except Exception:  # noqa: BLE001 - contrato: nunca lanza con un RTF mal formado
        return ""


def _codificacion(datos: bytes) -> str:
    m = _ANSICPG.search(datos[:4096])
    if m is not None:
        try:
            nombre = f"cp{int(m.group(1))}"
            "".encode(nombre)
            return nombre
        except LookupError:
            pass
    return "cp1252"


def convertir_rtf(datos: bytes, contexto: Contexto) -> Conversion:
    imagenes = len(_imagenes(datos))
    texto = rtf_a_texto(datos.decode("latin-1"), _codificacion(datos)).strip()
    avisos = [f"imagenes_no_extraidas:{imagenes}"] if imagenes else []
    hay_texto = sum(c.isalnum() for c in texto) >= _MIN_ALNUM
    if imagenes and not hay_texto:
        return Conversion(estado="requiere_ocr", tramos=[], avisos=avisos, paginas=None, hojas=None)
    if not texto:
        return Conversion(estado="no_soportado", tramos=[], avisos=["sin_texto"], paginas=None, hojas=None)
    estado = "parcial" if imagenes else "ok"
    return Conversion(estado=estado, tramos=[Tramo("seccion:1", texto)], avisos=avisos, paginas=None, hojas=None)


registrar("rtf", convertir_rtf)
