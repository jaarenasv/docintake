import io
from email.message import EmailMessage

import conversores_prueba as cp
import openpyxl
import pytest
from fixtures import _png_pequeno, pdf_sintetico

from docintake import Limites, convertir, registro

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20  # firma valida, datos rotos
PNG_VALIDO = _png_pequeno()


def _correo(cuerpo="Hola equipo", asunto="Cotización obras", html=None) -> EmailMessage:
    m = EmailMessage()
    m["From"] = "Ana <ana@ejemplo.cl>"
    m["To"] = "bob@ejemplo.cl"
    m["Date"] = "Fri, 30 Oct 2026 10:00:00 -0300"
    m["Subject"] = asunto
    if cuerpo is not None:
        m.set_content(cuerpo)
    if html is not None:
        if cuerpo is None:
            m.set_content(html, subtype="html")
        else:
            m.add_alternative(html, subtype="html")
    return m


def _adjuntar(m, datos, nombre, mime="application/octet-stream"):
    tipo, sub = mime.split("/")
    m.add_attachment(datos, maintype=tipo, subtype=sub, filename=nombre)


def _xlsx() -> bytes:
    wb = openpyxl.Workbook()
    wb.active.append(["Item", "Valor"])
    wb.active.append(["Cemento", 100])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_eml_cuerpo_y_adjuntos():
    m = _correo()
    _adjuntar(m, pdf_sintetico(["Cotizacion total 500"]), "cotizacion.pdf", "application/pdf")
    _adjuntar(m, _xlsx(), "precios.xlsx")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "ok", r.avisos
    assert [b.ref for b in r.bloques] == [
        "seccion:cuerpo",
        "adjunto:1/cotizacion.pdf",
        "adjunto:1/cotizacion.pdf#pagina:1",
        "adjunto:2/precios.xlsx",
        "adjunto:2/precios.xlsx#hoja:Sheet",
    ]
    assert "Hola equipo" in r.markdown and "Cotización obras" in r.markdown
    assert "ana@ejemplo.cl" in r.markdown and "bob@ejemplo.cl" in r.markdown
    assert "Cotizacion total 500" in r.markdown and "Cemento" in r.markdown


def test_eml_solo_html():
    html = "<html><body><p>Texto <b>importante</b> del correo</p></body></html>"
    r = convertir(bytes(_correo(cuerpo=None, html=html)), "c.eml")
    assert r.estado == "ok", r.avisos
    cuerpo = r.markdown[r.bloques[0].inicio : r.bloques[0].fin]
    assert "importante" in cuerpo and "<p>" not in cuerpo


def test_eml_prefiere_texto_sobre_html():
    m = _correo(cuerpo="version texto", html="<p>version html</p>")
    r = convertir(bytes(m), "c.eml")
    assert "version texto" in r.markdown and "version html" not in r.markdown


def test_eml_adjunto_ilegible():
    """Imagen sin texto legible: igual con Tesseract (ocr_sin_resultado) y sin el."""
    m = _correo()
    _adjuntar(m, PNG_VALIDO, "foto.png", "image/png")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "parcial"
    assert "adjunto_requiere_ocr:1" in r.avisos
    assert "adjunto:1/foto.png" in [b.ref for b in r.bloques]


def test_eml_adjunto_imagen_corrupta():
    m = _correo()
    _adjuntar(m, PNG, "foto.png", "image/png")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "parcial"
    assert "adjunto_no_soportado:1" in r.avisos
    assert "adjunto:1:imagen_corrupta" in r.avisos


def test_eml_adjunto_imagen_con_texto(falsos, monkeypatch):
    from ocr_falso import textos

    textos(monkeypatch, p1="texto leido por el ocr del adjunto uno")
    m = _correo()
    _adjuntar(m, PNG_VALIDO, "foto.png", "image/png")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "ok", r.avisos
    assert "adjunto:1/foto.png#pagina:1" in [b.ref for b in r.bloques]
    assert "texto leido por el ocr del adjunto uno" in r.markdown


def test_eml_imagen_inline_cuenta_como_adjunto():
    m = _correo(cuerpo=None, html='<p>Logo <img src="cid:logo1"></p>')
    m.get_body().add_related(PNG_VALIDO, "image", "png", cid="<logo1>")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "parcial"
    assert "adjunto_requiere_ocr:1" in r.avisos


def test_eml_tope_adjuntos():
    m = _correo()
    for i in range(25):
        _adjuntar(m, f"texto del adjunto {i}".encode(), f"a{i}.txt", "text/plain")
    r = convertir(bytes(m), "c.eml", limites=Limites(adjuntos=20))
    assert r.estado == "parcial"
    assert "adjuntos_omitidos:5" in r.avisos
    assert sum(1 for b in r.bloques if b.ref.startswith("adjunto:")) == 20


