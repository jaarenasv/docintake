import io

import olefile
from ole_sintetico import crear_ole


def test_crear_ole_lo_lee_olefile():
    datos = crear_ole({"a": b"x" * 10, "s/b": b"y" * 5000})
    with olefile.OleFileIO(io.BytesIO(datos)) as ole:
        assert ole.openstream("s/b").read() == b"y" * 5000
        assert ole.openstream("a").read() == b"x" * 10


def test_crear_ole_muchos_flujos_y_vacios():
    entradas = {f"d/f{i}": bytes([i]) * (i * 37) for i in range(40)}
    with olefile.OleFileIO(io.BytesIO(crear_ole(entradas))) as ole:
        for ruta, datos in entradas.items():
            assert ole.openstream(ruta).read() == datos
