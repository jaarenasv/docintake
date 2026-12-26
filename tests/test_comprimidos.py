"""Pruebas del motor de extraccion seguro de comprimidos."""

from __future__ import annotations

import bz2
import errno
import gzip
import os
import subprocess
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

import docintake.comprimidos as comprimidos
from docintake.comprimidos import (
    Extraccion,
    _falla_de_salida,
    _ruta_segura,
    buscar_7zip,
    extraer,
    extraer_volumenes,
)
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


def _llamar(
    datos: bytes, tipo: str, tmp_path: Path, limites: Limites | None = None,
    fin: float | None = None,
) -> Extraccion:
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
@pytest.mark.parametrize(
    "entrada", ["../x.txt", "/abs.txt", "C:/x.txt", "a:b.txt", "a\x01.txt", "a.txt.", "dir /x.txt"])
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


@pytest.mark.parametrize("malo", [
    "../x.txt", "/abs.txt", "C:/x.txt", "a:b.txt", "a\x01.txt", "a.txt.", "dir /x.txt", "NUL",
    "sub/com1.txt", "Aux .pdf", "lpt\u00b9.doc"])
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
    # Parchear el tamano sin comprimir en la cabecera local (offset 22, 4 bytes LE) y central
    # (offset 24, 4 bytes LE)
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
    monkeypatch.setenv(
        "FALSO_LISTADO",
        "Path = archivo.7z\nType = 7z\nMultivolume = +\n----------\n\n"
        "Path = a.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = -\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "comprimido_por_volumenes"


def test_7z_falso_cifrado_en_listado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FALSO_LISTADO",
        "Path = archivo.7z\nType = 7z\n----------\n\n"
        "Path = a.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = +\n\n")
    monkeypatch.setenv("FALSO_CODIGO", "0")
    datos = b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20
    res = _llamar(datos, "7z", tmp_path)
    assert res.aviso == "cifrado"


def test_7z_falso_ruta_insegura(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FALSO_LISTADO",
        "Path = archivo.7z\nType = 7z\n----------\n\n"
        "Path = ../x.txt\nFolder = -\nSize = 10\nAttributes = A\nEncrypted = -\n\n")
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
    monkeypatch.setenv(
        "FALSO_LISTADO",
        "Path = archivo.7z\nType = 7z\n----------\n\n"
        "Path = a.txt\nFolder = -\nSize = 1\nAttributes = A\nEncrypted = -\n\n"
        "Path = b.txt\nFolder = -\nSize = 1\nAttributes = A\nEncrypted = -\n\n")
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
    subprocess.run(
        [programa, "a", "-t7z", "-pclave", "-mhe=on", str(arch), str(txt)],
        check=True, capture_output=True)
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
    assert _llamar(
        b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path).aviso == "comprimido_corrupto"


def test_7z_falso_enlace_a_carpeta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_LISTADO", "Path = x.7z\nType = 7z\n\n----------\n"
                       "Path = sub\nFolder = +\nSize = 0\nAttributes = D\nSymbolic Link = /etc\n\n")
    assert _llamar(
        b"7z\xbc\xaf\x27\x1c" + b"\x00" * 20, "7z", tmp_path).aviso == "enlace_en_comprimido"


def test_7z_falso_carpeta_con_otras_mayusculas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # En Windows 7-Zip mete `dir/b.txt` en la carpeta `Dir/` ya creada:
    # se entrega, no sale `no_extraido`.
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


# --- Tests tar, gz y bz2 ---
def _tar(entradas: dict[str, bytes], modo: str = "w") -> bytes:
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode=modo) as t:
        for nombre, contenido in entradas.items():
            info = tarfile.TarInfo(nombre)
            info.size = len(contenido)
            t.addfile(info, BytesIO(contenido))
    return buf.getvalue()


