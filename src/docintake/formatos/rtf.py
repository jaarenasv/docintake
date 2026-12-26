r"""RTF: texto con striprtf; las imagenes (`\pict`) no se extraen y se avisan."""

from __future__ import annotations

import re

from striprtf.striprtf import rtf_to_text

from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo

_ANSICPG = re.compile(rb"\\ansicpg(\d{3,5})")
_CONTROL = re.compile(rb"\\([a-zA-Z]+)(-?\d{1,10})? ?")
_ESPECIAL = re.compile(rb"[{}\\]")
_UC_SIN_ARG = re.compile(r"\\uc(?![-\d])")
_U_FUERA_DE_RANGO = re.compile(r"\\u-?\d{7,}\??")
_MIN_ALNUM = 20
# Copias de respaldo que Word escribe junto a cada imagen: no son imagenes distintas.
_COPIAS = (b"nonshppict", b"shprslt")
_VACIO, _ASTERISCO, _OTRO = 0, 1, 2


def _recorrer(
    datos: bytes, incluir_copias: bool
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    r"""Recorre las llaves respetando escapes (`\\`, `\{`, `\}`) y los `\binN`.

    Devuelve (tramos_pict, tramos_bin). Un tramo de `\pict` es su grupo entero si `\pict` es su
    primera palabra de control; si no, va desde `\pict` hasta antes de la llave que cierra el
    grupo, para conservar el texto anterior. Un tramo de `\bin` es un `\binN` con su carga fuera de
    un `\pict` abierto. Los `\pict` de `\nonshppict` o `\shprslt` (copias) solo se anotan con
    `incluir_copias`, y un `\\pict` escapado nunca. Un `\binN` que pide mas bytes de los que quedan
    llega hasta el final, salvo en una copia: ahi descarta solo el resto del grupo de la copia.
    """
    n = len(datos)
    i, profundidad = 0, 0
    copia = None  # profundidad del grupo de copia en que estamos
    roto = None  # inicio de un `\bin` imposible dentro de una copia
    abiertos: list[tuple[int, int, bool]] = []  # (profundidad, inicio, es_grupo) de cada pict
    llaves: list[int] = []  # posicion de cada "{" abierta
    # Por cada "{" abierta, lo visto desde ella: _VACIO, _ASTERISCO (solo `\*` y espacios) u
    # _OTRO. Asi saber si un `\pict` es lo primero de su grupo no vuelve a mirar el grupo.
    vistos: list[int] = []
    picts: list[tuple[int, int]] = []
    bins: list[tuple[int, int]] = []
    while i < n:
        m = _ESPECIAL.search(datos, i)
        if m is None:
            break
        j = m.start()
        c = datos[j : j + 1]
        if vistos and vistos[-1] != _OTRO and datos[i:j].strip():
            vistos[-1] = _OTRO
        if c == b"{":
            profundidad += 1
            if vistos:
                vistos[-1] = _OTRO
            llaves.append(j)
            vistos.append(_VACIO)
            i = j + 1
        elif c == b"}":
            while abiertos and abiertos[-1][0] == profundidad:
                _, ini, es_grupo = abiertos.pop()
                picts.append((ini, j + 1 if es_grupo else j))
            if copia == profundidad:
                if roto is not None:
                    bins.append((roto, j))
                    roto = None
                copia = None
            profundidad -= 1
            if llaves:
                llaves.pop()
                vistos.pop()
            i = j + 1
        else:  # c == b"\\"
            cm = _CONTROL.match(datos, j)
            if cm is None:  # escape de un solo caracter: \\ \{ \} \' etc.
                if vistos:
                    asterisco = vistos[-1] == _VACIO and datos[j + 1 : j + 2] == b"*"
                    vistos[-1] = _ASTERISCO if asterisco else _OTRO
                i = j + 2
                continue
            nombre = cm.group(1)
            i = cm.end()
            es_grupo = bool(vistos) and vistos[-1] != _OTRO
            if vistos:
                vistos[-1] = _OTRO
            if nombre in _COPIAS and copia is None:
                copia = profundidad
            elif nombre == b"pict" and (copia is None or incluir_copias):
                abiertos.append((profundidad, llaves[-1] if es_grupo else j, es_grupo))
            elif nombre == b"bin":
                fin = _fin_bin(cm)
                if fin > n and copia is not None:
                    if not abiertos and roto is None:
                        roto = j
                    continue
                i = min(fin, n)
                if not abiertos:  # dentro de un pict, su tramo ya lo cubre
                    bins.append((j, i))
    # picts y copias sin cerrar (RTF truncado): llegan hasta el final
    picts.extend((ini, n) for _, ini, _ in abiertos)
    if roto is not None:
        bins.append((roto, n))
    picts.sort()
    bins.sort()
    return picts, bins


def _fin_bin(cm: re.Match[bytes]) -> int:
    r"""Fin de la carga de un `\binN`; sin N o con N negativo no hay carga."""
    arg = cm.group(2)
    if not arg or arg.startswith(b"-"):
        return cm.end()
    return cm.end() + int(arg)


def _imagenes(datos: bytes, incluir_copias: bool = False) -> list[tuple[int, int]]:
    r"""Tramos (inicio, fin) de los grupos con `\pict` que son imagenes distintas."""
    picts, _ = _recorrer(datos, incluir_copias)
    return picts


def _sin_imagenes(rtf: str) -> str:
    r"""Cambia por `{}` cada `\pict` (tambien los de las copias) y cada `\binN` con su carga.

    Dejar `{}` evita que una palabra de control anterior se pegue al texto que sigue.
    """
    datos = rtf.encode("latin-1", errors="replace")
    picts, bins = _recorrer(datos, incluir_copias=True)
    trozos, pos = [], 0
    for ini, fin in sorted(picts + bins):
        if ini >= pos:
            trozos += (datos[pos:ini], b"{}")
            pos = fin
    trozos.append(datos[pos:])
    return b"".join(trozos).decode("latin-1")


def rtf_a_texto(rtf: str, codificacion: str = "cp1252") -> str:
    r"""Texto plano de un RTF ya decodificado (ASCII con escapes), sin imagenes ni datos binarios.

    Nunca lanza: si striprtf falla con un RTF mal formado, reintenta sin tokens invalidos; si aun
    asi falla, devuelve "". `codificacion` solo rige si el RTF no declara `\ansicpgNNNN`.
    """
    limpio = _sin_imagenes(rtf)
    try:
        return rtf_to_text(limpio, encoding=codificacion, errors="replace")
    except (ValueError, TypeError, OverflowError, LookupError, IndexError):
        pass
    try:
        limpio = _U_FUERA_DE_RANGO.sub("", _UC_SIN_ARG.sub("", limpio))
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
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["sin_texto"], paginas=None, hojas=None)
    estado = "parcial" if imagenes else "ok"
    return Conversion(
        estado=estado, tramos=[Tramo("seccion:1", texto)], avisos=avisos, paginas=None,
        hojas=None)


registrar("rtf", convertir_rtf)
