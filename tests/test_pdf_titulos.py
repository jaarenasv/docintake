import io

import pdfplumber
import pytest
from fixtures import pdf_con_marcadores, pdf_con_marcadores_rotos, pdf_con_tamanos, pdf_sintetico

from docintake import convertir


def test_marcadores_dan_titulos():
    datos = pdf_con_marcadores([(1, "Bases administrativas", 1), (2, "Plazos", 1)])
    md = convertir(datos, "a.pdf").markdown
    assert "# Bases administrativas" in md and "## Plazos" in md


def test_tamano_sin_marcadores():
    cuerpo = [(f"Texto del cuerpo número {i}.", 11) for i in range(12)]
    datos = pdf_con_tamanos(
        [("INFORME TÉCNICO", 20), *cuerpo[:2], ("Alcance", 14), *cuerpo[2:]], paginas=3)
    md = convertir(datos, "a.pdf").markdown
    assert md.count("# INFORME TÉCNICO") == md.count("## Alcance") == 3
    assert "# Texto" not in md


def test_mayusculas_mismo_tamano_no_son_titulos():
    md = convertir(pdf_con_tamanos([(f"NOTA {i}", 11) for i in range(10)]), "a.pdf").markdown
    assert "NOTA" in md and "#" not in md


def test_nunca_dentro_de_tablas():
    md = convertir(pdf_sintetico(["x"], tabla_en=0), "a.pdf").markdown
    assert "Cemento" in md and "#" not in md


def test_bloques_siguen_por_pagina():
    r = convertir(pdf_con_marcadores([(1, "A", 1), (1, "B", 2)]), "a.pdf")
    assert [b.ref for b in r.bloques] == ["pagina:1", "pagina:2"]


@pytest.mark.parametrize("roto", ["destino_inexistente", "ciclo", "titulo_ausente", "miles"])
def test_marcadores_rotos(roto):
    datos = pdf_con_marcadores_rotos(roto)
    r = convertir(datos, "a.pdf")
    assert r.estado in ("ok", "parcial")
    from docintake.formatos.titulos_pdf import de_marcadores

    with pdfplumber.open(io.BytesIO(datos)) as pdf:
        marcas = de_marcadores(pdf)
    if roto == "miles":
        assert sum(map(len, marcas.values())) == 1000
    elif roto == "titulo_ausente":
        assert "# Bases" not in r.markdown and "# Final" in r.markdown
    else:
        assert marcas == {} and "#" not in r.markdown


def test_distancia_y_limites():
    from docintake.formatos.titulos_pdf import marcar, por_tamano

    assert marcar(
        "A  B\nC\nD\nE\nA B", [(1, "A B"), (2, "C"), (2, "D"), (3, "E")]
    ) == "# A  B\nC\nD\n### E\nA B"
    assert por_tamano([("A", 16), ("B", 16), ("C", 16), ("D", 12.5)], 10) == [
        "# A", "B", "C", "## D"]
    for texto in ("X" * 121, "Final.", "Normal"):
        assert por_tamano([(texto, 12.4 if texto == "Normal" else 20)], 10) == [texto]


def test_indice_tiene_prioridad_solo_si_coincide():
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.start_section("Bases")
    for texto in ["Bases", "Texto del cuerpo.", "Otra linea.", "Alcance"]:
        pdf.set_font("Helvetica", size=20 if texto == "Alcance" else 11)
        pdf.cell(h=10, text=texto, new_x="LMARGIN", new_y="NEXT")
    datos = bytes(pdf.output())
    md = convertir(datos, "a.pdf").markdown
    assert "# Bases" in md and "# Alcance" not in md
    sin_coincidencia = datos.replace(b"/Title (Bases)", b"/Title (Otros)")
    assert "# Alcance" in convertir(sin_coincidencia, "a.pdf").markdown


def test_una_pasada(monkeypatch):
    from docintake import Limites
    from docintake.formatos import pdf
    from docintake.registro import Contexto

    datos = pdf_con_tamanos([("INFORME", 20), *[("Texto del cuerpo", 11)] * 10], paginas=3)
    monkeypatch.setattr(pdf.titulos_pdf, "de_marcadores", lambda _: {1: [(1, "Ausente")]})
    llamadas = []
    original = pdf._cuerpo

    def contar(pagina, cajas):
        llamadas.append(pagina.page_number)
        return original(pagina, cajas)

    monkeypatch.setattr(pdf, "_cuerpo", contar)
    r = pdf.convertir_pdf(datos, Contexto(Limites()))
    assert all("# INFORME" in t.texto for t in r.tramos)
    assert llamadas == [1, 2, 3]
