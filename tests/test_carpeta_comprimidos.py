"""Pruebas para expansion de comprimidos en convertir_carpeta y convertir_comprimido."""

import errno
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

from docintake import Limites, convertir_comprimido
from docintake import carpeta
from docintake.carpeta import convertir_carpeta


def _zip(entradas: dict[str, bytes]) -> bytes:
    """Crea un zip en memoria con las entradas dadas."""
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nombre, contenido in entradas.items():
            zf.writestr(nombre, contenido)
    return buf.getvalue()


def _zip_cifrado(entradas: dict[str, bytes]) -> bytes:
    """Crea un zip con el bit de cifrado puesto en cabeceras local y central."""
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nombre, contenido in entradas.items():
            zf.writestr(nombre, contenido)
    data = bytearray(buf.getvalue())
    # Poner bit de cifrado (bit 0 del general purpose flag) en cada cabecera local y central
    # Local file header: PK\003\004, flag en offset +6
    # Central directory header: PK\001\002, flag en offset +8
    i = 0
    while i < len(data) - 4:
        if data[i:i+4] == b"PK\x03\x04":
            if i + 8 <= len(data):
                data[i+6] |= 0x01  # bit 0 = encrypted
            i += 4
        elif data[i:i+4] == b"PK\x01\x02":
            if i + 10 <= len(data):
                data[i+8] |= 0x01
            i += 4
        else:
            i += 1
    return bytes(data)


