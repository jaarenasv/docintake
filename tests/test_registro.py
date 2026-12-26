import dataclasses
import subprocess
import sys
import math
import time

import pytest

import conversores_prueba as cp
from docintake import convertir, registro
from docintake.registro import Contexto, Conversion
from docintake.tipos import Limites, Tramo


@pytest.fixture(autouse=True)
def registro_limpio():
    estado_guardado = registro.estado()
    yield
    registro.restaurar(estado_guardado)


def test_conversion_campos_por_defecto():
    c = Conversion("ok", [Tramo("seccion:1", "x")])
    assert c.avisos == []
    assert c.paginas is None
    assert c.hojas is None


def test_contexto_segundos_restantes():
    c = Contexto(Limites(), _fin=time.monotonic() + 5)
    assert 4 < c.segundos_restantes() <= 5
    assert Contexto(Limites()).segundos_restantes() == math.inf


def test_contexto_es_inmutable():
    c = Contexto(Limites())
    with pytest.raises(dataclasses.FrozenInstanceError):
        c.limites = Limites()  # type: ignore[misc]


def test_registrar_tipo_existente_sin_reemplazar():
    with pytest.raises(ValueError, match="ya registrado"):
        registro.registrar("csv", cp.texto_como_tramo)
    # con reemplazar=True funciona
    registro.registrar("csv", cp.texto_como_tramo, reemplazar=True)
    r = convertir(b"a,b\n1,2\n", "x.csv")
    assert "a,b" in r.markdown


def test_registrar_lambda_rechazada():
    with pytest.raises(TypeError, match="module-level"):
        registro.registrar("lambda_tipo", lambda d, c: Conversion("ok", [Tramo("p:1", "x")]))


def test_registrar_funcion_anidada_rechazada():
    def externa():
        def interna(datos, contexto):
            return Conversion("ok", [Tramo("p:1", "x")])
        return interna
    with pytest.raises(TypeError, match="module-level"):
        registro.registrar("anidada_tipo", externa())


@pytest.mark.parametrize("tipo", ["DWG", "a-b", ""])
def test_registrar_tipo_invalido(tipo):
    with pytest.raises(ValueError, match="tipo must match"):
        registro.registrar(tipo, cp.texto_como_tramo)


@pytest.mark.parametrize("firma", [b"A", b"A" * 65])
def test_firma_fuera_de_rango(firma):
    with pytest.raises(ValueError, match="firma debe ser bytes con longitud entre 2 y 64"):
        registro.registrar("firma_tipo", cp.texto_como_tramo, firma=firma)


def test_extension_sin_punto():
    with pytest.raises(
            ValueError,
            match="cada extension debe ser str que empiece por '.' y tenga al menos 2 caracteres"):
        registro.registrar("ext_tipo", cp.texto_como_tramo, extensiones=["dwg"])


def test_reemplazar_interno_con_extensiones():
    with pytest.raises(
            ValueError, match="los tipos internos no admiten extensiones ni firma personalizadas"):
        registro.registrar("pdf", cp.dwg_de_prueba, reemplazar=True, extensiones=[".pdf2"])


def test_formato_nuevo_por_firma():
    registro.registrar("dwg", cp.dwg_de_prueba, firma=b"AC10")
    r = convertir(b"AC1032" + b"\x00" * 50, "plano.dwg")
    assert r.estado == "ok"
    assert r.procedencia.tipo == "dwg"


def test_formato_nuevo_por_extension():
    registro.registrar("dwg", cp.dwg_de_prueba, extensiones=[".dwg"])
    r = convertir(b"\x00\x01\x02binario", "x.DWG")
    assert r.procedencia.tipo == "dwg"


def test_contenido_manda_sobre_extension():
    registro.registrar("dwg", cp.dwg_de_prueba, extensiones=[".pdf2"])
    from docintake.deteccion import detectar_tipo
    assert detectar_tipo(b"%PDF-1.4 ...", ".pdf2") == "pdf"


def test_registro_dentro_de_main_llega_a_carpeta(tmp_path):
    script = tmp_path / "script_registro.py"
    script.write_text("""
import sys
from pathlib import Path
from docintake import convertir_carpeta, registro
from docintake.registro import Conversion
from docintake.tipos import Tramo

def conv(datos, contexto):
    return Conversion("ok", [Tramo("pagina:1", "dwg ok")])

if __name__ == "__main__":
    registro.registrar("dwg", conv, firma=b"AC10")
    in_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    in_dir.mkdir(parents=True, exist_ok=True)
    (in_dir / "a.dwg").write_bytes(b"AC1032" + b"\\x00" * 20)
    m = convertir_carpeta(in_dir, out_dir)
    # imprimir estado del archivo a.dwg
    clave = "a.dwg"
    print(m["archivos"][clave]["estado"])
""", encoding="utf-8")
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [sys.executable, str(script), str(in_dir), str(out_dir)],
        capture_output=True, text=True, timeout=120, encoding="utf-8"
    )
    assert result.stdout.strip() == "ok", result.stderr


def test_extension_registrada_gana_a_zip_generico():
    import io
    import zipfile
    registro.registrar("epub", cp.dwg_de_prueba, extensiones=[".epub"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("content.xml", "<x/>")
    from docintake.deteccion import detectar_tipo
    assert detectar_tipo(buf.getvalue(), ".epub") == "epub"
    assert detectar_tipo(buf.getvalue(), ".zip") == "zip"


def test_restaurar_omite_conversor_que_no_se_importa():
    estado = registro.estado()
    estado["conversores"]["fantasma"] = ("modulo_que_no_existe_xyz", "conv")
    registro.restaurar(estado)
    assert registro.obtener("fantasma") is None
    assert registro.obtener("pdf") is not None


@pytest.mark.parametrize("ext", [".txt", ".md", ".json", ".xml"])
def test_extension_registrada_antes_de_texto(ext):
    registro.registrar("mio", cp.texto_como_tramo, extensiones=[ext])
    r = convertir(b"hola", "a" + ext)
    assert r.procedencia.tipo == "mio" and "hola" in r.markdown


def test_reemplazar_rtf():
    registro.registrar("rtf", cp.texto_como_tramo, reemplazar=True)
    assert r"{\rtf1 hola}" in convertir(br"{\rtf1 hola}", "a.rtf").markdown
