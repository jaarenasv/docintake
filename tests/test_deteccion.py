import pytest

from docintake import detectar_tipo
from conftest import zip_con


@pytest.mark.parametrize(
    ("datos", "esperado"),
    [
        (b"%PDF-1.7\n%\xe2\xe3\n", "pdf"),
        (zip_con("[Content_Types].xml", "word/document.xml"), "docx"),
        (zip_con("[Content_Types].xml", "xl/workbook.xml"), "xlsx"),
        (zip_con("[Content_Types].xml", "ppt/presentation.xml"), "pptx"),
        (zip_con("otro.txt"), "zip"),
        (b"PK\x03\x04truncado", "desconocido"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16, "ole"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, "imagen"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 8, "imagen"),
        (b"II*\x00" + b"\x00" * 8, "imagen"),
        (b"MM\x00*" + b"\x00" * 8, "imagen"),
        (b"From: a@x.cl\r\nTo: b@x.cl\r\nSubject: Hola\r\n\r\ncuerpo", "eml"),
        (b"Received: from x\r\n by y;\r\nSubject: s\r\n\r\ncuerpo", "eml"),
        (b"<!DOCTYPE html><html><body>x</body></html>", "html"),
        (b"  \n<html lang='es'><p>x</p></html>", "html"),
        (b"codigo,precio\n1,10\n2,20\n", "csv"),
        ("c\xf3digo;precio\r\n1;10\r\n2;20\r\n".encode("cp1252"), "csv"),
        ("nú;x\n1;2\n".encode(), "csv"),
        (b"a\tb\n1\t2\n", "csv"),
    ],
)
def test_detecta_por_firma(datos, esperado):
    assert detectar_tipo(datos) == esperado


def test_binario_sin_estructura_es_desconocido():
    assert detectar_tipo(b"\x00\x01\x02\xff") == "desconocido"


@pytest.mark.parametrize("datos", [b"", b"   \n", b"\n\n\t\r\n", b"\xef\xbb\xbf", b"hola mundo"])
def test_vacio_o_texto_sin_estructura_es_texto(datos):
    # Sin extension, lo que decodifica como texto es `texto` (el vacio da `sin_texto` al convertir).
    assert detectar_tipo(datos) == "texto"
    assert detectar_tipo(datos, ".bin") == "desconocido"


def test_texto_con_cabecera_suelta_no_es_correo_ni_csv():
    assert detectar_tipo(b"Subject: solo una\n") == "texto"
    assert detectar_tipo(b"Nota: algo\nrazon, cosa\n") == "texto"


def test_extension_no_importa():
    # La deteccion solo mira bytes: un PDF guardado como .docx sigue siendo pdf.
    assert detectar_tipo(b"%PDF-1.4\n...") == "pdf"


def test_texto_que_menciona_pdf_no_es_pdf():
    assert detectar_tipo(b"From: a@x\nSubject: ver %PDF- adjunto\n\ncuerpo") == "eml"


def test_correo_con_cuerpo_html_es_eml():
    solo_html = (
        b"From: a@x.cl\r\nTo: b@x.cl\r\nSubject: s\r\nMIME-Version: 1.0\r\n"
        b"Content-Type: text/html\r\n\r\n<html><body>hola</body></html>"
    )
    assert detectar_tipo(solo_html) == "eml"
    multiparte = (
        b"From: a@x.cl\r\nTo: b@x.cl\r\nSubject: s\r\nMIME-Version: 1.0\r\n"
        b'Content-Type: multipart/alternative; boundary="b1"\r\n\r\n'
        b"--b1\r\nContent-Type: text/plain\r\n\r\nhola\r\n"
        b"--b1\r\nContent-Type: text/html\r\n\r\n<html><p>hola</p></html>\r\n--b1--\r\n"
    )
    assert detectar_tipo(multiparte) == "eml"


def test_html_solo_si_empieza_como_html():
    assert detectar_tipo(b"\xef\xbb\xbf\n <HTML><p>x</p></HTML>") == "html"
    assert detectar_tipo(b"a,b\n<html>,1\n") == "csv"
    assert detectar_tipo(b"hola <html> mundo\notra linea\n") == "texto"


