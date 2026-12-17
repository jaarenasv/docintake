"""Pruebas del motor de extraccion seguro de comprimidos."""

from __future__ import annotations

import os
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from docintake.comprimidos import Extraccion, _ruta_segura, buscar_7zip, extraer
from docintake.tipos import Limites
from rar_sintetico import crear_rar5


def _zip(entradas: list[tuple[str, bytes]], **kw) -> bytes:
    """Crea un ZIP en memoria con ZipInfo para controlar atributos y flags."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for nombre, contenido in entradas:
            info = zipfile.ZipInfo(nombre)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = kw.get("external_attr", 0)
            info.flag_bits = kw.get("flag_bits", 0)
            zf.writestr(info, contenido)
    return buf.getvalue()


def _llamar(datos: bytes, tipo: str, tmp_path: Path, limites: Limites | None = None, fin: float | None = None) -> Extraccion:
    """Helper para llamar a extraer con carpetas temporales."""
    if limites is None:
        limites = Limites()
    if fin is None:
        import time
        fin = time.monotonic() + 60
    destino = tmp_path / "dest"
    trabajo = tmp_path / "trabajo"
    destino.mkdir(parents=True, exist_ok=True)
    trabajo.mkdir(parents=True, exist_ok=True)
    return extraer(datos, tipo, destino, trabajo, limites, fin)


# --- Tests de _ruta_segura ---
@pytest.mark.parametrize("entrada", ["../x.txt", "/abs.txt", "C:/x.txt", "a:b.txt", "a\x01.txt", "a.txt.", "dir /x.txt"])
def test_ruta_segura_rechaza(entrada: str):
    assert _ruta_segura(entrada) is None


def test_ruta_segura_acepta():
    assert _ruta_segura("a.txt") == "a.txt"
    assert _ruta_segura("sub/b.txt") == "sub/b.txt"
    assert _ruta_segura("a\\b.txt") == "a/b.txt"
    assert _ruta_segura("./a.txt") == "a.txt"
    assert _ruta_segura("a/./b.txt") == "a/b.txt"


# --- Tests ZIP ---
def test_zip_extrae_arbol(tmp_path: Path):
    datos = _zip([("a.txt", b"A"), ("sub/b.txt", b"B")])
    res = _llamar(datos, "zip", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["a.txt", "sub/b.txt"]
    assert (tmp_path / "dest" / "a.txt").read_bytes() == b"A"
    assert (tmp_path / "dest" / "sub" / "b.txt").read_bytes() == b"B"


@pytest.mark.parametrize("malo", ["../x.txt", "/abs.txt", "C:/x.txt", "a:b.txt", "a\x01.txt", "a.txt.", "dir /x.txt", "NUL", "sub/com1.txt", "Aux .pdf", "lpt\u00b9.doc"])
def test_zip_rutas_inseguras(tmp_path: Path, malo: str):
    datos = _zip([(malo, b"x")])
    res = _llamar(datos, "zip", tmp_path)
    assert res.aviso == "ruta_insegura"
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_enlace(tmp_path: Path):
    # external_attr: modo 0o120777 (symlink) en bits altos
    datos = _zip([("enlace.txt", b"x")], external_attr=(0o120777 << 16))
    res = _llamar(datos, "zip", tmp_path)
    assert res.aviso == "enlace_en_comprimido"
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_cifrado(tmp_path: Path):
    # zipfile no permite flag_bits en writestr facilmente; parcheamos los bytes
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        info = zipfile.ZipInfo("cifrado.txt")
        info.compress_type = zipfile.ZIP_STORED
        info.flag_bits = 0x1
        zf.writestr(info, b"secreto")
    datos = buf.getvalue()
    # Marcar el bit de cifrado en las cabeceras local (byte 6) y central (byte 8)
    datos = bytearray(datos)
    for i in range(len(datos) - 8):
        if datos[i:i+4] == b"PK\x03\x04":
            datos[i+6] |= 0x1
        elif datos[i:i+4] == b"PK\x01\x02":
            datos[i+8] |= 0x1
    res = _llamar(bytes(datos), "zip", tmp_path)
    assert res.aviso == "cifrado"
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_bomba_declarada(tmp_path: Path):
    limites = Limites(comprimido_bytes=1024)
    datos = _zip([("grande.txt", b"x" * 2048)])
    res = _llamar(datos, "zip", tmp_path, limites=limites)
    assert res.aviso == "comprimido_demasiado_grande"
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_tamano_mentiroso(tmp_path: Path):
    # ZIP_STORED con file_size=10 pero datos de 4096
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        info = zipfile.ZipInfo("mentiroso.txt")
        info.compress_type = zipfile.ZIP_STORED
        info.file_size = 10
        zf.writestr(info, b"x" * 4096)
    datos = bytearray(buf.getvalue())
    # Parchear el tamano sin comprimir en la cabecera local (offset 22, 4 bytes LE) y central (offset 24, 4 bytes LE)
    for i in range(len(datos) - 22):
        if datos[i:i+4] == b"PK\x03\x04":  # local
            datos[i+22:i+26] = (10).to_bytes(4, "little")
        elif datos[i:i+4] == b"PK\x01\x02":  # central
            datos[i+24:i+28] = (10).to_bytes(4, "little")
    res = _llamar(bytes(datos), "zip", tmp_path)
    assert res.aviso in {"comprimido_demasiado_grande", "comprimido_corrupto"}
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_demasiados_archivos(tmp_path: Path):
    limites = Limites(comprimido_archivos=3)
    datos = _zip([("a.txt", b"1"), ("b.txt", b"2"), ("c.txt", b"3"), ("d.txt", b"4")])
    res = _llamar(datos, "zip", tmp_path, limites=limites)
    assert res.aviso == "demasiados_archivos"
    assert list(tmp_path.glob("dest/**/*")) == []


def test_zip_nombres_que_chocan_sin_mayusculas(tmp_path: Path):
    datos = _zip([("A.txt", b"1"), ("a.txt", b"2")])
    res = _llamar(datos, "zip", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["A.txt"]
    assert res.omitidos == {"a.txt": "nombre_duplicado"}
    assert (tmp_path / "dest" / "A.txt").read_bytes() == b"1"


def test_zip_corrupto(tmp_path: Path):
    datos = b"PK\x03\x04" + b"basura" * 100
    res = _llamar(datos, "zip", tmp_path)
    assert res.aviso == "comprimido_corrupto"
    assert list(tmp_path.glob("dest/**/*")) == []


# --- Tests 7-Zip (falso y real) ---
def test_7z_sin_programa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCINTAKE_7Z", str(tmp_path / "no-existe"))
    # Firma 7z + relleno
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "requiere_7zip"


def test_buscar_7zip_no_usa_directorio_actual(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Igual que test_soffice_del_directorio_actual_no_cuenta
    actual = tmp_path / "descargas"
    actual.mkdir()
    # Crear ejecutables vacios en el directorio actual
    for nombre in ("7z", "7zz", "NanaZipC"):
        ruta = actual / (nombre + (".exe" if os.name == "nt" else ""))
        ruta.write_text("", encoding="utf-8")
        ruta.chmod(0o755)
    if os.name == "nt":
        (actual / "7z.cmd").write_text("", encoding="utf-8")
        (actual / "7zz.cmd").write_text("", encoding="utf-8")
        (actual / "NanaZipC.cmd").write_text("", encoding="utf-8")

    vacia = tmp_path / "vacia"
    vacia.mkdir()
    monkeypatch.delenv("DOCINTAKE_7Z", raising=False)
    monkeypatch.setenv("PATH", str(vacia) + os.pathsep + ".")
    monkeypatch.setenv("ProgramFiles", str(vacia))
    monkeypatch.setenv("ProgramFiles(x86)", str(vacia))
    monkeypatch.chdir(actual)
    assert buscar_7zip() is None


# Tests con 7z falso
def test_7z_falso_volumenes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = archivo.7z\nType = 7z\nMultivolume = +\n----------\n\nPath = a.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = -\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "comprimido_por_volumenes"


def test_7z_falso_cifrado_en_listado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = archivo.7z\nType = 7z\n----------\n\nPath = a.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = +\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "cifrado"


def test_7z_falso_ruta_insegura(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = archivo.7z\nType = 7z\n----------\n\nPath = ../x.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = -\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "ruta_insegura"


def test_7z_falso_deja_enlace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Comprobar si se pueden crear symlinks en este entorno
    try:
        (tmp_path / "test_link").symlink_to(tmp_path / "test_target")
        (tmp_path / "test_link").unlink()
    except (OSError, NotImplementedError):
        pytest.skip("No se pueden crear enlaces simbolicos en este entorno")

    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = archivo.7z\nType = 7z\n----------\n\nPath = a.txt\nFolder = -\nSize = 1\nAttributes = A\nEncrypted = -\n\nPath = b.txt\nFolder = -\nSize = 1\nAttributes = A\nEncrypted = -\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    monkeypatch.setenv("FALSO_CREAR", '[["a.txt", "archivo"], ["b.txt", "enlace"]]')
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "enlace_en_comprimido"
    assert list(tmp_path.glob("dest/**/*")) == []


# Tests con 7-Zip real (saltados si no esta)
@pytest.mark.skipif(buscar_7zip() is None, reason="sin 7-Zip")
def test_7z_real_extrae(tmp_path: Path):
    # Crear un .7z real con 7z
    programa = buscar_7zip()
    assert programa is not None
    txt = tmp_path / "hola.txt"
    txt.write_text("Hola 7z real")
    arch = tmp_path / "test.7z"
    import subprocess
    subprocess.run([programa, "a", "-t7z", str(arch), str(txt)], check=True, capture_output=True)
    datos = arch.read_bytes()
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["hola.txt"]
    assert (tmp_path / "dest" / "hola.txt").read_text() == "Hola 7z real"


@pytest.mark.skipif(buscar_7zip() is None, reason="sin 7-Zip")
def test_7z_real_cifrado(tmp_path: Path):
    programa = buscar_7zip()
    assert programa is not None
    txt = tmp_path / "secreto.txt"
    txt.write_text("secreto")
    arch = tmp_path / "cifrado.7z"
    import subprocess
    import time
    inicio = time.monotonic()
    subprocess.run([programa, "a", "-t7z", "-pclave", "-mhe=on", str(arch), str(txt)], check=True, capture_output=True)
    datos = arch.read_bytes()
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "cifrado"
    assert time.monotonic() - inicio < 20


# --- Tests RAR ---
@pytest.mark.skipif(buscar_7zip() is None, reason="sin 7-Zip")
def test_rar_real_extrae(tmp_path: Path):
    datos = crear_rar5("hola.txt", b"Hola desde un RAR sintetico")
    res = _llamar(datos, "rar", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["hola.txt"]
    assert (tmp_path / "dest" / "hola.txt").read_bytes() == b"Hola desde un RAR sintetico"


def _entrada_7z(ruta: str) -> str:
    return f"Path = {ruta}\nFolder = -\nSize = 1\nAttributes = A\nEncrypted = -\n\n"


def test_7z_falso_duplicado_y_no_extraido(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    listado = "Path = archivo.7z\nType = 7z\n\n----------\n" + "".join(
        _entrada_7z(r) for r in ("A.txt", "a.txt", "falta.txt"))
    monkeypatch.setenv("FALSO_LISTADO", listado)
    monkeypatch.setenv("FALSO_CREAR", '[["A.txt", "archivo"], ["a.txt", "archivo"]]')
    res = _llamar(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["A.txt"]
    assert res.omitidos == {"a.txt": "nombre_duplicado", "falta.txt": "no_extraido"}
    assert (tmp_path / "dest" / "A.txt").exists()
    assert sorted(p.name for p in (tmp_path / "dest").iterdir()) == ["A.txt"]


def test_7z_falso_listado_falla_con_clave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "ERROR: Can not open encrypted archive. Wrong password?\n")
    monkeypatch.setenv("FALSO_CODIGO", "2")
    res = _llamar(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path)
    assert res.aviso == "cifrado"


def test_zip_entrada_no_escribible_no_tumba_el_resto(tmp_path: Path):
    # `a.txt` como archivo y como carpeta a la vez: la segunda no se puede escribir.
    res = _llamar(_zip([("a.txt", b"A"), ("a.txt/x.txt", b"X"), ("b.txt", b"B")]), "zip", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["a.txt", "b.txt"]
    assert res.omitidos == {"a.txt/x.txt": "no_extraido"}


def test_7z_falso_sin_tamano_es_corrupto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = x.7z\nType = 7z\n\n----------\n"
                       "Path = a.txt\nFolder = -\nSize = \nAttributes = A\nEncrypted = -\n\n")
    assert _llamar(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path).aviso == "comprimido_corrupto"


def test_7z_falso_enlace_a_carpeta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = x.7z\nType = 7z\n\n----------\n"
                       "Path = sub\nFolder = +\nSize = 0\nAttributes = D\nSymbolic Link = /etc\n\n")
    assert _llamar(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path).aviso == "enlace_en_comprimido"


def test_7z_falso_carpeta_con_otras_mayusculas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # En Windows 7-Zip mete `dir/b.txt` en la carpeta `Dir/` ya creada: se entrega, no sale `no_extraido`.
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = x.7z\nType = 7z\n\n----------\n"
                       + _entrada_7z("Dir/a.txt") + _entrada_7z("dir/b.txt"))
    monkeypatch.setenv("FALSO_CREAR", '[["Dir/a.txt", "archivo"], ["Dir/b.txt", "archivo"]]')
    res = _llamar(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path)
    assert res.aviso is None
    assert res.archivos == ["Dir/a.txt", "Dir/b.txt"]
    assert res.omitidos == {}


@pytest.mark.parametrize("valor", ["7z.exe", "bin/7z", "   ", '"C:/x/7z.exe"'])
def test_7z_relativo_se_ignora(monkeypatch, valor):
    monkeypatch.setenv("DOCINTAKE_7Z", valor)
    assert buscar_7zip() is None
