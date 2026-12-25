import pytest

from docintake import convertir

_RTF = rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}\f0 Hola \'f1and\'fa\par Segunda l\'ednea\par}"


def test_rtf_texto():
    r = convertir(_RTF, "a.rtf")
    assert r.estado == "ok" and r.procedencia.tipo == "rtf"
    assert "Hola ñandú" in r.markdown and "Segunda línea" in r.markdown


def test_rtf_con_imagen_avisa():
    r = convertir(_RTF[:-1] + rb"{\pict\pngblip 89504e47}}", "a.rtf")
    assert r.estado == "parcial" and "imagenes_no_extraidas:1" in r.avisos


def test_rtf_solo_imagen_requiere_ocr():
    assert convertir(rb"{\rtf1{\pict\pngblip 89504e47}}", "a.rtf").estado == "requiere_ocr"


def test_rtf_por_firma_sin_extension():
    assert convertir(_RTF, "x").procedencia.tipo == "rtf"


_BASE = rb"{\rtf1\ansi\ansicpg1252 Texto suficiente para el documento"


def test_rtf_word_imagen_duplicada_cuenta_una():
    rtf = _BASE + rb"{\*\shppict{\pict\pngblip 89504e47}}{\nonshppict{\pict\pngblip 89504e47}}}"
    r = convertir(rtf, "a.rtf")
    assert r.estado == "parcial" and "imagenes_no_extraidas:1" in r.avisos


def test_rtf_shprslt_no_cuenta():
    rtf = _BASE + rb"{\pict\pngblip 89504e47}{\*\shprslt{\pict\pngblip 89504e47}}}"
    assert "imagenes_no_extraidas:1" in convertir(rtf, "a.rtf").avisos


def test_rtf_pict_escapado_no_cuenta():
    r = convertir(_BASE + rb" \\pict fin}", "a.rtf")
    assert r.estado == "ok" and not r.avisos


def test_rtf_uc_sin_argumento_no_revienta():
    r = convertir(_BASE + rb" \uc \u65 fin}", "a.rtf")
    assert r.estado in ("ok", "parcial", "no_soportado")


def test_rtf_bin_sin_digitos_no_revienta():
    r = convertir(rb"{\rtf1 Hola {\pict\bin x}}", "a.rtf")
    assert r.estado in ("ok", "parcial", "no_soportado", "requiere_ocr")


def test_rtf_unicode_fuera_de_rango_no_revienta():
    r = convertir(_BASE + rb" \u1114112? fin}", "a.rtf")
    assert r.estado in ("ok", "parcial", "no_soportado")


def test_rtf_a_texto_malformado_devuelve_cadena():
    from docintake.formatos.rtf import rtf_a_texto

    assert isinstance(rtf_a_texto(r"{\rtf1 \uc \pict\bin x}"), str)


@pytest.mark.parametrize("rtf", [
    r"{\rtf1 a \uc \u65 b}",
    r"{\rtf1 a \u1114112? b}",
    r"{\rtf1 a \uc{\pict\bin}}",
    r"{\rtf1 a {\pict\bin x}}",
])
def test_rtf_a_texto_nunca_lanza(rtf):
    from docintake.formatos.rtf import rtf_a_texto

    assert isinstance(rtf_a_texto(rtf), str)


@pytest.mark.parametrize("rtf", [
    rb"{\rtf1 {\pict\bin-50 x} hola}",
    rb"{\rtf1 {\pict\bin-1 x} hola}",
    rb"{\rtf1 {\pict\bin99999999999999999999 x} hola}",
])
def test_rtf_bin_negativo_o_enorme_no_cuelga(rtf):
    import threading

    from docintake.formatos import rtf as modulo

    salida = []
    hilo = threading.Thread(target=lambda: salida.append(modulo._imagenes(rtf)), daemon=True)
    hilo.start()
    hilo.join(5)
    assert not hilo.is_alive(), "el escaner no avanza con \\bin negativo"
    assert isinstance(modulo.rtf_a_texto(rtf.decode("latin-1")), str)


def test_rtf_bin_con_miles_de_digitos_no_revienta():
    from docintake.formatos.rtf import rtf_a_texto

    rtf = rb"{\rtf1 Hola mundo {\pict\bin" + b"9" * 5000 + rb" x} fin}"
    assert isinstance(rtf_a_texto(rtf.decode("latin-1")), str)
    r = convertir(rtf, "a.rtf")
    assert r.estado in ("ok", "parcial", "no_soportado", "requiere_ocr")


def test_rtf_malformado_en_copia_conserva_el_texto():
    from docintake.formatos.rtf import rtf_a_texto

    rtf = r"{\rtf1 Hola mundo {\*\shppict{\pict\pngblip ab}}{\nonshppict{\pict\bin x}} fin}"
    texto = rtf_a_texto(rtf)
    assert "Hola mundo" in texto and "fin" in texto
