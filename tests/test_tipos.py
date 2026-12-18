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
    assert docintake.__version__ == "0.3.1"


def test_procedencia_metadatos_por_defecto():
    p = Procedencia("a.txt", "ab" * 32, "texto", 10, None, None, "0.3.1")
    assert p.metadatos is None


def test_procedencia_metadatos_con_valor():
    p = Procedencia("a.txt", "ab" * 32, "texto", 10, None, None, "0.3.1",
                    metadatos={"titulo": "Hola"})
    assert p.metadatos == {"titulo": "Hola"}


def test_resultado_json_con_metadatos():
    r = Resultado(
        estado="ok",
        markdown="<!-- docintake: pagina=1 -->\nHola",
        procedencia=Procedencia(
            nombre="a.xlsx",
            sha256="ab" * 32,
            tipo="xlsx",
            bytes=10,
            paginas=None,
            hojas=("Precios",),
            version_docintake=docintake.__version__,
            metadatos={"titulo": "Hola"},
        ),
        bloques=(Bloque("hoja:Precios", 0, 5),),
        avisos=(),
    )
    d = r.to_json()
    assert d["procedencia"]["metadatos"] == {"titulo": "Hola"}
    r2 = Resultado.from_json(d)
    assert r2.procedencia.metadatos == {"titulo": "Hola"}


def test_resultado_json_sin_metadatos_devuelve_none():
    r = Resultado(
        estado="ok",
        markdown="<!-- docintake: pagina=1 -->\nHola",
        procedencia=Procedencia(
            nombre="a.xlsx",
            sha256="ab" * 32,
            tipo="xlsx",
            bytes=10,
            paginas=None,
            hojas=None,
            version_docintake=docintake.__version__,
        ),
        bloques=(),
        avisos=(),
    )
    d = r.to_json()
    del d["procedencia"]["metadatos"]
    r2 = Resultado.from_json(d)
    assert r2.procedencia.metadatos is None


def test_limites_imagenes_ocr():
    assert Limites().imagenes_ocr == 50
    Limites(imagenes_ocr=0)
    Limites(imagenes_ocr=50)
    for valor in (51, -1, False, 1.5):
        with pytest.raises(ValueError):
            Limites(imagenes_ocr=valor)


def test_hash_metadatos():
    from docintake import convertir
    from test_msg import _msg

    r = convertir(_msg("Informe", cuerpo="Texto"), "a.msg")
    assert r.procedencia.metadatos
    assert isinstance(hash(r), int)