def test_csv_con_campos_entrecomillados():
    assert detectar_tipo(b'nombre,desc\n"a, b",1\n"c",2\n') == "csv"
    assert detectar_tipo(b'a;b\n"x;y";1\n"linea\nsiguiente";2\n') == "csv"


def test_prosa_de_dos_lineas_con_una_coma_no_es_csv():
    # Decision: una coma o punto y coma seguidos de espacio en TODAS las filas es prosa, no
    # separador; un CSV real casi nunca lleva espacio tras el separador.
    assert detectar_tipo(b"Hola, mundo\nChao, amigo\n") == "texto"
    assert detectar_tipo(b"codigo,precio\n1,10\n") == "csv"


def test_ultima_linea_cortada_por_la_muestra_no_cuenta():
    # Filas largas: el corte de 64 KiB deja la tercera fila con 1 solo campo.
    fila = b"x" * 30000 + b",1\n"
    datos = fila * 3
    assert len(datos) > 64 * 1024
    assert b"," not in datos[2 * len(fila) : 64 * 1024]
    assert detectar_tipo(datos) == "csv"


def test_rtf_por_firma():
    assert detectar_tipo(rb"{\rtf1\ansi Hola}") == "rtf"


@pytest.mark.parametrize(
    ("mimetype", "esperado"),
    [
        ("application/vnd.oasis.opendocument.text", "odt"),
        ("application/vnd.oasis.opendocument.spreadsheet", "ods"),
        ("application/vnd.oasis.opendocument.presentation", "odp"),
        ("application/vnd.oasis.opendocument.graphics", "zip"),
        ("application/epub+zip", "zip"),
    ],
)
def test_detecta_opendocument_por_mimetype(mimetype, esperado):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", "<a/>")
    assert detectar_tipo(buf.getvalue()) == esperado


def _tar_bytes(modo: str) -> bytes:
    import tarfile
    from io import BytesIO
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode=modo) as t:
        info = tarfile.TarInfo("a.csv")
        info.size = 1
        t.addfile(info, BytesIO(b"x"))
    return buf.getvalue()


@pytest.mark.parametrize(
    ("datos", "esperado"),
    [
        (_tar_bytes("w"), "tar"),
        (_tar_bytes("w:gz"), "gz"),
        (_tar_bytes("w:bz2"), "bz2"),
        (b"BZh9" + b"\x00" * 20, "bz2"),
        (b"BZh0" + b"\x00" * 20, "desconocido"),
        (b"BZhola mundo, esto es texto\n", "texto"),
    ],
)
def test_tar_gz_bz2_por_firma(datos, esperado):
    assert detectar_tipo(datos) == esperado


def test_tar_v7_sin_ustar_es_desconocido():
    datos = bytearray(_tar_bytes("w"))
    datos[257:263] = b"\x00" * 6
    assert detectar_tipo(bytes(datos)) == "desconocido"


def test_tar_gana_al_texto_de_respaldo():
    # La cabecera de un tar empieza por un nombre imprimible: no debe tomarse por texto.
    assert detectar_tipo(_tar_bytes("w"), ".txt") == "tar"


def test_es_comprimido_por_firma_512():
    from docintake.deteccion import es_comprimido_por_firma
    assert es_comprimido_por_firma(_tar_bytes("w")[:512])
    assert es_comprimido_por_firma(b"\x1f\x8b\x08")
    assert es_comprimido_por_firma(b"BZh9")
    assert not es_comprimido_por_firma(b"BZhola")
    assert not es_comprimido_por_firma(b"hola" * 200)


@pytest.mark.parametrize("extension", [".txt", ""])
def test_texto_con_ustar_en_257_no_es_tar(extension):
    datos = b"x" * 257 + b"ustar y mas texto de un documento normal\n"
    assert detectar_tipo(datos, extension) == "texto"


def test_tar_real_sigue_siendo_tar_y_checksum_roto_no():
    datos = _tar_bytes("w")
    assert detectar_tipo(datos, ".txt") == "tar"
    roto = bytearray(datos)
    roto[148:156] = b"0000000\x00"
    assert detectar_tipo(bytes(roto)) != "tar"
