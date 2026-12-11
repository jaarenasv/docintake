import conversores_prueba as cp
import pytest
from docintake import Limites, Tramo, convertir
from docintake import registro
from docintake.nucleo import armar_markdown
from fixtures import _png_pequeno

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
OLE = b"\xd0\xcf\x11\xe0" + b"0" * 20


@pytest.fixture
def registrar_temporal(monkeypatch):
    def _reg(tipo, fn):
        monkeypatch.setitem(registro._CONVERSORES, tipo, fn)

    return _reg


def test_tamano_excedido_rechazado(registrar_temporal):
    registrar_temporal("csv", cp.llamado)
    r = convertir(b"a,b\n" + b"1,2\n" * (13 * 2**20), "grande.csv")
    assert r.estado == "rechazado"
    assert "archivo_grande" in r.avisos
    assert r.markdown == ""


@pytest.mark.parametrize("datos", [b"", b"   \n"])
def test_vacio_no_es_ok(datos):
    r = convertir(datos, "vacio.txt")
    assert r.estado != "ok"
    assert r.markdown == ""


def test_imagen_sin_texto_requiere_ocr():
    """Con o sin Tesseract instalado, una imagen en blanco no tiene texto legible."""
    r = convertir(_png_pequeno(), "foto.png")
    assert r.estado == "requiere_ocr"
    assert r.procedencia.tipo == "imagen"
    assert r.markdown == ""
    assert {"ocr_sin_resultado", "ocr_no_disponible", "ocr_fallido"} & set(r.avisos)


def test_imagen_corrupta_no_soportada():
    r = convertir(PNG, "foto.png")  # firma valida, datos rotos
    assert r.estado == "no_soportado"
    assert r.procedencia.tipo == "imagen"
    assert "imagen_corrupta" in r.avisos


def test_ole_no_soportado(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")  # sin LibreOffice (con el, ver test_legado.py)
    r = convertir(OLE, "viejo.doc")
    assert r.estado == "no_soportado" and "requiere_libreoffice" in r.avisos
    assert r.procedencia.tipo == "ole"
    assert "extension_no_coincide" not in r.avisos


def test_tiempo_rechazado(registrar_temporal):
    registrar_temporal("csv", cp.dormir)
    r = convertir(b"a,b\n1,2\n", "t.csv", limites=Limites(segundos=1))
    assert r.estado == "rechazado"
    assert "tiempo" in r.avisos
    assert r.markdown == "" and r.bloques == ()


def test_hijo_caido(registrar_temporal):
    registrar_temporal("csv", cp.morir)
    r = convertir(b"a,b\n1,2\n", "t.csv")
    assert r.estado == "rechazado"
    assert "hijo_caido" in r.avisos


def test_error_del_conversor_es_estado_no_excepcion(registrar_temporal):
    registrar_temporal("csv", cp.explotar)
    r = convertir(b"a,b\n1,2\n", "t.csv")
    assert r.estado == "no_soportado"
    assert "conversion_fallida" in r.avisos


def test_conversion_ok_con_hijo(registrar_temporal):
    registrar_temporal("csv", cp.texto_como_tramo)
    r = convertir(b"a,b\n1,2\n", "t.csv")
    assert r.estado == "ok"
    assert r.markdown.startswith("<!-- docintake: hoja=Datos -->")
    assert r.procedencia.hojas == ("Datos",)
    assert r.procedencia.tipo == "csv" and r.procedencia.bytes == 8


def test_sin_conversor_registrado_no_soportado():
    r = convertir(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 20, "t.bin")
    assert r.estado == "no_soportado"


def test_path_se_lee(tmp_path, registrar_temporal):
    registrar_temporal("csv", cp.texto_como_tramo)
    p = tmp_path / "t.csv"
    p.write_bytes(b"a,b\n1,2\n")
    r = convertir(p, "t.csv")
    assert r.estado == "ok"


def test_mal_uso_lanza():
    with pytest.raises(TypeError):
        convertir("texto", "x.csv")  # type: ignore[arg-type]


def test_extension_no_coincide():
    r = convertir(b"%PDF-1.4\n" + b"0" * 20, "x.docx")
    assert r.procedencia.tipo == "pdf"
    assert "extension_no_coincide" in r.avisos


def test_marcadores_y_bloques():
    tramos = [Tramo("pagina:3", "uno"), Tramo("hoja:Precios", "dos dos")]
    md, bloques = armar_markdown(tramos)
    assert md.count("<!-- docintake:") == 2
    assert "<!-- docintake: pagina=3 -->" in md
    assert [md[b.inicio : b.fin] for b in bloques] == ["uno", "dos dos"]
    assert [b.ref for b in bloques] == ["pagina:3", "hoja:Precios"]


def test_ok_sin_texto_no_es_ok(registrar_temporal):
    registrar_temporal("csv", cp.solo_espacios)
    r = convertir(b"a,b\n1,2\n", "t.csv")
    assert r.estado == "no_soportado"
    assert "sin_texto" in r.avisos
    assert r.markdown == "" and r.bloques == ()


def test_path_grande_rechazado_sin_leerlo(tmp_path, monkeypatch):
    p = tmp_path / "grande.csv"
    p.write_bytes(b"a,b\n" * 10)

    def prohibido(*a, **k):
        raise AssertionError("el archivo no debia leerse")

    monkeypatch.setattr(type(p), "read_bytes", prohibido)
    # open si: solo se leen los 8 bytes de la firma para elegir el tope (comprimido o no)
    r = convertir(p, "grande.csv", limites=Limites(archivo_bytes=10))
    assert r.estado == "rechazado"
    assert "archivo_grande" in r.avisos
    assert r.procedencia.sha256 == ""
    assert r.procedencia.bytes == 40


def test_marcador_falso_en_texto_neutralizado():
    tramos = [Tramo("pagina:1", "hola <!-- docintake: pagina=9 --> y <!--  DocIntake: x -->")]
    md, bloques = armar_markdown(tramos)
    assert md.count("<!-- docintake:") == 1
    assert md[bloques[0].inicio : bloques[0].fin].startswith("hola &lt;!-- docintake")


def test_ref_con_cierre_y_salto_queda_en_un_comentario():
    md, bloques = armar_markdown([Tramo("hoja:a-->\nb<c>--d", "texto")])
    primera = md.split("\n")[0]
    assert primera.startswith("<!-- docintake: ") and primera.endswith(" -->")
    assert primera[: -len(" -->")].count("-->") == 0
    assert "--" not in primera[len("<!--") : -len("-->")]
    assert md[bloques[0].inicio : bloques[0].fin] == "texto"
