"""Pruebas de trozos: analisis y trocear. Valores exactos con md.index(...)."""

from __future__ import annotations

import random
import time
from dataclasses import replace
from itertools import pairwise

import pytest

from docintake.dato import como_dato
from docintake.nucleo import Tramo, armar_markdown
from docintake.tipos import Procedencia, Resultado
from docintake.trozos import MARCA, _Documento, _ref_original, trocear


def _doc(md: str, maximo: int, refs: tuple[str, ...] | None = None) -> _Documento:
    return _Documento(md, maximo, refs)


def test_bloques_y_refs():
    md, _bloques = armar_markdown(
        [Tramo("pagina:1", "Uno."), Tramo("hoja:a=b", "Dos.")]
    )
    doc = _doc(md, 1000)
    assert [b[0] for b in doc.bloques] == ["pagina:1", "hoja:a=b"]
    for (ref, ini, fin), texto in zip(doc.bloques, ["Uno.", "Dos."]):
        assert md[ini:fin].strip() == texto
    assert doc.marcas[0][0] == md.index("<!-- docintake: pagina=1 -->")
    assert doc.marcas[1][0] == md.index("<!-- docintake: hoja=a=b -->")


def test_ref_original():
    assert _ref_original("adjunto=1/a.pdf#pagina=2") == "adjunto:1/a.pdf#pagina:2"
    assert _ref_original("encabezado") == "encabezado"
    assert _ref_original("pagina=3#seccion=2") == "pagina:3#seccion:2"


def test_sin_marcadores():
    md = "Hola mundo.\n\nOtro parrafo."
    doc = _doc(md, 10)
    assert doc.bloques == [(None, 0, len(md))]
    assert doc.marcas == []
    assert doc.tablas == []


def test_marcadores_con_crlf():
    md = "<!-- docintake: pagina=1 -->\r\nhola\r\n"
    doc = _doc(md, 10)
    assert doc.bloques[0][0] == "pagina:1"
    assert doc.bloques[0][1] == doc.marcas[0][1]
    assert md[doc.bloques[0][1]:doc.bloques[0][2]] == "hola\r\n"


def test_codigo_no_es_titulo_ni_tabla():
    dentro = "```\n# x\n| a |\n| --- |\n| 1 |\n```\n"
    fuera = "pre\n# x\n| a |\n| --- |\n| 1 |\n"
    doc_dentro = _doc(dentro, 1000)
    assert doc_dentro.cortes[1] == []
    assert doc_dentro.tablas == []
    doc_fuera = _doc(fuera, 1000)
    assert doc_fuera.cortes[1] != []
    assert len(doc_fuera.tablas) == 1


def test_tabla():
    md = "Antes.\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n\nDespues."
    doc = _doc(md, 1000)
    assert len(doc.tablas) == 1
    t = doc.tablas[0]
    assert t.inicio == md.index("| a | b |")
    sep = md.index("| --- | --- |")
    assert t.encabezado == md[t.inicio:sep + len("| --- | --- |") + 1]
    assert t.fin == md.index("| 3 | 4 |") + len("| 3 | 4 |")
    assert t.filas == (md.index("| 1 | 2 |"), md.index("| 3 | 4 |"))


def test_tabla_que_cabe_sin_cortes():
    md = "Intro.\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n\nFin."
    doc_cabe = _doc(md, 1000)
    t = doc_cabe.tablas[0]
    for c in range(5):
        assert all(not (t.inicio < p < t.fin) for p in doc_cabe.cortes[c])
    doc_no = _doc(md, 10)
    t = doc_no.tablas[0]
    filas_no_primera = t.filas[1:]
    assert all(p in doc_no.cortes[2] for p in filas_no_primera)
    assert t.filas[0] not in doc_no.cortes[2]


