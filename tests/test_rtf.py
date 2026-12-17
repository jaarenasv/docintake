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