def test_eml_nombres_peligrosos_y_ausentes():
    m = _correo()
    _adjuntar(m, b"uno", "../../etc/pass\\wd\x01.txt", "text/plain")
    _adjuntar(m, b"dos", "n" * 300 + ".txt", "text/plain")
    m.add_attachment(b"tres", maintype="text", subtype="plain")
    r = convertir(bytes(m), "c.eml")
    refs = [b.ref for b in r.bloques if b.ref.startswith("adjunto") and "#" not in b.ref]
    assert refs[0] == "adjunto:1/wd.txt"
    assert len(refs[1]) <= len("adjunto:2/") + 100
    assert refs[2] == "adjunto:3/adjunto-3"


def test_eml_nombre_con_tildes():
    m = _correo()
    _adjuntar(m, b"hola", "presupuesto ñandú.txt", "text/plain")
    r = convertir(bytes(m), "c.eml")
    assert "adjunto:1/presupuesto ñandú.txt" in [b.ref for b in r.bloques]


def _anidar(profundidad: int) -> EmailMessage:
    interno = _correo(cuerpo=f"nivel {profundidad}")
    _adjuntar(interno, b"texto interno", "x.txt", "text/plain")
    for n in range(profundidad - 1, 0, -1):
        externo = _correo(cuerpo=f"nivel {n}")
        externo.add_attachment(interno, filename=f"fw{n}.eml")
        interno = externo
    return interno


def test_eml_anidado_un_nivel_numera_refs():
    r = convertir(bytes(_anidar(2)), "c.eml")
    assert r.estado == "ok", r.avisos
    refs = [b.ref for b in r.bloques]
    assert "adjunto:1/fw1.eml#seccion:cuerpo" in refs
    assert "adjunto:1/fw1.eml#adjunto:1/x.txt" in refs


def test_eml_anidacion():
    r = convertir(bytes(_anidar(3)), "c.eml", limites=Limites(anidacion=2))
    assert r.estado == "parcial"
    assert "anidacion" in r.avisos
    assert "nivel 3" not in r.markdown and "nivel 2" in r.markdown


def test_eml_avisos_internos_con_prefijo():
    m = _correo()
    _adjuntar(m, pdf_sintetico(["con texto suficiente aqui", None]), "c.pdf", "application/pdf")
    r = convertir(bytes(m), "c.eml")
    assert r.estado == "parcial"
    assert "adjunto:1:paginas_sin_texto:[2]" in r.avisos
    assert "adjunto_parcial:1" in r.avisos


def test_eml_adjunto_sobre_el_tope_de_archivo():
    m = _correo()
    _adjuntar(m, b"x" * 300, "g.txt", "text/plain")
    total = len(bytes(m))
    # El correo cabe pero el adjunto decodificado (300 B) no cabe en un tope menor.
    r = convertir(bytes(m), "c.eml", limites=Limites(archivo_bytes=max(total, 301) - 1))
    assert r.estado in ("parcial", "rechazado")
    if r.estado == "parcial":
        assert "adjunto_rechazado:1" in r.avisos


def test_eml_tiempo_total(monkeypatch):
    monkeypatch.setitem(registro._CONVERSORES, "csv", cp.dormir)
    m = _correo()
    _adjuntar(m, b"a,b\n1,2\n", "t.csv", "text/csv")
    r = convertir(bytes(m), "c.eml", limites=Limites(segundos=2))
    assert r.estado == "rechazado"
    assert "tiempo" in r.avisos and r.markdown == ""


def test_eml_no_filtra_contrasena():
    r = convertir(bytes(_correo()), "c.eml", contrasena="SECRETO-XYZ")
    assert "SECRETO-XYZ" not in repr(r)


@pytest.fixture
def registro_limpio():
    guardado = registro.estado()
    yield
    registro.restaurar(guardado)


def test_eml_adjunto_con_tipo_registrado_por_extension(registro_limpio):
    registro.registrar("dwg", cp.dwg_de_prueba, extensiones=[".dwg"])
    m = _correo()
    _adjuntar(m, b"\x00\x01binario", "plano.dwg")
    r = convertir(m.as_bytes(), "c.eml")
    assert "plano 9" in r.markdown
    assert not any(a.startswith("adjunto_no_soportado") for a in r.avisos)


def test_eml_adjunto_con_tipo_registrado_por_firma(registro_limpio):
    registro.registrar("dwg", cp.dwg_de_prueba, firma=b"AC10")
    m = _correo()
    _adjuntar(m, b"AC1032" + b"\x00" * 10, "x.bin")
    r = convertir(m.as_bytes(), "c.eml")
    assert "plano 16" in r.markdown


def test_eml_adjunto_sin_nombre_igual_que_antes():
    m = _correo()
    m.add_attachment(b"\x00\x01\x02", maintype="application", subtype="octet-stream")
    r = convertir(m.as_bytes(), "c.eml")
    assert r.estado == "parcial" and "adjunto_no_soportado:1" in r.avisos