def test_cortes_por_clase():
    md = (
        "texto antes\n"
        "<!-- docintake: pagina=1 -->\n"
        "# Titulo\n"
        "\n"
        "Parrafo uno.\n"
        "Parrafo dos. Segunda oracion.\n"
        "  linea con espacio\n"
    )
    doc = _doc(md, 1000)
    marca_ini = md.index("<!-- docintake: pagina=1 -->")
    assert marca_ini in doc.cortes[0]
    titulo_ini = md.index("# Titulo")
    assert titulo_ini in doc.cortes[1]
    parrafo_ini = md.index("Parrafo uno.")
    assert parrafo_ini in doc.cortes[2]
    oracion = md.index("Parrafo dos. ") + len("Parrafo dos. ")
    assert oracion in doc.cortes[3]
    espacio = md.index("con espacio")
    assert espacio in doc.cortes[4]


def test_marca_compilada():
    md = "<!-- docintake: pagina=1 -->\nhola\n"
    m = MARCA.search(md)
    assert m is not None
    assert md[m.start():m.end()] == "<!-- docintake: pagina=1 -->\n"


def test_todos_los_espacios():
    doc = _doc("uno dos tres cuatro", 1000)
    assert doc.cortes[4] == [4, 8, 13]


def test_cortes_dentro_de_codigo():
    md = "```\nuno dos\n\ntres\n```\n"
    doc = _doc(md, 1000)
    assert md.index("dos") in doc.cortes[4]
    assert md.index("tres") in doc.cortes[2]
    assert doc.cortes[1] == []


def test_codigo_sin_cerrar_termina_en_el_marcador():
    md = "```\nx\n<!-- docintake: pagina=2 -->\n# Titulo\n"
    doc = _doc(md, 1000)
    assert doc.cortes[1] == [md.index("# Titulo")]


def test_sin_cortes_dentro_de_marcadores():
    md, _bloques = armar_markdown(
        [Tramo("pagina:1", "Uno."), Tramo("hoja:a=b", "Dos.")]
    )
    doc = _doc(md, 1000)
    for c in range(5):
        for p in doc.cortes[c]:
            assert not any(m_ini < p < m_fin for m_ini, m_fin in doc.marcas)


def test_comilla_doble():
    md = 'Dijo "hola." Luego siguio.'
    doc = _doc(md, 1000)
    assert md.index("Luego") in doc.cortes[3]


def test_refs_de_otro_largo():
    md, _bloques = armar_markdown(
        [Tramo("pagina:1", "Uno."), Tramo("hoja:a=b", "Dos.")]
    )
    doc = _doc(md, 1000, refs=("x",))
    assert doc.bloques[0][0] == "pagina:1"
    assert doc.bloques[1][0] == "hoja:a=b"


def test_fila_enorme_conserva_espacios():
    md = "| a |\n| --- |\n| " + "palabra " * 50 + "|\n| z |"
    doc = _doc(md, 100)
    t = doc.tablas[0]
    primera_fila_datos = t.filas[0]
    fin_primera = t.filas[1] if len(t.filas) > 1 else t.fin
    dentro_primera = sum(
        1 for p in doc.cortes[4] if primera_fila_datos <= p < fin_primera
    )
    assert dentro_primera > 40
    assert all(not (t.inicio < p < t.fin) for p in doc.cortes[4] if p >= t.filas[-1])
    assert all(not (t.inicio < p < t.fin) for p in doc.cortes[4] if p < t.filas[0])


def test_analisis_lineal():
    md = "| a |\n| --- |\n" + "| 1 |\n" * 200_000
    md2 = "| a |\n| --- |\n| 1 |\n\n" * 50_000

    for m in (md, md2):
        inicio = time.perf_counter()
        _doc(m, 2000)
        assert time.perf_counter() - inicio < 20


