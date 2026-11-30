import struct

import pytest

from docintake import RenderFallido, renderizar_paginas

from fixtures import pdf_con_clave, pdf_sintetico

PNG = b"\x89PNG\r\n\x1a\n"


def _tam(png: bytes) -> tuple[int, int]:
    return struct.unpack(">II", png[16:24])


def test_render_devuelve_png():
    salida = renderizar_paginas(pdf_sintetico(["uno", "dos"]), [1, 2])
    assert len(salida) == 2
    for png in salida:
        assert png.startswith(PNG)
        ancho, alto = _tam(png)
        assert abs(ancho - 1240) <= 1240 * 0.02
        assert abs(alto - 1754) <= 1754 * 0.02


def test_render_tope_pixeles():
    tope = 200_000
    (png,) = renderizar_paginas(pdf_sintetico(["uno"]), [1], max_pixeles=tope)
    ancho, alto = _tam(png)
    assert ancho * alto <= tope
    assert ancho * alto > tope * 0.8  # se reduce lo justo, no de mas


def test_render_pagina_inexistente():
    pdf = pdf_sintetico(["uno"])
    with pytest.raises(ValueError):
        renderizar_paginas(pdf, [2])
    with pytest.raises(ValueError):
        renderizar_paginas(pdf, [0])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"dpi": 301},
        {"dpi": 0},
        {"dpi": -5},
        {"paginas": []},
        {"paginas": [1, 1, 1], "max_paginas": 2},
    ],
)
def test_render_mal_uso(kwargs):
    args = {"paginas": [1], "dpi": 150, "max_paginas": 20, **kwargs}
    with pytest.raises(ValueError):
        renderizar_paginas(pdf_sintetico(["uno"]), args.pop("paginas"), **args)


def test_render_desde_path(tmp_path):
    ruta = tmp_path / "a.pdf"
    ruta.write_bytes(pdf_sintetico(["uno"]))
    (png,) = renderizar_paginas(ruta, [1], dpi=72)
    assert png.startswith(PNG)


def test_render_pdf_con_clave_falla_sin_contenido():
    with pytest.raises(RenderFallido) as exc:
        renderizar_paginas(pdf_con_clave(texto="secreto-xyz"), [1])
    assert exc.value.motivo == "no_se_pudo_abrir"
    assert "secreto" not in str(exc.value)


def test_render_basura_falla():
    with pytest.raises(RenderFallido):
        renderizar_paginas(b"no es un pdf", [1])


def test_render_archivo_grande(tmp_path):
    ruta = tmp_path / "grande.pdf"
    with open(ruta, "wb") as f:
        f.truncate(50 * 2**20 + 1)
    with pytest.raises(RenderFallido) as exc:
        renderizar_paginas(ruta, [1])
    assert exc.value.motivo == "archivo_grande"
