import pytest

from docintake import convertir

_RTF = (rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}"
        rb"\f0 Hola \'f1and\'fa\par Segunda l\'ednea\par}")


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


def test_rtf_imagen_binaria_se_cuenta():
    r = convertir(_BASE + rb" {\pict\pngblip\bin3 abc} fin}", "a.rtf")
    assert r.estado == "parcial" and "imagenes_no_extraidas:1" in r.avisos


def test_rtf_reintento_no_deja_bin_en_el_texto():
    from docintake.formatos.rtf import rtf_a_texto

    texto = rtf_a_texto(r"{\rtf1 Hola \uc \bin4 WXYZ fin}")
    assert "WXYZ" not in texto and "Hola" in texto and "fin" in texto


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


def test_rtf_bin_no_sale_en_el_texto():
    r = convertir(rb"{\rtf1 Hola mundo con texto suficiente {\*\shppict{\pict\pngblip\bin6 ABCDEF}}"
                  rb" fin del documento}", "a.rtf")
    assert "ABCDEF" not in r.markdown
    assert "Hola mundo" in r.markdown and "fin" in r.markdown


def test_rtf_bin_fuera_de_pict_no_sale():
    # Dentro de un grupo y con llaves en la carga: sin el reemplazo se desbalancean los grupos.
    r = convertir(rb"{\rtf1 {\b Antes \bin8 }}WXYZ{{ en grupo} despues}", "a.rtf")
    assert "WXYZ" not in r.markdown
    assert "Antes" in r.markdown and "en grupo" in r.markdown and "despues" in r.markdown

    r = convertir(rb"{\rtf1 Antes del binario \bin4 WXYZ despues del binario}", "a.rtf")
    assert "WXYZ" not in r.markdown
    assert "Antes del binario" in r.markdown and "despues del binario" in r.markdown


def test_rtf_texto_tras_bin_se_conserva():
    r = convertir(rb"{\rtf1 Uno {\pict\bin3 abc} Dos tres cuatro cinco seis siete}", "a.rtf")
    assert "Dos tres cuatro cinco seis siete" in r.markdown


def test_rtf_bin_malformado_en_nonshppict_conserva_texto():
    r = convertir(
        rb"{\rtf1 Texto visible largo {\nonshppict{\pict\bin999999 xx}} y final}", "a.rtf"
    )
    assert "Texto visible largo" in r.markdown and "y final" in r.markdown

    r = convertir(rb"{\rtf1 Texto visible largo {\*\shprslt{\pict\bin999999 xx}} y final}", "a.rtf")
    assert "Texto visible largo" in r.markdown and "y final" in r.markdown


def test_rtf_pict_en_raiz_no_borra_texto_anterior():
    r = convertir(rb"{\rtf1 Texto anterior suficiente para contar \pict}", "a.rtf")
    assert "Texto anterior suficiente para contar" in r.markdown


def test_rtf_texto_tras_bin_sin_espacio_se_conserva():
    r = convertir(
        rb"{\rtf1 Antes del binario suficiente\par\bin4 WXYZdespues del binario}", "a.rtf"
    )
    assert "despues del binario" in r.markdown and "WXYZ" not in r.markdown


def test_rtf_texto_tras_grupo_pict_no_se_pega():
    from docintake.formatos.rtf import rtf_a_texto

    texto = rtf_a_texto(r"{\rtf1 Antes\par{\pict\pngblip ab}despues}")
    assert "Antes" in texto and "despues" in texto


def test_rtf_bin_mayor_que_el_resto_no_sale():
    r = convertir(rb"{\rtf1 Texto visible antes del corte \bin999999 WXYZ secreto}", "a.rtf")
    assert "Texto visible antes del corte" in r.markdown
    assert "WXYZ" not in r.markdown and "secreto" not in r.markdown


def test_rtf_bin_imposible_en_copia_sin_pict_no_sale():
    r = convertir(
        rb"{\rtf1 Texto visible largo {\nonshppict\bin999999 WXYZ} y final}", "a.rtf"
    )
    assert "WXYZ" not in r.markdown
    assert "Texto visible largo" in r.markdown and "y final" in r.markdown


def test_rtf_pict_tras_texto_en_grupo_conserva_el_texto():
    r = convertir(rb"{\rtf1 {\b texto en negrita suficiente \pict\pngblip 89504e47}}", "a.rtf")
    assert "texto en negrita suficiente" in r.markdown and "89504e47" not in r.markdown
    assert "imagenes_no_extraidas:1" in r.avisos


def test_rtf_imagen_20mb_es_rapida():
    import time

    from docintake.formatos.rtf import _imagenes, rtf_a_texto

    datos = rb"{\rtf1 Hola {\pict\pngblip " + b"0" * 20_000_000 + rb"} fin}"
    rtf = datos.decode("latin-1")
    # Se mide dentro del proceso: `convertir` suma el arranque del proceso aislado.
    inicio = time.perf_counter()
    imagenes = _imagenes(datos)
    texto = rtf_a_texto(rtf)
    duracion = time.perf_counter() - inicio
    assert duracion < 0.5, f"tardo {duracion:.3f}s"
    assert len(imagenes) == 1 and "fin" in texto
    assert "imagenes_no_extraidas:1" in convertir(datos, "a.rtf").avisos


@pytest.mark.parametrize("prefijo", [b"a", b" "], ids=["texto", "espacios"])
def test_rtf_muchos_pict_en_un_grupo_es_lineal(prefijo):
    import time

    from docintake.formatos.rtf import _imagenes

    # Un grupo con 512 KB de prefijo y luego 512 KB de `\pict` sueltos: decidir si cada `\pict`
    # es lo primero de su grupo no debe volver a mirar el prefijo (antes tardaba ~20 s).
    cantidad = 512 * 1024 // len(rb"\pict ")
    datos = b"{\\rtf1 {" + prefijo * (512 * 1024) + rb"\pict " * cantidad + b"}}"
    inicio = time.perf_counter()
    imagenes = _imagenes(datos)
    duracion = time.perf_counter() - inicio
    assert duracion < 1.0, f"tardo {duracion:.3f}s"
    assert len(imagenes) == cantidad