def test_convertir_comprimido_zip(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({
        "a.csv": b"x,y\n1,2\n",
        "sub/b.html": b"<html><body><p>hola</p></body></html>",
    })
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m = convertir_comprimido(zip_path, out_dir)

    assert set(m["archivos"].keys()) == {"a.csv", "sub/b.html"}
    assert m["archivos"]["a.csv"]["estado"] == "ok"
    assert m["archivos"]["sub/b.html"]["estado"] == "ok"
    md_path = out_dir / m["archivos"]["a.csv"]["md"]
    assert md_path.is_file()
    assert "| 1 | 2 |" in md_path.read_text(encoding="utf-8")


def test_carpeta_expande_zip(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)
    sha_zip = hashlib.sha256(zip_bytes).hexdigest()

    m = convertir_carpeta(in_dir, out_dir)

    assert m["archivos"]["bases.zip"]["sha256"] == sha_zip
    assert m["archivos"]["bases.zip"]["estado"] == "ok"
    assert m["archivos"]["bases.zip"]["avisos"] == ["comprimido_expandido"]
    assert m["archivos"]["bases.zip"]["md"] is None
    assert m["archivos"]["bases.zip/a.csv"]["estado"] == "ok"


def test_carpeta_zip_cifrado(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip_cifrado({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m = convertir_carpeta(in_dir, out_dir)

    assert m["archivos"]["bases.zip"]["estado"] == "rechazado"
    assert "cifrado" in m["archivos"]["bases.zip"]["avisos"]
    # No debe haber claves que empiecen con "bases.zip/"
    for clave in m["archivos"]:
        assert not clave.startswith("bases.zip/")


def test_anidacion_de_tres_niveles(tmp_path, caplog):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    # Nivel 3: z3.zip con c.csv
    z3 = _zip({"c.csv": b"c\n"})
    # Nivel 2: z2.zip con z3.zip
    z2 = _zip({"z3.zip": z3})
    # Nivel 1: z1.zip con z2.zip y a.csv
    z1 = _zip({"z2.zip": z2, "a.csv": b"a\n"})

    zip_path = in_dir / "z1.zip"
    zip_path.write_bytes(z1)

    m = convertir_carpeta(in_dir, out_dir)

    assert m["archivos"]["z1.zip"]["estado"] == "ok"
    assert m["archivos"]["z1.zip/z2.zip"]["estado"] == "ok"
    assert m["archivos"]["z1.zip/z2.zip/z3.zip"]["estado"] == "rechazado"
    assert "anidacion" in m["archivos"]["z1.zip/z2.zip/z3.zip"]["avisos"]
    caplog.set_level("INFO", logger="docintake")
    convertir_carpeta(in_dir, out_dir)
    assert "reconvertidos=0" in caplog.text
    # No debe existir la entrada del archivo interno del nivel 3
    assert "z1.zip/z2.zip/z3.zip/c.csv" not in m["archivos"]


def test_omitido_en_manifiesto(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    # Zip con A.csv y a.csv (duplicado case-insensitive en Windows, pero el extractor lo detecta)
    zip_bytes = _zip({"A.csv": b"x,y\n1,2\n", "a.csv": b"x,y\n3,4\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m = convertir_carpeta(in_dir, out_dir)

    # La primera aparicion gana en todos los sistemas; la segunda no se pierde en silencio.
    assert m["archivos"]["bases.zip/A.csv"]["estado"] == "ok"
    assert m["archivos"]["bases.zip/a.csv"] == {
        "sha256": "", "estado": "no_soportado", "avisos": ["nombre_duplicado"], "md": None,
        "metadatos": None,
    }


def test_cli_convertir_zip(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "docintake", "convertir", str(zip_path), "--salida", str(out_dir)],
        capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    manifiesto_path = out_dir / "manifiesto.json"
    assert manifiesto_path.is_file()
    m = json.loads(manifiesto_path.read_text(encoding="utf-8"))
    assert "a.csv" in m["archivos"]


def test_registro_llega_a_convertir_comprimido(tmp_path):
    script = tmp_path / "script_registro.py"
    script.write_text("""
import sys
from pathlib import Path
from docintake import convertir_comprimido, registro
from docintake.registro import Conversion
from docintake.tipos import Tramo

def conv(datos, contexto):
    return Conversion("ok", [Tramo("pagina:1", "dwg ok")])

if __name__ == "__main__":
    registro.registrar("dwg", conv, firma=b"AC10")
    in_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    in_dir.mkdir(parents=True, exist_ok=True)
    # Crear zip con plano.dwg
    import zipfile, io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("plano.dwg", b"AC1032" + b"\\x00" * 20)
    zip_path = in_dir / "planos.zip"
    zip_path.write_bytes(buf.getvalue())
    m = convertir_comprimido(zip_path, out_dir)
    # imprimir estado del archivo plano.dwg
    print(m["archivos"]["plano.dwg"]["estado"])
""", encoding="utf-8")
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [sys.executable, str(script), str(in_dir), str(out_dir)],
        capture_output=True, text=True, timeout=120, encoding="utf-8"
    )
    assert result.stdout.strip() == "ok", result.stderr


def test_convertir_comprimido_rechaza_no_comprimido(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    txt_path = in_dir / "archivo.txt"
    txt_path.write_text("hola", encoding="utf-8")

    with pytest.raises(ValueError, match="origen no es un comprimido zip, rar, 7z, tar, gz o bz2"):
        convertir_comprimido(txt_path, out_dir)


def test_rerun_zip_sin_cambios_conserva_internas(tmp_path, monkeypatch):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m1 = convertir_carpeta(in_dir, out_dir)

    def falla(*args, **kwargs):
        raise AssertionError("no debe re-extraer")

    import docintake.carpeta
    monkeypatch.setattr(docintake.carpeta, "_extraer", falla)

    m2 = convertir_carpeta(in_dir, out_dir)

    assert m2 == m1
    md_path = out_dir / m2["archivos"]["bases.zip/a.csv"]["md"]
    assert md_path.is_file()


def test_rerun_zip_cambiado_reemplaza_internas(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m1 = convertir_carpeta(in_dir, out_dir)
    md_viejo = out_dir / m1["archivos"]["bases.zip/a.csv"]["md"]

    # Reescribir el zip con contenido diferente
    zip_bytes2 = _zip({"b.csv": b"x,y\n3,4\n"})
    zip_path.write_bytes(zip_bytes2)

    m2 = convertir_carpeta(in_dir, out_dir)

    assert "bases.zip/a.csv" not in m2["archivos"]
    assert "bases.zip/b.csv" in m2["archivos"]
    assert not md_viejo.exists()


def test_rerun_interna_sin_md_reextrae(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n"})
    zip_path = in_dir / "bases.zip"
    zip_path.write_bytes(zip_bytes)

    m1 = convertir_carpeta(in_dir, out_dir)
    md_path = out_dir / m1["archivos"]["bases.zip/a.csv"]["md"]
    assert md_path.is_file()
    md_path.unlink()

    m2 = convertir_carpeta(in_dir, out_dir)

    md_path2 = out_dir / m2["archivos"]["bases.zip/a.csv"]["md"]
    assert md_path2.is_file()


def test_requiere_7zip_se_reintenta():
    from docintake.carpeta import _REINTENTAR
    assert "requiere_7zip" in _REINTENTAR


def _docx_grande(tamano: int) -> bytes:
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml'
            '.document.main+xml"/></Types>')
        z.writestr("word/document.xml", "<w:document/>")
        z.writestr("relleno.bin", os.urandom(tamano))
    return buf.getvalue()


def test_docx_grande_respeta_archivo_bytes(tmp_path):
    # La firma PK no basta para usar el tope de comprimidos: un .docx sigue con archivo_bytes.
    from docintake import Limites, convertir
    origen = tmp_path / "in"
    origen.mkdir()
    (origen / "informe.docx").write_bytes(_docx_grande(4096))
    limites = Limites(archivo_bytes=1024)
    r = convertir(origen / "informe.docx", "informe.docx", limites=limites)
    assert (r.estado, list(r.avisos)) == ("rechazado", ["archivo_grande"])
    m = convertir_carpeta(origen, tmp_path / "out", limites=limites)
    assert m["archivos"]["informe.docx"]["estado"] == "rechazado"
    assert m["archivos"]["informe.docx"]["avisos"] == ["archivo_grande"]


def test_anidados_comparten_el_tope_del_comprimido_de_arriba(tmp_path):
    # z1 trae 600 bytes propios y z2.zip, que trae otros 600: con un tope de 1000 el anidado ya no
    # cabe.
    from docintake import Limites
    z2 = _zip({"b.csv": b"x,y\n" + b"1,2\n" * 150})
    z1 = _zip({"a.csv": b"x,y\n" + b"1,2\n" * 150, "z2.zip": z2})
    origen = tmp_path / "in"
    origen.mkdir()
    (origen / "z1.zip").write_bytes(z1)
    m = convertir_carpeta(origen, tmp_path / "out", limites=Limites(comprimido_bytes=1000))
    assert m["archivos"]["z1.zip"]["estado"] == "ok"
    assert m["archivos"]["z1.zip/z2.zip"]["estado"] == "rechazado"
    assert "comprimido_demasiado_grande" in m["archivos"]["z1.zip/z2.zip"]["avisos"]
    assert "z1.zip/z2.zip/b.csv" not in m["archivos"]


def test_rechazo_por_tope_se_reintenta_al_cambiar_limites(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "b.zip").write_bytes(_zip({"a.csv": b"a,b\n1,2\n", "c.csv": b"a,b\n3,4\n"}))
    m1 = convertir_carpeta(o, d, limites=Limites(comprimido_archivos=1))
    assert m1["archivos"]["b.zip"]["estado"] == "rechazado"
    assert "demasiados_archivos" in m1["archivos"]["b.zip"]["avisos"]
    assert m1["limites"]["comprimido_archivos"] == 1
    m2 = convertir_carpeta(o, d)  # limites por defecto: cambiaron
    assert m2["archivos"]["b.zip"]["estado"] == "ok"
    assert m2["archivos"]["b.zip/a.csv"]["estado"] == "ok"


def test_mismos_limites_reutiliza_el_rechazo(tmp_path, caplog):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "b.zip").write_bytes(_zip({"a.csv": b"a,b\n1,2\n", "c.csv": b"a,b\n3,4\n"}))
    lim = Limites(comprimido_archivos=1)
    convertir_carpeta(o, d, limites=lim)
    caplog.set_level("INFO", logger="docintake")
    convertir_carpeta(o, d, limites=lim)
    assert "reconvertidos=0" in caplog.text


def test_rechazo_interno_se_reintenta_al_cambiar_limites(tmp_path):
    # El comprimido se expande; una entrada interna sale rechazada por archivo_bytes.
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    grande = b"a,b\n" + b"1,2\n" * 200
    (o / "b.zip").write_bytes(_zip({"g.csv": grande, "p.csv": b"a,b\n1,2\n"}))
    m1 = convertir_carpeta(o, d, limites=Limites(archivo_bytes=500))
    assert m1["archivos"]["b.zip"]["estado"] == "ok"
    assert m1["archivos"]["b.zip/g.csv"]["estado"] == "rechazado"
    m2 = convertir_carpeta(o, d)
    assert m2["archivos"]["b.zip/g.csv"]["estado"] == "ok"


def test_temporal_del_sistema_dentro_de_origen(tmp_path, monkeypatch):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(o / "tmp"))
    (o / "b.zip").write_bytes(_zip({"a.csv": b"a,b\n1,2\n"}))
    creados = []
    real = tempfile.mkdtemp

    def espia(*a, **k):
        p = real(*a, **k)
        creados.append(Path(p).resolve())
        return p

    monkeypatch.setattr(carpeta.tempfile, "mkdtemp", espia)
    m = convertir_carpeta(o, d)
    assert m["archivos"]["b.zip/a.csv"]["estado"] == "ok"
    assert creados and not any(p.is_relative_to(o.resolve()) for p in creados)
    assert not any(p.name.startswith(".docintake-tmp") for p in d.iterdir())
    assert list((o / "tmp").iterdir()) == []


def test_origen_es_el_temporal_del_sistema(tmp_path, monkeypatch):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(o))
    assert carpeta._base_temporal(o.resolve(), d.resolve()) == d.resolve()


def test_temporal_fuera_de_origen_usa_el_del_sistema(tmp_path, monkeypatch):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert carpeta._base_temporal(o.resolve(), d.resolve()) is None


def test_trabajar_usa_el_temporal_indicado(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", None)
    base = tmp_path / "base"
    base.mkdir()
    f = tmp_path / "a.csv"
    f.write_text("a,b\n1,2\n", encoding="utf-8")
    carpeta._trabajar(str(f), "a.csv", Limites(), None, str(base))
    assert tempfile.gettempdir() == str(base)


def test_listar_excluye_temporales_de_la_corrida(tmp_path):
    (tmp_path / "docintake-comprimido-x").mkdir()
    (tmp_path / "docintake-comprimido-x" / "a.csv").write_text("x", encoding="utf-8")
    (tmp_path / "b.csv").write_text("x", encoding="utf-8")
    archivos, _, _ = carpeta._listar(
        tmp_path, frozenset({(tmp_path / "docintake-comprimido-x").resolve()}))
    assert archivos == ["b.csv"]


def test_carpeta_docintake_tmp_del_usuario_no_se_toca(tmp_path, monkeypatch):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (d / ".docintake-tmp").mkdir(parents=True)
    (d / ".docintake-tmp" / "mio.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(tempfile, "tempdir", str(o))
    (o / "b.zip").write_bytes(_zip({"a.csv": b"a,b\n1,2\n"}))
    m = convertir_carpeta(o, d)
    assert m["archivos"]["b.zip/a.csv"]["estado"] == "ok"
    assert (d / ".docintake-tmp" / "mio.txt").read_text(encoding="utf-8") == "x"
    assert [p.name for p in d.iterdir() if p.name.startswith(".docintake-tmp")] == [
        ".docintake-tmp"]


def _tar(entradas: dict[str, bytes], modo: str = "w") -> bytes:
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=modo) as t:
        for nombre, contenido in entradas.items():
            info = tarfile.TarInfo(nombre)
            info.size = len(contenido)
            t.addfile(info, io.BytesIO(contenido))
    return buf.getvalue()


@pytest.mark.parametrize(("nombre", "modo"), [("b.tar.gz", "w:gz"), ("b.tgz", "w:gz"),
                                              ("b.tar", "w"),
                                              ("b.tar.bz2", "w:bz2")])
def test_tar_se_expande(tmp_path, nombre, modo):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / nombre).write_bytes(_tar({"x/a.csv": b"a,b\n1,2\n"}, modo))
    m = convertir_carpeta(o, d)
    assert m["archivos"][nombre]["avisos"] == ["comprimido_expandido"]
    assert m["archivos"][f"{nombre}/x/a.csv"]["estado"] == "ok"


def test_gz_de_un_archivo_se_expande_con_su_nombre(tmp_path):
    import gzip
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "precios.csv.gz").write_bytes(gzip.compress(b"a,b\n1,2\n"))
    m = convertir_carpeta(o, d)
    assert m["archivos"]["precios.csv.gz"]["avisos"] == ["comprimido_expandido"]
    assert m["archivos"]["precios.csv.gz/precios.csv"]["estado"] == "ok"


def test_convertir_comprimido_tar_gz(tmp_path):
    o = tmp_path / "x.tar.gz"
    o.write_bytes(_tar({"a.csv": b"a,b\n1,2\n"}, "w:gz"))
    m = convertir_comprimido(o, tmp_path / "d")
    assert m["archivos"]["a.csv"]["estado"] == "ok"


def test_convertir_comprimido_gz_simple(tmp_path):
    import gzip
    o = tmp_path / "datos.csv.gz"
    o.write_bytes(gzip.compress(b"a,b\n1,2\n"))
    m = convertir_comprimido(o, tmp_path / "d")
    assert m["archivos"]["datos.csv"]["estado"] == "ok"


def test_tar_peligroso_en_carpeta_sale_rechazado(tmp_path):
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("l")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        t.addfile(info)
    o = tmp_path / "o"
    o.mkdir()
    (o / "m.tgz").write_bytes(buf.getvalue())
    m = convertir_carpeta(o, tmp_path / "d")
    assert m["archivos"]["m.tgz"]["estado"] == "rechazado"
    assert "enlace_en_comprimido" in m["archivos"]["m.tgz"]["avisos"]


def _volumenes(o):
    o.mkdir()
    csv = o.parent / "a.csv"
    csv.write_bytes(b"a,b\n" + b"1,2\n" * 767)
    subprocess.run([carpeta.comprimidos.buscar_7zip(), "a", "-mx=0", "-v1k", str(o / "b.7z"),
                    str(csv)],
                   check=True, capture_output=True)


_con_7zip = pytest.mark.skipif(carpeta.comprimidos.buscar_7zip() is None, reason="sin 7-Zip")


@_con_7zip
def test_volumenes_7z_completos(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    _volumenes(o)
    m = convertir_carpeta(o, d)
    assert m["archivos"]["b.7z.001"]["avisos"] == ["comprimido_expandido"]
    assert m["archivos"]["b.7z.002"] == {
        "sha256": "", "estado": "ok", "avisos": ["volumen_de_comprimido"], "md": None,
        "metadatos": None}
    assert m["archivos"]["b.7z.001/a.csv"]["estado"] == "ok"
    (o / "b.7z.004").unlink()
    assert convertir_carpeta(o, d)["archivos"]["b.7z.001"]["avisos"] == ["volumen_faltante"]


@_con_7zip
def test_volumen_intermedio_faltante(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    _volumenes(o)
    (o / "b.7z.002").unlink()
    m = convertir_carpeta(o, d)
    assert m["archivos"]["b.7z.001"]["estado"] == "no_soportado"
    assert "volumen_faltante" in m["archivos"]["b.7z.001"]["avisos"]
    for n in (3, 4):
        e = m["archivos"][f"b.7z.00{n}"]
        assert e["estado"] == "no_soportado"
        assert e["avisos"] == ["volumen_de_comprimido", "volumen_faltante"]


@_con_7zip
def test_parte_suelta_sigue_por_volumenes(tmp_path):
    from docintake import convertir
    o = tmp_path / "o"
    _volumenes(o)
    assert "comprimido_por_volumenes" in convertir((o / "b.7z.001").read_bytes(), "b.7z.001").avisos


def test_grupos_de_volumenes():
    assert carpeta._grupos_de_volumenes(
        ["x/b.7z.002", "x/b.7z.001", "x/c.part1.rar", "x/c.part2.rar", "y.7z"]
    ) == {
        "x/b.7z.001": ["x/b.7z.001", "x/b.7z.002"],
        "x/c.part1.rar": ["x/c.part1.rar", "x/c.part2.rar"]}
    assert carpeta._grupos_de_volumenes(["x/B.7Z.001", "x/b.7z.003", "X/b.7z.002"]) == {
        "x/B.7Z.001": ["x/B.7Z.001", "x/b.7z.003"]}


def test_volumenes_tope_total(tmp_path):
    o = tmp_path / "o"
    o.mkdir()
    (o / "b.7z.001").write_bytes(b"7z\xbc\xaf\x27\x1c" + bytes(50))
    (o / "b.7z.002").write_bytes(bytes(60))
    m = convertir_carpeta(o, tmp_path / "d", limites=Limites(comprimido_entrada_bytes=100))
    assert m["archivos"]["b.7z.001"]["avisos"] == ["comprimido_demasiado_grande"]


def test_volumenes_rar_revisan_lo_extraido(tmp_path, monkeypatch):
    from sietez_falso import instalar_7z
    instalar_7z(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FALSO_LISTADO",
        "Type = Rar5\nMultivolume = +\nVolumes = 2\n----------\nPath = a.csv\nSize = 1\n")
    monkeypatch.setenv(
        "FALSO_CREAR",
        json.dumps([["a.csv", "archivo"], ["otro.csv", "archivo"], ["c.csv", "archivo"]]))
    o = tmp_path / "o"
    o.mkdir()
    (o / "B.PART01.RAR").write_bytes(b"Rar!\x1a\x07\x01\x00")
    (o / "b.part02.rar").write_bytes(bytes(20))
    m = convertir_carpeta(o, tmp_path / "d", limites=Limites(comprimido_archivos=2))
    assert m["archivos"]["B.PART01.RAR"]["avisos"] == ["demasiados_archivos"]
    assert len(m["archivos"]) == 2


def test_volumenes_no_copia_si_superan_tope(tmp_path):
    partes = [tmp_path / "b.7z.001", tmp_path / "b.7z.002"]
    partes[0].write_bytes(b"7z\xbc\xaf\x27\x1c")
    partes[1].write_bytes(bytes(100))
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()
    with pytest.raises(carpeta.comprimidos._Falla, match="comprimido_demasiado_grande"):
        carpeta._copiar_volumenes(
            partes, trabajo, Limites(comprimido_entrada_bytes=100), fin=float("inf"))
    assert not list(trabajo.iterdir())


def test_partes_fallidas(tmp_path):
    o = tmp_path / "o"
    o.mkdir()
    for n in (1, 2):
        (o / f"b.7z.00{n}").write_bytes(b"xxx")
    a = convertir_carpeta(o, tmp_path / "d")["archivos"]
    assert a["b.7z.002"]["estado"] == a["b.7z.001"]["estado"] == "rechazado"
    assert a["b.7z.002"]["avisos"] == ["volumen_de_comprimido", "comprimido_corrupto"]


@_con_7zip
@pytest.mark.parametrize("ancho", [3, 4])
def test_parte_extra(tmp_path, ancho):
    o = tmp_path / "o"
    _volumenes(o)
    if ancho == 4:
        for parte in o.iterdir():
            parte.rename(parte.with_suffix(".0" + parte.suffix[1:]))
    extra = f"b.7z.{5:0{ancho}}"
    (o / extra).write_bytes(b"a,b\n1,2\n")
    a = convertir_carpeta(o, tmp_path / "d")["archivos"]
    assert a[extra]["sha256"]
    assert "volumen_de_comprimido" not in a[extra]["avisos"]
    assert a[f"b.7z.{1:0{ancho}}"]["avisos"] == ["comprimido_expandido"]


def test_partes_excesivas(tmp_path, monkeypatch):
    o = tmp_path / "o"
    o.mkdir()
    for n in (1, 2):
        (o / f"b.7z.00{n}").write_bytes(b"7z\xbc\xaf\x27\x1c")
    monkeypatch.setattr(carpeta.Path, "write_bytes", lambda *_: pytest.fail("copia"))
    a = convertir_carpeta(o, tmp_path / "d", limites=Limites(comprimido_archivos=1))["archivos"]
    assert a["b.7z.001"]["estado"] == "no_soportado"
    assert a["b.7z.002"]["avisos"] == ["volumen_de_comprimido", "demasiados_volumenes"]


def test_partes_plazo(tmp_path, monkeypatch):
    partes = [tmp_path / f"b.7z.00{n}" for n in (1, 2)]
    for p in partes:
        p.write_bytes(b"7z\xbc\xaf\x27\x1c")
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()
    monkeypatch.setattr(carpeta.time, "monotonic", lambda: 1000 if list(trabajo.iterdir()) else 0)
    with pytest.raises(carpeta.comprimidos._Falla, match="tiempo"):
        carpeta._copiar_volumenes(partes, trabajo, Limites(), fin=10)
    assert len(list(trabajo.iterdir())) == 1


def test_convertir_comprimido_modo_invalido_no_toca_nada(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "b.zip").write_bytes(b"PK\x03\x04" + b"\x00" * 20)
    with pytest.raises(ValueError):
        convertir_comprimido(o / "b.zip", d, metadatos="todo")
    assert not d.exists()


def test_progreso_con_comprimido_anidado(tmp_path):
    origen = tmp_path / "o"
    origen.mkdir()
    destino = tmp_path / "d"

    (origen / "a.csv").write_bytes(b"x,y\n1,2\n")
    interno = _zip({"c.csv": b"x,y\n5,6\n"})
    (origen / "z.zip").write_bytes(_zip({"b.csv": b"x,y\n3,4\n", "interno.zip": interno}))

    vistos = []
    m = convertir_carpeta(origen, destino, progreso=lambda h, t: vistos.append((h, t)))
    assert all(h <= t for h, t in vistos) and vistos == sorted(vistos)
    assert vistos[-1] == (5, 5)
    assert m["archivos"]["z.zip/interno.zip/c.csv"]["estado"] == "ok"


def test_progreso_convertir_comprimido(tmp_path):
    origen = tmp_path / "o"
    origen.mkdir()
    destino = tmp_path / "d"
    zip_bytes = _zip({"a.csv": b"x,y\n1,2\n", "b.csv": b"x,y\n3,4\n"})
    (origen / "bases.zip").write_bytes(zip_bytes)

    vistos = []
    convertir_comprimido(origen / "bases.zip", destino, progreso=lambda h, t: vistos.append((h, t)))
    assert vistos == [(0, 2), (1, 2), (2, 2)]


def test_volumen_sin_espacio_al_copiar(tmp_path, monkeypatch):
    o = tmp_path / "o"
    o.mkdir()
    (o / "b.7z.001").write_bytes(b"7z\xbc\xaf\x27\x1c")
    (o / "b.7z.002").write_bytes(b"7z\xbc\xaf\x27\x1c")

    original = Path.write_bytes

    def solo_entrada(self, datos):
        if self.name.startswith("entrada"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return original(self, datos)

    monkeypatch.setattr(Path, "write_bytes", solo_entrada)
    m = convertir_carpeta(o, tmp_path / "d")
    assert m["archivos"]["b.7z.001"]["avisos"] == ["sin_espacio_temporal"]

    partes = [o / "b.7z.001", o / "b.7z.002"]
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()
    with pytest.raises(carpeta.comprimidos._Falla, match="sin_espacio_temporal"):
        carpeta._copiar_volumenes(partes, trabajo, Limites(), fin=float("inf"))