def test_largo_y_alcance():
    md_partes = [
        "<!-- docintake: pagina=1 -->\n",
        "A" * 50 + "\n",
        "<!-- docintake: hoja=2 -->\n",
        "B" * 30 + "\n",
        "<!-- docintake: pagina=3 -->\n",
        "C" * 20 + "\n",
        "<!-- docintake: seccion=4 -->\n",
        "D" * 10 + "\n",
        "<!-- docintake: adjunto=5 -->\n",
        "E" * 5 + "\n",
    ]
    md = "".join(md_partes)
    doc = _doc(md, 1000)
    rng = random.Random(0)
    for _ in range(200):
        a = rng.randint(0, len(md) - 1)
        b = rng.randint(a, len(md))
        esperado = len(md[a:b])
        for ini, fin in doc.marcas:
            esperado -= max(0, min(b, fin) - max(a, ini))
        assert doc.largo(a, b) == esperado
    for _ in range(200):
        a = rng.randint(0, len(md))
        n = rng.randint(0, 100)
        b = doc.alcance(a, n)
        assert b <= len(md)
        assert doc.largo(a, b) <= n
        if b < len(md):
            assert doc.largo(a, b + 1) > n

    # md sin marcadores
    md_sin = "Hola mundo.\n\nOtro parrafo."
    doc_sin = _doc(md_sin, 1000)
    assert doc_sin.largo(0, len(md_sin)) == len(md_sin)
    assert doc_sin.alcance(0, 5) == 5

    # md vacio
    doc_vacio = _doc("", 1000)
    assert doc_vacio.largo(0, 0) == 0
    assert doc_vacio.alcance(0, 10) == 0


def _md(*tramos: tuple[str, str]) -> tuple[Resultado, str]:
    ts = [Tramo(ref, texto) for ref, texto in tramos]
    md, bloques = armar_markdown(ts)
    r = Resultado(
        estado="ok",
        markdown=md,
        procedencia=Procedencia("n", "s", "t", 0, None, None, "0.0"),
        bloques=bloques,
        avisos=(),
    )
    return r, md


