import json
import logging

from docintake import Limites, convertir
from docintake.registro import Contexto

from fixtures import VECTOR, pdf_con_clave, pdf_con_vectores, pdf_restringido, pdf_sintetico

CLAVE = "clave-secreta-123"


def _refs(r):
    return [b.ref for b in r.bloques]


def test_pdf_texto_ok():
    r = convertir(pdf_sintetico(["uno alfa", "dos beta", "tres gamma"]), "a.pdf")
    assert r.estado == "ok"
    assert _refs(r) == ["pagina:1", "pagina:2", "pagina:3"]
    assert r.procedencia.paginas == 3 and r.procedencia.tipo == "pdf"
    assert "dos beta" in r.markdown


def test_pdf_tabla_markdown():
    r = convertir(pdf_sintetico(["Materiales", "otra"], tabla_en=0), "a.pdf")
    assert r.estado == "ok"
    assert "| Item | Cantidad |" in r.markdown
    assert "| Cemento | 10 |" in r.markdown
    assert "| --- | --- |" in r.markdown
    assert r.markdown.count("Cemento") == 1  # la tabla no se repite como texto suelto


def test_pdf_escaneado_en_medio():
    r = convertir(pdf_sintetico(["pagina con texto a", None, "pagina con texto c"]), "a.pdf")
    assert r.estado == "parcial"
    assert "paginas_sin_texto:[2]" in r.avisos
    assert _refs(r) == ["pagina:1", "pagina:3"]


def test_pdf_todo_escaneado():
    r = convertir(pdf_sintetico([None, None]), "a.pdf")
    assert r.estado == "requiere_ocr"
    assert r.markdown == "" and r.bloques == ()
    assert "paginas_sin_texto:[1,2]" in r.avisos


def test_pdf_tope_paginas():
    r = convertir(pdf_sintetico([f"texto pagina {i}" for i in range(6)]), "a.pdf",
                  limites=Limites(pdf_paginas=5))  # fmt: skip
    assert r.estado == "parcial"
    assert "paginas_truncadas:6" in r.avisos
    assert _refs(r) == [f"pagina:{i}" for i in range(1, 6)]
    assert r.procedencia.paginas == 6


def test_pdf_restringido_se_convierte():
    r = convertir(pdf_restringido("texto del plano"), "a.pdf")
    assert r.estado == "ok"
    assert "texto del plano" in r.markdown
    assert "pdf_restringido" in r.avisos


def test_pdf_con_contrasena_sin_clave():
    r = convertir(pdf_con_clave(), "a.pdf")
    assert r.estado == "no_soportado"
    assert "requiere_contrasena" in r.avisos
    assert r.markdown == ""


def test_pdf_con_contrasena_correcta():
    r = convertir(pdf_con_clave("texto cifrado"), "a.pdf", contrasena=CLAVE)
    assert r.estado == "ok"
    assert "texto cifrado" in r.markdown
    assert "requiere_contrasena" not in r.avisos


def test_pdf_contrasena_incorrecta():
    r = convertir(pdf_con_clave(), "a.pdf", contrasena="otra-clave-mala")
    assert r.estado == "no_soportado"
    assert "requiere_contrasena" in r.avisos


def test_contrasena_no_se_filtra(caplog):
    with caplog.at_level(logging.DEBUG):
        r1 = convertir(pdf_con_clave(), "a.pdf", contrasena=CLAVE)
        r2 = convertir(pdf_con_clave(), "a.pdf", contrasena=CLAVE + "x")
    assert CLAVE not in caplog.text
    assert CLAVE not in json.dumps(r1.to_json()) + json.dumps(r2.to_json())


def test_pdf_corrupto_no_lanza():
    r = convertir(b"%PDF-1.4\nbasura sin estructura", "a.pdf")
    assert r.estado in ("no_soportado", "rechazado")


def test_celdas_con_barra_y_saltos():
    from docintake.formatos.pdf import _tabla_markdown

    md, dudosa = _tabla_markdown([["a|b", "c\nd"], ["1", "2"]])
    assert md.splitlines()[0] == "| a\\|b | c d |"
    assert not dudosa


def test_tabla_irregular_es_dudosa():
    from docintake.formatos.pdf import _tabla_markdown

    _, dudosa = _tabla_markdown([["a", "b"], ["1"]])
    assert dudosa
    _, dudosa = _tabla_markdown([["a", None], ["1", "2"]])
    assert dudosa


def test_restringido_con_contrasena_ajena_se_convierte():
    r = convertir(pdf_restringido("texto del plano"), "a.pdf", contrasena="otra")
    assert r.estado == "ok" and "texto del plano" in r.markdown
    assert "pdf_restringido" in r.avisos and "requiere_contrasena" not in r.avisos


def test_restringido_con_contrasena_de_propietario():
    r = convertir(pdf_restringido("texto del plano"), "a.pdf", contrasena="propietario-xyz")
    assert r.estado == "ok" and "pdf_restringido" in r.avisos


def test_clave_de_apertura_correcta_no_es_restringido():
    r = convertir(pdf_con_clave(), "a.pdf", contrasena=CLAVE)
    assert r.estado == "ok" and "pdf_restringido" not in r.avisos


def test_pagina_solo_vectorial_cuenta_sin_texto():
    r = convertir(pdf_con_vectores(["texto uno alfa beta", VECTOR, "texto tres gamma"]), "a.pdf")
    assert r.estado == "parcial"
    assert "paginas_sin_texto:[2]" in r.avisos
    assert _refs(r) == ["pagina:1", "pagina:3"]


def test_todo_vectorial_requiere_ocr():
    r = convertir(pdf_con_vectores([VECTOR, VECTOR]), "a.pdf")
    assert r.estado == "requiere_ocr" and r.markdown == ""
    assert "paginas_sin_texto:[1,2]" in r.avisos


def test_pagina_realmente_en_blanco_no_cambia():
    r = convertir(pdf_con_vectores(["texto uno alfa beta", "", "texto tres gamma"]), "a.pdf")
    assert r.estado == "ok"
    assert not any(a.startswith("paginas_sin_texto") for a in r.avisos)


def test_error_en_una_pagina_no_pierde_el_documento(monkeypatch):
    from docintake import Limites
    from docintake.formatos import pdf as modpdf

    original = modpdf._pagina
    llamadas = []

    def falla_en_la_2(pagina):
        llamadas.append(1)
        if len(llamadas) == 2:
            raise ValueError("pagina rota")
        return original(pagina)

    monkeypatch.setattr(modpdf, "_pagina", falla_en_la_2)
    datos = pdf_sintetico(["texto uno alfa beta", "texto dos", "texto tres gamma delta"])
    c = modpdf.convertir_pdf(datos, Contexto(Limites()))
    estado, tramos, avisos, total = c.estado, c.tramos, c.avisos, c.paginas
    assert estado == "parcial"
    assert "paginas_sin_texto:[2]" in avisos
    assert [t.ref for t in tramos] == ["pagina:1", "pagina:3"]
    assert total == 3