def _tar_malo(tipo: str, modo: str = "w") -> bytes:
    """Un tar con una entrada peligrosa (tipo explicito, sin tocar el disco) y una entrada buena."""
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode=modo) as t:
        bueno = tarfile.TarInfo("bueno.txt")
        bueno.size = 1
        t.addfile(bueno, BytesIO(b"x"))
        if tipo == "absoluta":
            info = tarfile.TarInfo("/etc/x.txt")
        elif tipo == "puntos":
            info = tarfile.TarInfo("../x.txt")
        else:
            info = tarfile.TarInfo("m")
            info.type = {"symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
                         "fifo": tarfile.FIFOTYPE,
                         "chr": tarfile.CHRTYPE, "blk": tarfile.BLKTYPE}[tipo]
            info.linkname = "bueno.txt"
        if info.isreg():
            info.size = 1
            t.addfile(info, BytesIO(b"x"))
        else:
            t.addfile(info)
    return buf.getvalue()


def _fin() -> float:
    import time
    return time.monotonic() + 60


@pytest.mark.parametrize("modo", ["w", "w:gz", "w:bz2"])
def test_tar_se_extrae(tmp_path: Path, modo: str):
    tipo = {"w": "tar", "w:gz": "gz", "w:bz2": "bz2"}[modo]
    r = _llamar(_tar({"x/a.csv": b"a,b\n1,2\n", "b.txt": b"B"}, modo), tipo, tmp_path)
    assert r.aviso is None
    assert r.archivos == ["b.txt", "x/a.csv"]
    assert (tmp_path / "dest" / "x" / "a.csv").read_bytes() == b"a,b\n1,2\n"


@pytest.mark.parametrize("modo", ["w", "w:gz", "w:bz2"])
@pytest.mark.parametrize(
    "tipo_malo", ["symlink", "hardlink", "absoluta", "puntos", "fifo", "chr", "blk"])
def test_tar_peligroso_se_rechaza_entero(tmp_path: Path, tipo_malo: str, modo: str):
    tipo = {"w": "tar", "w:gz": "gz", "w:bz2": "bz2"}[modo]
    r = _llamar(_tar_malo(tipo_malo, modo), tipo, tmp_path)
    assert r.aviso in ("enlace_en_comprimido", "ruta_insegura")
    assert not any((tmp_path / "dest").iterdir())


def test_tar_directorios_se_saltan(tmp_path: Path):
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        d = tarfile.TarInfo("./")
        d.type = tarfile.DIRTYPE
        t.addfile(d)
        f = tarfile.TarInfo("./a.txt")
        f.size = 1
        t.addfile(f, BytesIO(b"A"))
    r = _llamar(buf.getvalue(), "tar", tmp_path)
    assert r.aviso is None and r.archivos == ["a.txt"]


def test_tar_disperso_se_rechaza(tmp_path: Path):
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        info = tarfile.TarInfo("s.bin")
        info.type = tarfile.GNUTYPE_SPARSE
        t.addfile(info)
    r = _llamar(buf.getvalue(), "tar", tmp_path)
    assert r.aviso == "comprimido_corrupto"
    assert not any((tmp_path / "dest").iterdir())


def test_tar_tipo_raro_se_rechaza(tmp_path: Path):
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        info = tarfile.TarInfo("raro")
        info.type = b"Z"
        t.addfile(info)
    r = _llamar(buf.getvalue(), "tar", tmp_path)
    assert r.aviso is not None
    assert not any((tmp_path / "dest").iterdir())