def _invariantes(md: str, trozos, maximo: int) -> None:
    assert [t.indice for t in trozos] == list(range(len(trozos)))
    assert all(0 < len(t.texto) <= maximo and "<!-- docintake" not in t.texto for t in trozos)
    assert all(a.fin < b.fin and a.inicio < b.inicio for a, b in pairwise(trozos))
    cubierto = bytearray(len(md))
    for t in trozos:
        cubierto[t.inicio:t.fin] = b"\x01" * (t.fin - t.inicio)
    for m in MARCA.finditer(md):
        cubierto[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    assert all(cubierto[i] or c.isspace() for i, c in enumerate(md))


def test_bloques_cortos_se_juntan():
    r, _ = _md(("pagina:1", "Uno."), ("pagina:2", "Dos."))
    (t,) = trocear(r)
    assert t.refs == ("pagina:1", "pagina:2") and t.texto == "Uno.\n\nDos."


def test_resultado_y_md_dan_lo_mismo():
    r, md = _md(
        ("seccion:cuerpo", "x " * 900),
        ("adjunto:1/a.pdf#pagina:2", "y " * 900),
        ("hoja:a=b", "z"),
    )
    assert trocear(r) == trocear(md) and trocear(md)[-1].refs[-1] == "hoja:a=b"


@pytest.mark.parametrize("md, segundo", [
    ("A" * 70 + "\n<!-- docintake: pagina=1 -->\nBb\n# T\n" + "C" * 80, "Bb"),     # bloque
    ("A" * 60 + "\n# T\n\nParrafo.\n" + "C" * 80, "# T"),                          # titulo
    ("A" * 60 + "\n\nBb. Cc dd " + "D" * 80, "Bb"),                                # parrafo
    ("A" * 60 + ". Bb cc " + "D" * 80, "Bb"),                                      # oracion
    ("A" * 60 + " Bb" + "D" * 80, "Bb"),                                           # espacio
    ("A" * 100 + "Bb", "Bb"),                                                      # corte duro
])
def test_preferencia_de_corte(md, segundo):
    assert trocear(md, max_caracteres=100, solape=0)[1].inicio == md.index(segundo)


def test_tabla_que_cabe_no_se_parte():
    tabla = "| a | b |\n| --- | --- |\n" + "\n".join(f"| {i:03} | x |" for i in range(4))
    ts = trocear("A" * 60 + "\n\n" + tabla + "\n\nfin", max_caracteres=100, solape=50)
    assert [t.texto for t in ts] == ["A" * 60, tabla + "\n\nfin"]


def test_fila_que_cabe_no_se_parte():
    filas = ["| " + "x" * 5 + " |", "| " + "y " * 38 + "|"] * 5
    md = "| a |\n| --- |\n" + "\n".join(filas)
    ts = trocear(md, max_caracteres=100, solape=50)
    assert all(f.startswith("|") and f.endswith("|") for t in ts for f in t.texto.split("\n"))
    _invariantes(md, ts, 100)


def test_solape_en_blancos_no_repite_trozos():
    md = "## xxxxxxx xxxx xxxxx."
    _invariantes(md, trocear(md, max_caracteres=2, solape=1), 2)


def test_limite_temprano_no_deja_trozo_diminuto():
    # bloque de 5 caracteres y otro de 300: el primero no queda solo
    md = "Hola\n\n" + "x" * 300
    ts = trocear(md, max_caracteres=100, solape=0)
    assert len(ts) >= 2
    assert len(ts[0].texto) > 5


def test_solape():
    md = " ".join(f"p{i:03}" for i in range(200))
    ts = trocear(md, max_caracteres=100, solape=20)
    assert all(0 < a.fin - b.inicio <= 20 and md[b.inicio - 1] == " " for a, b in pairwise(ts))
    assert all(a.fin <= b.inicio for a, b in pairwise(trocear(md, max_caracteres=100, solape=0)))


def test_tabla_larga_repite_encabezado():
    md = "| a | b |\n| --- | --- |\n" + "\n".join(f"| {i:03} | x |" for i in range(60))
    ts = trocear(md, max_caracteres=120, solape=30)
    assert len(ts) > 1 and all(t.texto.startswith("| a | b |\n| --- | --- |\n| ") for t in ts)
    assert sum(t.texto.count(" | x |") for t in ts) == 60
    assert not md[ts[1].inicio:ts[1].fin].startswith("| a")


@pytest.mark.parametrize("md", [
    "| a |\n| --- |\n| " + "y" * 500 + " |\n| z |",
    "| " + "h" * 500 + " |\n| --- |\n| 1 |\n| 2 |"])
def test_fila_o_encabezado_enorme(md):
    _invariantes(md, trocear(md, max_caracteres=100, solape=50), 100)


def test_trocear_no_corta_en_titulo_dentro_de_codigo():
    md = "```\n" + "a" * 56 + "\n# x\nb\n" + "c" * 80
    ts = trocear(md, max_caracteres=100, solape=0)
    assert ts[1].inicio == md.index("c" * 80)


@pytest.mark.parametrize("md", ["hola\r\n\r\nchao", "sin marcadores"])
def test_md_ajeno(md): assert trocear(md)[0].refs == ()


def test_trocear_con_crlf():
    md = "<!-- docintake: pagina=1 -->\r\nHola\r\n\r\n<!-- docintake: pagina=2 -->\r\nChao\r\n"
    (t,) = trocear(md)
    assert t.refs == ("pagina:1", "pagina:2") and t.texto == "Hola\r\n\r\nChao"


def test_grande():
    for md in [
        "字" * 3_000_000,
        "palabra " * 400_000,
        "| a |\n| --- |\n" + "| 1 |\n" * 400_000,
        "<!-- docintake: pagina=1 -->\nx\n\n" * 60_000,
    ]:
        t0 = time.perf_counter()
        ts = trocear(md)
        assert time.perf_counter() - t0 < 60
        assert all(len(t.texto) <= 2000 for t in ts)


def test_invariantes_al_azar():
    rng = random.Random(0)
    for _ in range(300):
        partes = []
        for _ in range(rng.randint(1, 8)):
            partes.append(rng.choice([
                "Parrafo de texto. Con varias palabras.\n",
                "x" * 120 + "\n",
                "# Titulo de seccion\n",
                "- item de lista\n",
                "| a | b |\n| --- | --- |\n" + "| 1 | 2 |\n" * 12,
                "```\ncodigo\n```\n",
                "\n",
                "<!-- docintake: pagina=1 -->\n",
            ]))
        md = "".join(partes)
        maximo = rng.choice([1, 7, 50, 200])
        solape = rng.choice([0, maximo // 2])
        ts = trocear(md, max_caracteres=maximo, solape=solape)
        _invariantes(md, ts, maximo)
        assert trocear(md, max_caracteres=maximo, solape=solape) == ts


def test_argumentos():
    with pytest.raises(TypeError):
        trocear(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        trocear(b"bytes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        trocear("hola", max_caracteres=0)
    with pytest.raises(ValueError):
        trocear("hola", solape=-1)
    with pytest.raises(ValueError):
        trocear("hola", max_caracteres=100, solape=51)
    with pytest.raises(ValueError):
        trocear("hola", max_caracteres=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        trocear("hola", max_caracteres=1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        trocear("hola", solape=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        trocear("hola", solape=1.5)  # type: ignore[arg-type]


def test_vacio(): assert trocear("") == () == trocear("<!-- docintake: pagina=1 -->\n\n\n")


def test_tabla_con_crlf_repite_encabezado():
    md = "| a | b |\r\n| --- | --- |\r\n" + "\r\n".join(f"| {i:03} | x |" for i in range(60))
    ts = trocear(md, max_caracteres=120, solape=30)
    assert len(ts) > 1
    assert all(t.texto.startswith("| a | b |\r\n| --- | --- |\r\n| ") for t in ts)
    assert sum(t.texto.count(" | x |") for t in ts) == 60


def test_bom_antes_del_primer_marcador():
    (t,) = trocear("\ufeff<!-- docintake: pagina=1 -->\nHola mundo.\n")
    assert t.refs == ("pagina:1",) and t.texto == "Hola mundo."


def test_bom_sin_marcador_no_entra_al_texto():
    assert trocear("\ufeffHola")[0].texto == "Hola"


def test_cerca_de_virgulillas_es_codigo():
    md = "~~~\n" + "a" * 56 + "\n# x\nb\n" + "c" * 80
    ts = trocear(md, max_caracteres=100, solape=0)
    assert ts[1].inicio == md.index("c" * 80)


def test_fila_enorme_sin_espacios_es_lineal():
    md = "| a |\n| --- |\n| " + "\u5b57" * 16_000_000 + " |"
    t0 = time.perf_counter()
    ts = trocear(md)
    assert time.perf_counter() - t0 < 8 and all(len(t.texto) <= 2000 for t in ts)


def test_fila_que_cabe_tras_encabezado_largo():
    md = "| " + "h" * 51 + " |\n| --- |\n| " + "y" * 80 + " |\n| z |"
    ts = trocear(md, max_caracteres=100, solape=0)
    lineas = set(md.split("\n"))
    assert all(f in lineas for t in ts for f in t.texto.split("\n"))
    _invariantes(md, ts, 100)


def test_blancos_finales_no_dan_otro_trozo():
    ts = trocear("aaaa bbbb\n\n\n", max_caracteres=9, solape=0)
    assert [t.texto for t in ts] == ["aaaa bbbb"]


def test_codigo_en_linea_no_abre_bloque():
    md = "```x``` y\n" + "a" * 56 + "\n# T\nb\n" + "c" * 80
    assert trocear(md, max_caracteres=100, solape=0)[1].inicio == md.index("# T")


def test_trozo_hacia_un_modelo():
    r, _ = _md(("pagina:1", "hola"))
    assert "hola" in como_dato(replace(r, markdown=trocear(r)[0].texto, bloques=()))
