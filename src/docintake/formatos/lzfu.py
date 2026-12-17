"""Descompresion de RTF comprimido (`PidTagRtfCompressed`, [MS-OXRTFCP]): formatos `LZFu` y `MELA`.

La entrada es de un tercero: el tamano que declara la cabecera no se usa para reservar memoria; el
resultado se corta en `maximo` bytes.
"""

from __future__ import annotations

import struct

_LZFU = b"LZFu"
_MELA = b"MELA"
_TOPE_POR_DEFECTO = 64 * 2**20
_PREBUFFER = (
    b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern "
    b"\\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier{\\colortbl\\red0\\green0"
    b"\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx"
)
assert len(_PREBUFFER) == 207


def descomprimir(datos: bytes, maximo: int = _TOPE_POR_DEFECTO) -> bytes:
    """RTF sin comprimir. Lanza `ValueError` si no es LZFu/MELA valido o si el resultado pasaria de
    `maximo` bytes. No verifica el CRC; si la entrada se acaba antes de la marca de fin devuelve lo
    obtenido hasta ahi."""
    if len(datos) < 16:
        raise ValueError("cabecera de RTF comprimido incompleta")
    _, bruto, magia, _ = struct.unpack_from("<II4sI", datos)
    cuerpo = memoryview(datos)[16:]
    if magia == _MELA:
        if min(bruto, len(cuerpo)) > maximo:
            raise ValueError("RTF sin comprimir demasiado grande")
        return bytes(cuerpo[: min(bruto, len(cuerpo))])
    if magia != _LZFU:
        raise ValueError("no es RTF comprimido (LZFu/MELA)")
    dic = bytearray(_PREBUFFER).ljust(4096, b"\x00")
    escritura = 207
    salida = bytearray()
    i, n = 0, len(cuerpo)
    while i < n:
        control = cuerpo[i]
        i += 1
        for bit in range(8):
            if i >= n:
                return bytes(salida)
            if not (control >> bit) & 1:
                b = cuerpo[i]
                i += 1
                salida.append(b)
                dic[escritura] = b
                escritura = (escritura + 1) & 4095
            else:
                if i + 1 >= n:
                    return bytes(salida)
                ref = (cuerpo[i] << 8) | cuerpo[i + 1]
                i += 2
                desde, largo = ref >> 4, (ref & 15) + 2
                if desde == escritura:  # marca de fin
                    return bytes(salida)
                for _ in range(largo):
                    b = dic[desde]
                    desde = (desde + 1) & 4095
                    salida.append(b)
                    dic[escritura] = b
                    escritura = (escritura + 1) & 4095
            if len(salida) > maximo:
                raise ValueError("RTF descomprimido demasiado grande")
    return bytes(salida)
