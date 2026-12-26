"""Generador de archivos RAR5 sinteticos validos (un archivo almacenado sin compresion).

Segun la nota tecnica oficial de RARLAB "RAR 5.0 archive format".
"""

from __future__ import annotations

import zlib


def _vint(valor: int) -> bytes:
    """Codifica un entero en formato vint (7 bits por byte, bit 0x80 = continua)."""
    if valor == 0:
        return b"\x00"
    res = bytearray()
    while valor > 0:
        byte = valor & 0x7F
        valor >>= 7
        if valor:
            byte |= 0x80
        res.append(byte)
    return bytes(res)


def _crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def _cabecera(tipo: int, flags: int, datos: bytes, tamano_datos: int | None = None) -> bytes:
    """Bloque de cabecera RAR5: CRC32 (LE) + vint(header size) + type + flags [+ data size] + datos.

    header size mide desde type hasta el final; el CRC32 cubre desde header size hasta el final.
    """
    resto = (_vint(tipo) + _vint(flags)
             + (b"" if tamano_datos is None else _vint(tamano_datos)) + datos)
    cuerpo = _vint(len(resto)) + resto
    crc = _crc32(cuerpo)
    return crc.to_bytes(4, "little") + cuerpo


def crear_rar5(nombre: str, datos: bytes) -> bytes:
    """Crea un RAR5 valido con un unico archivo almacenado (metodo 0)."""
    # Firma
    res = bytearray(b"Rar!\x1a\x07\x01\x00")

    # Main archive header (type=1, flags=0)
    # archive flags vint = 0
    main_header = _vint(0)
    res += _cabecera(1, 0, main_header)

    # File header (type=2)
    # header flags: 0x0002 = data area present
    # file flags: 0x0004 = CRC32 present
    # unpacked size, attributes=0x20 (archive), CRC32, compression info (vint=0), host OS (vint=0),
    # name
    file_flags = _vint(0x0004)
    unpacked = _vint(len(datos))
    attrs = _vint(0x20)
    crc = _crc32(datos).to_bytes(4, "little")
    comp_info = _vint(0)  # version 0, metodo 0 (store), diccionario 0
    host_os = _vint(0)  # Windows
    name_bytes = nombre.encode("utf-8")
    name_len = _vint(len(name_bytes))
    file_header_datos = (
        file_flags + unpacked + attrs + crc + comp_info + host_os + name_len + name_bytes)
    res += _cabecera(2, 0x0002, file_header_datos, len(datos))

    # Datos del archivo
    res += datos

    # End of archive header (type=5, flags=0, end flags=0)
    res += _cabecera(5, 0, _vint(0))

    return bytes(res)
