import os
import zipfile

import pytest

from docintake import Limites, convertir, convertir_carpeta
from docintake.deteccion import detectar_tipo
from conftest import zip_con


def test_detecta_zip_no_ooxml():
    # zip simple con un txt
    datos = zip_con("a.txt")
    assert detectar_tipo(datos) == "zip"
    # docx minimo sigue siendo docx
    docx = zip_con("[Content_Types].xml", "word/document.xml")
    assert detectar_tipo(docx) == "docx"


def test_detecta_rar4_y_rar5():
    # RAR4
    rar4 = b"Rar!\x1a\x07\x00" + b"\x00" * 30
    assert detectar_tipo(rar4) == "rar"
    # RAR5
    rar5 = b"Rar!\x1a\x07\x01\x00" + b"\x00" * 30
    assert detectar_tipo(rar5) == "rar"


def test_detecta_7z():
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 30
    assert detectar_tipo(datos) == "7z"


def test_zip_partido_aviso():
    # Cabecera de zip partido (spanned)
    datos = b"PK\x07\x08" + b"\x00" * 40
    r = convertir(datos, "a.zip")
    assert r.estado == "no_soportado"
    assert "comprimido_por_volumenes" in r.avisos


def test_limites_comprimidos_por_defecto():
    lim = Limites()
    assert lim.comprimido_entrada_bytes == 500 * 2**20
    assert lim.comprimido_bytes == 2 * 2**30
    assert lim.comprimido_archivos == 5_000


def test_limites_comprimidos_no_suben():
    with pytest.raises(ValueError):
        Limites(comprimido_entrada_bytes=500 * 2**20 + 1)
    with pytest.raises(ValueError):
        Limites(comprimido_bytes=2 * 2**30 + 1)
    with pytest.raises(ValueError):
        Limites(comprimido_archivos=5_001)


def test_convertir_sobre_comprimido():
    # zip
    zip_datos = zip_con("a.txt")
    r = convertir(zip_datos, "bases.zip")
    assert r.estado == "no_soportado"
    assert "es_comprimido" in r.avisos
    # rar (RAR5)
    rar_datos = b"Rar!\x1a\x07\x01\x00" + b"\x00" * 30
    r = convertir(rar_datos, "archivo.rar")
    assert r.estado == "no_soportado"
    assert "es_comprimido" in r.avisos
    # 7z
    sz_datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 30
    r = convertir(sz_datos, "archivo.7z")
    assert r.estado == "no_soportado"
    assert "es_comprimido" in r.avisos


def test_comprimido_grande_no_se_rechaza_por_archivo_bytes(tmp_path):
    # Crear un zip grande (> 1024 bytes) con contenido aleatorio (no comprimible)
    origen = tmp_path / "in"
    origen.mkdir()
    zip_path = origen / "grande.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("data.bin", os.urandom(2000))
    # Crear un txt binario grande
    txt_path = origen / "grande.txt"
    txt_path.write_bytes(os.urandom(2048))

    destino = tmp_path / "out"


    limites = Limites(archivo_bytes=1024)
    m = convertir_carpeta(origen, destino, limites=limites)

    # El zip NO debe tener "archivo_grande" (debe tener "es_comprimido")
    zip_rel = "grande.zip"
    zip_clave = zip_rel  # _clave no cambia nombres ascii simples
    entrada_zip = m["archivos"][zip_clave]
    assert entrada_zip["estado"] == "no_soportado"
    assert "es_comprimido" in entrada_zip["avisos"]
    assert "archivo_grande" not in entrada_zip["avisos"]

    # El txt SI debe tener "archivo_grande"
    txt_rel = "grande.txt"
    txt_clave = txt_rel
    entrada_txt = m["archivos"][txt_clave]
    assert entrada_txt["estado"] == "rechazado"
    assert "archivo_grande" in entrada_txt["avisos"]
