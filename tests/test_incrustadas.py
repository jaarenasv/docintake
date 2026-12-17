import io

from ocr_falso import aislar, quitar, textos
from PIL import Image

from docintake import Limites
from docintake.registro import Contexto


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_tandas_y_tope(falsos, monkeypatch):
    from docintake.formatos.incrustadas import leer

    textos(monkeypatch, p1="12345678901234567890", p2="1234567890123456789!")
    lectura = leer([_png()] * 21, Contexto(Limites(imagenes_ocr=11)))
    assert list(lectura.textos) == [1, 11]
    assert not lectura.incompleto


def test_sin_ocr(falsos, tmp_path, monkeypatch):
    from docintake.formatos.incrustadas import leer

    aislar(falsos, tmp_path, monkeypatch)
    quitar(falsos, "ocrmypdf")
    assert "ocr_no_disponible" in leer([_png()], Contexto(Limites())).avisos


def test_segunda_tanda_agota_plazo(falsos, monkeypatch):
    from docintake import ocr
    from docintake.formatos.incrustadas import avisos_y_estado, leer

    textos(monkeypatch, p1="Plano de planta escala 1:100 nivel 2")
    real = ocr.ocr_pdf

    def primera_tanda(*args, **kwargs):
        monkeypatch.setattr(ocr, "ocr_pdf", lambda *a, **kw: "tiempo")
        return real(*args, **kwargs)

    monkeypatch.setattr(ocr, "ocr_pdf", primera_tanda)
    lectura = leer([_png()] * 25, Contexto(Limites()))
    assert lectura.textos == {1: "Plano de planta escala 1:100 nivel 2"}
    estado, avisos = avisos_y_estado(lectura, 25, "")
    assert estado == "parcial" and "ocr_imagenes_incompleto" in avisos
    assert "imagenes_no_extraidas:24" in avisos


def test_indices_con_huecos(falsos, monkeypatch):
    from docintake.formatos.incrustadas import leer, reemplazar

    texto = "Cuadro de cantidades partida 3.1"
    textos(monkeypatch, p1=texto)
    lectura = leer([b"basura", _png()], Contexto(Limites()))
    assert reemplazar("@@ @@", "@@", lectura.textos) == f"[imagen] > [imagen 2] {texto}"


def test_decodificacion_acotada():
    from docintake.formatos.markitdown_ import _decodificar_imagen

    assert _decodificar_imagen("image/png;base64,YWJj", 2) == b""
    assert _decodificar_imagen("image/png;base64,YWJj", 3) == b"abc"
    assert _decodificar_imagen("image/png;base64,!!!!", 3) == b""


def test_consulta_de_idiomas_respeta_plazo(falsos, monkeypatch):
    from docintake import doctor
    from docintake.formatos.incrustadas import leer

    plazos = []
    monkeypatch.setattr(doctor, "_listar_idiomas", plazos.append)
    leer([_png()], Contexto(Limites(segundos=8)))
    assert len(plazos) == 1 and 0 < plazos[0] <= 6