def test_tar_truncado_es_corrupto(tmp_path: Path):
    datos = _tar({"a.txt": b"A" * 5000}, "w:gz")
    assert _llamar(datos[: len(datos) // 2], "gz", tmp_path).aviso == "comprimido_corrupto"
    assert not any((tmp_path / "dest").iterdir())
    assert _llamar(
        _tar({"a.txt": b"A" * 5000})[:700], "tar", tmp_path / "otro"
    ).aviso == "comprimido_corrupto"
    assert not any((tmp_path / "otro" / "dest").iterdir())


def test_tar_duplicado_se_omite(tmp_path: Path):
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for contenido in (b"1", b"2"):
            info = tarfile.TarInfo("a.txt")
            info.size = 1
            t.addfile(info, BytesIO(contenido))
    r = _llamar(buf.getvalue(), "tar", tmp_path)
    assert r.archivos == ["a.txt"] and r.omitidos == {"a.txt": "nombre_duplicado"}
    assert (tmp_path / "dest" / "a.txt").read_bytes() == b"1"


def test_tar_tamano_declarado_excede(tmp_path: Path):
    datos = _tar({"a.bin": b"\x00" * 3000})
    r = _llamar(datos, "tar", tmp_path, Limites(comprimido_bytes=1000))
    assert r.aviso == "comprimido_demasiado_grande" and not any((tmp_path / "dest").iterdir())


def test_tar_demasiados_archivos(tmp_path: Path):
    datos = _tar({f"f{i}.txt": b"x" for i in range(10)})
    r = _llamar(datos, "tar", tmp_path, Limites(comprimido_archivos=5))
    assert r.aviso == "demasiados_archivos" and not any((tmp_path / "dest").iterdir())


def test_tar_gz_muchos_directorios_se_corta(tmp_path: Path):
    # Miles de miembros diminutos (directorios): el conteo corta antes de descomprimir todo.
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for i in range(300):
            d = tarfile.TarInfo(f"d{i}")
            d.type = tarfile.DIRTYPE
            t.addfile(d)
    r = _llamar(buf.getvalue(), "gz", tmp_path, Limites(comprimido_archivos=50))
    assert r.aviso == "demasiados_archivos"


def test_tar_gz_flujo_enorme_con_tamanos_pequenos(tmp_path: Path):
    # Registro de nombre largo (GNU) cuyo contenido enorme no cuenta como tamano de ningun miembro:
    # `_aceptar` no lo ve, pero el tope de bytes descomprimidos lo corta.
    import gzip
    import tarfile
    n = 4 * 2**20
    largo = tarfile.TarInfo("././@LongLink")
    largo.type = tarfile.GNUTYPE_LONGNAME
    largo.size = n
    miembro = tarfile.TarInfo("a.txt")
    tar = (largo.tobuf(tarfile.GNU_FORMAT, "utf-8", "surrogateescape") + b"a" * (n - 1) + b"\x00"
           + miembro.tobuf(tarfile.GNU_FORMAT, "utf-8", "surrogateescape") + b"\x00" * 1024)
    r = _llamar(
        gzip.compress(tar), "gz", tmp_path,
        Limites(comprimido_bytes=2**20, comprimido_archivos=10))
    assert r.aviso == "comprimido_demasiado_grande"
    assert not any((tmp_path / "dest").iterdir())


def test_tar_gz_plazo_vencido(tmp_path: Path):
    import time
    datos = _tar({"a.txt": b"A"}, "w:gz")
    destino, trabajo = tmp_path / "d", tmp_path / "t"
    r = extraer(datos, "gz", destino, trabajo, Limites(), time.monotonic() - 1)
    assert r.aviso == "tiempo"


def test_gz_de_un_archivo(tmp_path: Path):
    import gzip
    r = extraer(
        gzip.compress(b"a,b\n1,2\n"), "gz", tmp_path / "d", tmp_path / "t", Limites(), _fin(),
                nombre="precios.csv.gz")
    assert r.archivos == ["precios.csv"]
    assert (tmp_path / "d" / "precios.csv").read_bytes() == b"a,b\n1,2\n"


def test_bz2_de_un_archivo(tmp_path: Path):
    import bz2
    r = extraer(
        bz2.compress(b"hola"), "bz2", tmp_path / "d", tmp_path / "t", Limites(), _fin(),
        nombre="n.txt.bz2")
    assert r.archivos == ["n.txt"]


@pytest.mark.parametrize("nombre", ["", "..gz", "../x.gz", "a:b.gz", "con.gz", ".gz"])
def test_gz_nombre_inseguro_cae_a_contenido(tmp_path: Path, nombre: str):
    import gzip
    r = extraer(
        gzip.compress(b"hola"), "gz", tmp_path / "d", tmp_path / "t", Limites(), _fin(),
        nombre=nombre)
    assert r.aviso is None and r.archivos == ["contenido"]


def test_gz_vacio_da_contenido_vacio(tmp_path: Path):
    import gzip
    r = extraer(gzip.compress(b""), "gz", tmp_path / "d", tmp_path / "t", Limites(), _fin())
    assert r.aviso is None and r.archivos == ["contenido"]


def test_gz_bomba(tmp_path: Path):
    import gzip
    datos = gzip.compress(b"\x00" * (3 * 2**20))
    r = extraer(
        datos, "gz", tmp_path / "d", tmp_path / "t", Limites(comprimido_bytes=2**20), _fin(),
        nombre="x.gz")
    assert r.aviso == "comprimido_demasiado_grande"
    assert not any((tmp_path / "d").iterdir())


def test_gz_corrupto(tmp_path: Path):
    r = extraer(b"\x1f\x8b" + b"\x00" * 30, "gz", tmp_path / "d", tmp_path / "t", Limites(), _fin())
    assert r.aviso == "comprimido_corrupto"
    r = extraer(b"BZh9" + b"\x00" * 30, "bz2", tmp_path / "d2", tmp_path / "t2", Limites(), _fin())
    assert r.aviso == "comprimido_corrupto"


def test_gz_plazo_vencido_en_un_archivo(tmp_path: Path):
    import gzip
    import time
    r = extraer(
        gzip.compress(b"hola"), "gz", tmp_path / "d", tmp_path / "t", Limites(),
        time.monotonic() - 1)
    assert r.aviso == "tiempo"


def test_bz2_tar_y_convertir_dice_es_comprimido():
    from docintake import convertir
    r = convertir(_tar({"a.csv": b"x"}, "w:bz2"), "a.tar.bz2")
    assert "es_comprimido" in r.avisos
    assert "extension_no_coincide" not in r.avisos


@pytest.mark.parametrize(("nombre", "modo"), [("a.tar.gz", "w:gz"), ("a.tgz", "w:gz"),
                                              ("a.tbz2", "w:bz2"),
                                              ("a.tar", "w"), ("a.gz", "w:gz")])
def test_extension_de_tar_coincide(nombre: str, modo: str):
    from docintake import convertir
    r = convertir(_tar({"a.csv": b"x"}, modo), nombre)
    assert "es_comprimido" in r.avisos
    assert "extension_no_coincide" not in r.avisos


def test_tar_plano_por_firma():
    from docintake import detectar_tipo
    assert detectar_tipo(_tar({"a.csv": b"x"}, "w")) == "tar"


@pytest.mark.parametrize("nombre", ["../x", "/abs", "a/../../x", "/"])
def test_tar_directorio_inseguro_se_rechaza(tmp_path: Path, nombre: str):
    import tarfile
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        ok = tarfile.TarInfo("bueno.txt")
        ok.size = 1
        t.addfile(ok, BytesIO(b"x"))
        d = tarfile.TarInfo(nombre)
        d.type = tarfile.DIRTYPE
        t.addfile(d)
    r = _llamar(buf.getvalue(), "tar", tmp_path)
    assert r.aviso == "ruta_insegura"
    assert not any((tmp_path / "dest").iterdir())


def _proceso(texto: str, codigo: int = 1) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(args=["7z"], returncode=codigo,
                                       stdout=texto.encode("utf-8"), stderr=b"")


def _partes(tmp_path: Path, tamanos: list[int]) -> list[Path]:
    partes = []
    for i, tamano in enumerate(tamanos, 1):
        p = tmp_path / f"b.7z.{i:03d}"
        p.write_bytes(b"x" * tamano)
        partes.append(p)
    return partes


def test_falla_de_salida_volumen_faltante_partes_iguales(tmp_path: Path):
    partes = _partes(tmp_path, [1024, 1024, 1024])
    p = _proceso("ERROR: Can not open the file as archive")
    falla = _falla_de_salida(p, True, partes)
    assert str(falla) == "volumen_faltante"


def test_falla_de_salida_corrupto_partes_diferentes(tmp_path: Path):
    partes = _partes(tmp_path, [1024, 1024, 512])
    p = _proceso("ERROR: Can not open the file as archive")
    falla = _falla_de_salida(p, True, partes)
    assert str(falla) == "comprimido_corrupto"


def test_falla_de_salida_corrupto_sin_volumenes(tmp_path: Path):
    partes = _partes(tmp_path, [1024, 1024, 1024])
    p = _proceso("ERROR: Can not open the file as archive")
    falla = _falla_de_salida(p, False, partes)
    assert str(falla) == "comprimido_corrupto"


def test_falla_de_salida_cifrado_partes_iguales(tmp_path: Path):
    partes = _partes(tmp_path, [1024, 1024, 1024])
    p = _proceso("Wrong password")
    falla = _falla_de_salida(p, True, partes)
    assert str(falla) == "cifrado"


# --- Pruebas nuevas: fallos de escritura y tar cortado ---

def _monkeypatch_escritura(monkeypatch, tmp_path, error_en_close=False):
    """Parchea builtins.open para que falle solo bajo tmp_path/"dest"."""
    import builtins

    dest = tmp_path / "dest"
    open_original = builtins.open

    class _FalloEscritura:
        """Context manager cuyo write (y opcionalmente close/__exit__) lanza ENOSPC."""
        def __init__(self, *args, **kwargs):
            self._f = open_original(*args, **kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._f.close()
            if error_en_close:
                raise OSError(errno.ENOSPC, "No space left on device")
            return False

        def write(self, datos):
            if not error_en_close:
                raise OSError(errno.ENOSPC, "No space left on device")
            return self._f.write(datos)

        def close(self):
            if error_en_close:
                raise OSError(errno.ENOSPC, "No space left on device")
            return self._f.close()

        def __getattr__(self, nombre):
            return getattr(self._f, nombre)

    def open_parcheado(ruta, *args, **kwargs):
        modo = args[0] if args else kwargs.get("mode", "")
        if "xb" in modo and Path(ruta).is_relative_to(dest):
            return _FalloEscritura(ruta, *args, **kwargs)
        return open_original(ruta, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_parcheado)


def test_sin_permiso_al_crear_es_sin_espacio(tmp_path, monkeypatch):
    dest = tmp_path / "dest"
    mkdir_original = Path.mkdir

    def mkdir_parcheado(self, *args, **kwargs):
        if self != dest and self.is_relative_to(dest):
            raise PermissionError(errno.EACCES, "Permission denied")
        return mkdir_original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir_parcheado)
    datos = _tar({"sub/a.txt": b"A"})
    res = _llamar(datos, "tar", tmp_path)
    assert res.aviso == "sin_espacio_temporal"


def test_gz_corrupto_sigue_siendo_corrupto(tmp_path):
    datos = b"\x1f\x8b" + b"basura" * 100
    res = _llamar(datos, "gz", tmp_path)
    assert res.aviso == "comprimido_corrupto"


def test_nombre_no_admitido_sigue_no_extraido(tmp_path, monkeypatch):
    # Tar con dos entradas; open falla con EINVAL solo para una.
    import builtins

    dest = tmp_path / "dest"
    open_original = builtins.open

    def open_parcheado(ruta, *args, **kwargs):
        if isinstance(ruta, Path) and ruta.is_relative_to(dest) and ruta.name == "rechazada.txt":
            raise OSError(errno.EINVAL, "Invalid argument")
        return open_original(ruta, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_parcheado)

    datos = _tar({"rechazada.txt": b"X", "buena.txt": b"B"})
    res = _llamar(datos, "tar", tmp_path)
    assert res.omitidos == {"rechazada.txt": "no_extraido"}
    assert "buena.txt" in res.archivos
    assert res.aviso is None


@pytest.mark.parametrize("tipo", ["zip", "tar"])
def test_archivo_sobre_carpeta_sigue_no_extraido(tmp_path, tipo):
    if tipo == "zip":
        datos = _zip([("a/x.txt", b"A"), ("a", b""), ("b.txt", b"B")])
    else:
        import tarfile
        buf = BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            info = tarfile.TarInfo("a/x.txt")
            info.size = 1
            t.addfile(info, BytesIO(b"A"))
            info2 = tarfile.TarInfo("a")
            info2.size = 0
            t.addfile(info2, BytesIO(b""))
            info3 = tarfile.TarInfo("b.txt")
            info3.size = 1
            t.addfile(info3, BytesIO(b"B"))
        datos = buf.getvalue()
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso is None
    assert res.omitidos == {"a": "no_extraido"}
    assert res.archivos == ["a/x.txt", "b.txt"]


@pytest.mark.parametrize("tipo", ["tar", "gz"])
def test_tar_cortado_en_encabezado_es_corrupto(tmp_path, tipo):
    t = _tar({"a.txt": b"A" * 100, "b.txt": b"B"})
    datos = t[:1024 + 300]
    if tipo == "gz":
        datos = gzip.compress(datos)
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso == "comprimido_corrupto"
    assert not any((tmp_path / "dest").iterdir())


def test_tar_sin_relleno_final_sigue_ok(tmp_path):
    t = _tar({"a.txt": b"A"})
    res = _llamar(t[:1024], "tar", tmp_path)
    assert res.aviso is None
    assert "a.txt" in res.archivos


@pytest.mark.parametrize("tipo", ["tar", "gz"])
@pytest.mark.parametrize("cola", ["basura", "otro_tar"])
def test_tar_lo_que_sigue_al_marcador_se_ignora(tmp_path, tipo, cola):
    t = _tar({"a.txt": b"A"})  # cabecera + datos (1024) y el marcador de fin a continuacion
    datos = t + (b"basura" * 100 if cola == "basura" else _tar({"b.txt": b"B"}))
    if tipo == "gz":
        datos = gzip.compress(datos)
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso is None
    assert res.archivos == ["a.txt"]


@pytest.mark.parametrize("tipo", ["tar", "gz"])
@pytest.mark.parametrize("resto", [b"x" * 700, bytes(512) + b"x" * 100, bytes(1023) + b"x"],
                         ids=["encabezado_invalido", "un_bloque_en_cero", "ultimo_byte"])
def test_tar_sin_marcador_con_bytes_es_corrupto(tmp_path, tipo, resto):
    datos = _tar({"a.txt": b"A"})[:1024] + resto
    if tipo == "gz":
        datos = gzip.compress(datos)
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso == "comprimido_corrupto"
    assert not any((tmp_path / "dest").iterdir())


@pytest.mark.parametrize("tipo", ["tar", "gz"])
def test_tar_grande_sigue_ok(tmp_path, tipo):
    t = _tar({"a.bin": b"A" * 200_000, "b.txt": b"B"})
    datos = gzip.compress(t) if tipo == "gz" else t
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso is None
    assert res.archivos == ["a.bin", "b.txt"]


@pytest.mark.parametrize("tipo", ["tar", "gz"])
def test_tar_grande_cortado_en_encabezado_es_corrupto(tmp_path, tipo):
    t = _tar({"a.bin": b"A" * 200_000, "b.txt": b"B"})
    # El primer miembro ocupa 512 (cabecera) + 200_000 redondeado hacia arriba a multiplo de 512.
    relleno = (512 - (200_000 % 512)) % 512
    fin_primero = 512 + 200_000 + relleno
    # Cortar 300 bytes despues del inicio del segundo encabezado.
    datos = t[: fin_primero + 512 + 300]
    if tipo == "gz":
        datos = gzip.compress(datos)
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso == "comprimido_corrupto"
    assert not any((tmp_path / "dest").iterdir())


@pytest.mark.parametrize("tipo", ["7z", "rar"])
def test_7z_rar_escritura_falla_es_sin_espacio_temporal(tmp_path, monkeypatch, tipo):
    write_original = Path.write_bytes

    def write_bytes_parcheado(self, datos):
        if self.name.startswith("entrada"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return write_original(self, datos)

    monkeypatch.setattr(Path, "write_bytes", write_bytes_parcheado)
    res = _llamar(b"x", tipo, tmp_path)
    assert res.aviso == "sin_espacio_temporal"
    assert list((tmp_path / "dest").iterdir()) == []


@pytest.mark.parametrize("tipo", ["gz", "bz2"])
@pytest.mark.parametrize("n", [1, 9216, 9728, 10240, 20000])
@pytest.mark.parametrize("basura", [False, True])
def test_tar_comprimido_abre_base_veces_correctas(tmp_path, monkeypatch, tipo, n, basura):
    llamadas = {"n": 0}
    abrir_original = comprimidos._abrir_base

    def abrir_espiado(datos, t):
        llamadas["n"] += 1
        return abrir_original(datos, t)

    monkeypatch.setattr(comprimidos, "_abrir_base", abrir_espiado)

    t = _tar({"a.bin": b"a" * n})
    fin = 512 + (n + 511) // 512 * 512
    if basura:
        datos_tar = t[:fin] + b"\x55" * 512
    else:
        datos_tar = t
    if tipo == "gz":
        datos = gzip.compress(datos_tar)
    else:
        datos = bz2.compress(datos_tar)

    res = _llamar(datos, tipo, tmp_path)
    if basura:
        assert res.aviso == "comprimido_corrupto"
        assert llamadas["n"] == 2
    else:
        assert res.aviso is None
        assert res.archivos == ["a.bin"]
        assert llamadas["n"] == 3


@pytest.mark.parametrize("error_en_close", [False, True])
@pytest.mark.parametrize("tipo", ["zip", "tar", "gz"])
def test_disco_lleno_es_sin_espacio(tmp_path, monkeypatch, error_en_close, tipo):
    _monkeypatch_escritura(monkeypatch, tmp_path, error_en_close=error_en_close)
    if tipo == "gz":
        datos = gzip.compress(b"hola")
    elif tipo == "tar":
        datos = _tar({"a.txt": b"A"})
    else:
        datos = _zip([("a.txt", b"A")])
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso == "sin_espacio_temporal"


# --- Pruebas nuevas: fin de tar y fallos de escritura ---

@pytest.mark.parametrize("tipo", ["tar", "gz", "bz2"])
def test_tar_segundo_bloque_fuera_del_registro_es_corrupto(tmp_path, tipo):
    t = _tar({"a.bin": b"a" * 9216})
    datos_tar = t[:9728] + bytes(512) + b"\x55" * 512
    if tipo == "gz":
        datos = gzip.compress(datos_tar)
    elif tipo == "bz2":
        datos = bz2.compress(datos_tar)
    else:
        datos = datos_tar
    res = _llamar(datos, tipo, tmp_path)
    assert res.aviso == "comprimido_corrupto"
    assert list((tmp_path / "dest").iterdir()) == []


def test_lector_cola_lee_hasta_el_final_y_luego_corrupto():
    lector = comprimidos._Lector(BytesIO(bytes(100_000)), 200_000, _fin())
    while lector.read():
        pass
    with pytest.raises(comprimidos._Falla, match="comprimido_corrupto"):
        lector.bytes_desde(0, 10)


def _parchear_mkdir_solo_nombre(monkeypatch, nombre_fallo):
    mkdir_original = Path.mkdir

    def mkdir_parcheado(self, *args, **kwargs):
        if self.name == nombre_fallo:
            raise OSError(errno.ENOSPC, "No space left on device")
        return mkdir_original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir_parcheado)


def test_extraer_mkdir_dest_falla_es_sin_espacio_temporal(tmp_path, monkeypatch):
    _parchear_mkdir_solo_nombre(monkeypatch, "dest")
    res = extraer(
        _zip([("a.txt", b"A")]), "zip", tmp_path / "dest", tmp_path / "trabajo", Limites(), _fin())
    assert res.aviso == "sin_espacio_temporal"


def test_extraer_mkdir_trabajo_falla_es_sin_espacio_temporal(tmp_path, monkeypatch):
    _parchear_mkdir_solo_nombre(monkeypatch, "trabajo")
    res = extraer(
        _zip([("a.txt", b"A")]), "zip", tmp_path / "dest", tmp_path / "trabajo", Limites(), _fin())
    assert res.aviso == "sin_espacio_temporal"


def test_extraer_volumenes_mkdir_dest_falla_es_sin_espacio_temporal(tmp_path, monkeypatch):
    _parchear_mkdir_solo_nombre(monkeypatch, "dest")
    parte = tmp_path / "x.7z.001"
    parte.write_bytes(b"x")
    res = extraer_volumenes([parte], "7z", tmp_path / "dest", Limites(), _fin())
    assert res.aviso == "sin_espacio_temporal"


@pytest.mark.parametrize("tipo", ["7z", "rar"])
def test_7z_rar_error_no_escritura_se_propaga(tmp_path, monkeypatch, tipo):
    write_original = Path.write_bytes

    def write_bytes_parcheado(self, datos):
        if self.name.startswith("entrada"):
            raise OSError(errno.EIO, "I/O error")
        return write_original(self, datos)

    monkeypatch.setattr(Path, "write_bytes", write_bytes_parcheado)
    with pytest.raises(OSError) as excinfo:
        _llamar(b"x", tipo, tmp_path)
    assert excinfo.value.errno == errno.EIO
