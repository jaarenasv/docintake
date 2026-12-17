import struct

import pytest

from docintake.formatos.lzfu import descomprimir

# Vectores de [MS-OXRTFCP] seccion 4.1 (copiados del documento, con su cabecera de 16 bytes).
EJEMPLO_1 = bytes.fromhex(
    "2d0000002b0000004c5a4675f1c5c7a7"
    "03000a00726370673132354232"
    "0af32068656c0900206277"
    "05b06c647d0a800fa0"
)
EJEMPLO_2 = bytes.fromhex("1a0000001c0000004c5a4675e2d44b51" "410004205758595a0d6e7d010eb0")


def test_ejemplo_1_del_documento():
    assert descomprimir(EJEMPLO_1) == b"{\\rtf1\\ansi\\ansicpg1252\\pard hello world}\r\n"


def test_ejemplo_2_referencia_que_cruza_la_escritura():
    assert descomprimir(EJEMPLO_2) == b"{\\rtf1 WXYZWXYZWXYZWXYZWXYZ}"


def test_formato_sin_comprimir():
    cuerpo = b"{\\rtf1 hola}"
    datos = struct.pack("<II4sI", len(cuerpo) + 12, len(cuerpo), b"MELA", 0) + cuerpo
    assert descomprimir(datos) == cuerpo


def test_magia_desconocida():
    with pytest.raises(ValueError):
        descomprimir(struct.pack("<II4sI", 12, 0, b"XXXX", 0))


@pytest.mark.parametrize("datos", [b"", b"basura", b"\x00" * 15])
def test_demasiado_corto(datos):
    with pytest.raises(ValueError):
        descomprimir(datos)


def test_tamano_declarado_no_manda():
    # Cabecera que declara 4 GiB: el resultado no puede pasar del tope que se le da.
    datos = bytearray(EJEMPLO_1)
    datos[4:8] = struct.pack("<I", 0xFFFFFFFF)
    assert descomprimir(bytes(datos)) == b"{\\rtf1\\ansi\\ansicpg1252\\pard hello world}\r\n"


def test_bomba_de_referencias_se_corta():
    # Una referencia de 17 bytes repetida muchas veces rinde 17 por cada 2 bytes de entrada.
    run = bytes([0xFF]) + b"\x00\x0f" * 8
    datos = struct.pack("<II4sI", 0, 2**31, b"LZFu", 0) + run * 5000
    with pytest.raises(ValueError):
        descomprimir(datos, maximo=10_000)
