import json

import pytest

import docintake
from docintake import Bloque, Limites, Procedencia, Resultado, Tramo


def test_limites_por_defecto():
    lim = Limites()
    assert lim.archivo_bytes == 50 * 2**20
    assert lim.zip_bytes == 100 * 2**20
    assert lim.pdf_paginas == 500
    assert lim.filas_hoja == 20_000
    assert lim.adjuntos == 20
    assert lim.anidacion == 2
    assert lim.segundos == 120


def test_limites_se_pueden_bajar():
    assert Limites(pdf_paginas=10).pdf_paginas == 10


def test_limites_no_suben():
    with pytest.raises(ValueError):
        Limites(pdf_paginas=501)
    with pytest.raises(ValueError):
        Limites(segundos=121)


@pytest.mark.parametrize("campo", ["archivo_bytes", "zip_bytes", "pdf_paginas", "segundos"])
@pytest.mark.parametrize("valor", [0, -1])
def test_limites_no_positivos(campo, valor):
    with pytest.raises(ValueError):
        Limites(**{campo: valor})


def test_resultado_ida_y_vuelta_json():
    r = Resultado(
        estado="parcial",
        markdown="<!-- docintake: pagina=1 -->\nHola",
        procedencia=Procedencia(
            nombre="a.xlsx",
            sha256="ab" * 32,
            tipo="xlsx",
            bytes=10,
            paginas=None,
            hojas=("Precios", "Notas"),
            version_docintake=docintake.__version__,
        ),
        bloques=(Bloque("hoja:Precios", 0, 5),),
        avisos=("filas_truncadas:Precios",),
    )
    d = json.loads(json.dumps(r.to_json()))
    assert Resultado.from_json(d) == r


def test_tramo_y_version():
    assert Tramo("pagina:1", "x").ref == "pagina:1"
    assert docintake.__version__ == "0.1.0"
