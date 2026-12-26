"""convertir_carpeta: idempotencia, aislamiento del origen y nombres seguros."""

import contextlib
import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from docintake import Limites, __version__, convertir_carpeta


def _enlaces_posibles() -> bool:
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        try:
            os.symlink(t, os.path.join(t, "e"), target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
    return True


requiere_enlaces = pytest.mark.skipif(
    not _enlaces_posibles(), reason="sin privilegio para crear enlaces simbolicos"
)
# APFS (macOS) rechaza nombres que no son UTF-8 valido con EILSEQ.
nombres_bytes_libres = pytest.mark.skipif(
    os.name == "nt" or sys.platform == "darwin",
    reason="el sistema de archivos solo admite nombres UTF-8 o UTF-16",
)


def _huella(raiz: Path) -> dict[str, tuple[str, int]]:
    out = {}
    for dp, dn, fn in os.walk(raiz):
        for n in dn + fn:
            p = Path(dp) / n
            st = p.lstat()
            h = (hashlib.sha256(p.read_bytes()).hexdigest()
                 if p.is_file() and not p.is_symlink() else "")
            out[str(p.relative_to(raiz))] = (h, st.st_mtime_ns)
    return out


def _origen(tmp_path: Path) -> Path:
    o = tmp_path / "origen"
    (o / "sub").mkdir(parents=True)
    (o / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (o / "sub" / "b.html").write_text(
        "<!DOCTYPE html><html><body><h1>Hola</h1><p>mundo</p></body></html>", encoding="utf-8")
    return o


def _viejo(destino: Path) -> None:
    for md in destino.rglob("*.md"):
        os.utime(md, ns=(10**9, 10**9))


def test_carpeta_convierte_y_escribe_manifiesto(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    m = convertir_carpeta(o, d, procesos=2)
    assert set(m) == {"version", "limites", "archivos", "metadatos"}
    assert m["version"] == __version__
    assert m["metadatos"] == "basicos"
    assert set(m["archivos"]) == {"a.csv", "sub/b.html"}
    e = m["archivos"]["a.csv"]
    assert e["estado"] == "ok" and e["md"] == "a.csv.md"
    assert e["sha256"] == hashlib.sha256((o / "a.csv").read_bytes()).hexdigest()
    assert "1" in (d / "a.csv.md").read_text(encoding="utf-8")
    assert (d / "sub" / "b.html.md").exists()
    assert json.loads((d / "manifiesto.json").read_text(encoding="utf-8")) == m


def test_manifiesto_sin_campos_de_opciones(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    bruto = json.loads((d / "manifiesto.json").read_text(encoding="utf-8"))
    assert set(bruto) == {"version", "limites", "archivos", "metadatos"}
    assert bruto["metadatos"] == "basicos"
    for e in bruto["archivos"].values():
        assert set(e) == {"sha256", "estado", "avisos", "md", "metadatos"}
    assert "contrasena" not in (d / "manifiesto.json").read_text(encoding="utf-8")


def test_carpeta_idempotente(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    _viejo(d)
    antes = (d / "manifiesto.json").read_bytes()
    mt = {p: p.stat().st_mtime_ns for p in d.rglob("*.md")}
    m2 = convertir_carpeta(o, d, procesos=2)
    assert {p: p.stat().st_mtime_ns for p in d.rglob("*.md")} == mt
    assert (d / "manifiesto.json").read_bytes() == antes
    assert m2 == json.loads(antes)


def test_carpeta_reconvierte_si_cambia(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    _viejo(d)
    (o / "a.csv").write_text("x,y\n1,3\n", encoding="utf-8")
    convertir_carpeta(o, d, procesos=2)
    assert (d / "a.csv.md").stat().st_mtime_ns > 10**9
    assert (d / "sub" / "b.html.md").stat().st_mtime_ns == 10**9
    assert "3" in (d / "a.csv.md").read_text(encoding="utf-8")


def test_carpeta_reconvierte_si_cambia_la_version(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    _viejo(d)
    man = json.loads((d / "manifiesto.json").read_text(encoding="utf-8"))
    man["version"] = "0.0.0"
    (d / "manifiesto.json").write_text(json.dumps(man), encoding="utf-8")
    m = convertir_carpeta(o, d, procesos=2)
    assert m["version"] == __version__
    assert all(p.stat().st_mtime_ns > 10**9 for p in d.rglob("*.md"))


def test_carpeta_reconvierte_si_falta_el_md(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    (d / "a.csv.md").unlink()
    convertir_carpeta(o, d, procesos=2)
    assert (d / "a.csv.md").exists()


def test_carpeta_no_toca_origen(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    (o / ".oculto").write_text("x", encoding="utf-8")
    antes = _huella(o)
    time.sleep(0.01)
    convertir_carpeta(o, d, procesos=2)
    convertir_carpeta(o, d, procesos=2)
    assert _huella(o) == antes


def test_destino_dentro_de_origen_rechazado(tmp_path):
    o = _origen(tmp_path)
    with pytest.raises(ValueError):
        convertir_carpeta(o, o / "salida")
    with pytest.raises(ValueError):
        convertir_carpeta(o, o)
    with pytest.raises(ValueError):
        convertir_carpeta(o, o / "sub" / ".." / "x")
    with pytest.raises(ValueError):  # origen dentro de destino
        convertir_carpeta(o, tmp_path)
    assert not (o / "salida").exists()


def test_origen_invalido_y_parametros(tmp_path):
    with pytest.raises(ValueError):
        convertir_carpeta(tmp_path / "noexiste", tmp_path / "d")
    f = tmp_path / "f.csv"
    f.write_text("a", encoding="utf-8")
    with pytest.raises(ValueError):
        convertir_carpeta(f, tmp_path / "d")
    o = _origen(tmp_path)
    with pytest.raises(ValueError):
        convertir_carpeta(o, tmp_path / "d", procesos=0)
    with pytest.raises(ValueError):
        convertir_carpeta(o, tmp_path / "d", reciclar_cada=0)


def test_nombres_raros_quedan_en_destino(tmp_path):
    o, d = tmp_path / "origen", tmp_path / "destino"
    o.mkdir()
    raros = [
        "x..a.csv", "a..b.csv", "Ñandú Éxito.csv", "x" * 196 + ".csv",
        "con\\barra.csv", "ctl\x01\x1f.csv", "tilde ó" * 20 + ".csv",
    ]  # fmt: skip
    if os.name == "nt":  # Windows no admite "\\" ni caracteres de control en un nombre
        raros = [n for n in raros if "\\" not in n and all(ord(ch) >= 32 for ch in n)]
    for n in raros:
        (o / n).write_text("x,y\n1,2\n", encoding="utf-8")
    (o / "d..ir").mkdir()
    (o / "d..ir" / "z.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    m = convertir_carpeta(o, d, procesos=2)
    assert len(m["archivos"]) == len(raros) + 1
    raiz = d.resolve()
    mds = [e["md"] for e in m["archivos"].values()]
    assert all(mds) and len(set(mds)) == len(mds)
    for md in mds:
        p = (d / md).resolve()
        assert p.is_relative_to(raiz) and p.is_file()
        assert all(len(c.encode()) <= 255 and ".." not in c.split("/") for c in md.split("/"))
        assert all(c.isprintable() and "\\" not in c for c in md)
    assert (d / "Ñandú Éxito.csv.md").exists()
    assert {p.name for p in d.rglob("*.md")} <= {Path(x).name for x in mds}


@requiere_enlaces
def test_omite_ocultos_bloqueos_y_enlaces(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    (o / ".git").mkdir()
    (o / ".git" / "c.csv").write_text("a\n1\n", encoding="utf-8")
    (o / ".h.csv").write_text("a\n1\n", encoding="utf-8")
    (o / "~$lock.csv").write_text("a\n1\n", encoding="utf-8")
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "s.csv").write_text("a\n1\n", encoding="utf-8")
    (o / "enlace.csv").symlink_to(fuera / "s.csv")
    (o / "enlace_dir").symlink_to(fuera, target_is_directory=True)
    m = convertir_carpeta(o, d, procesos=2)
    assert set(m["archivos"]) == {"a.csv", "sub/b.html", "enlace.csv", "enlace_dir"}
    for k in ("enlace.csv", "enlace_dir"):
        assert m["archivos"][k] == {
            "sha256": "", "estado": "no_soportado", "avisos": ["enlace_simbolico"], "md": None,
            "metadatos": None,
        }
    assert not (d / "enlace_dir").exists()


def test_estados_no_ok_sin_md_y_grandes_se_reevaluan(tmp_path):
    o, d = tmp_path / "origen", tmp_path / "destino"
    o.mkdir()
    (o / "raro.bin").write_bytes(b"\x00\x01\x02" * 10)
    (o / "grande.csv").write_text("a,b\n" + "1,2\n" * 100, encoding="utf-8")
    lim = Limites(archivo_bytes=100)
    m = convertir_carpeta(o, d, limites=lim, procesos=2)
    assert m["archivos"]["raro.bin"]["estado"] == "no_soportado"
    assert m["archivos"]["raro.bin"]["md"] is None
    g = m["archivos"]["grande.csv"]
    assert g["estado"] == "rechazado" and g["sha256"] == "" and g["md"] is None
    assert [p.name for p in d.iterdir()] == ["manifiesto.json"]
    # al subir el tope, el archivo antes rechazado se convierte
    m2 = convertir_carpeta(o, d, procesos=2)
    assert m2["archivos"]["grande.csv"]["estado"] == "ok"


def test_archivo_eliminado_borra_su_md_y_nada_mas(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    ajeno = d / "mio.txt"
    ajeno.write_text("no tocar", encoding="utf-8")
    (o / "a.csv").unlink()
    m = convertir_carpeta(o, d, procesos=2)
    assert "a.csv" not in m["archivos"]
    assert not (d / "a.csv.md").exists()
    assert (d / "sub" / "b.html.md").exists() and ajeno.exists()


def test_manifiesto_previo_malicioso_no_borra_fuera(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    convertir_carpeta(o, d, procesos=2)
    victima = tmp_path / "victima.md"
    victima.write_text("x", encoding="utf-8")
    man = json.loads((d / "manifiesto.json").read_text(encoding="utf-8"))
    man["archivos"]["fantasma.csv"] = {
        "sha256": "a", "estado": "ok", "avisos": [], "md": "../victima.md"}
    (d / "manifiesto.json").write_text(json.dumps(man), encoding="utf-8")
    convertir_carpeta(o, d, procesos=2)
    assert victima.exists()


def test_manifiesto_corrupto_se_ignora(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    d.mkdir()
    (d / "manifiesto.json").write_text("{no es json", encoding="utf-8")
    m = convertir_carpeta(o, d, procesos=2)
    assert m["archivos"]["a.csv"]["estado"] == "ok"


def test_origen_dentro_de_destino_rechazado_y_nada_se_escribe(tmp_path):
    d = tmp_path / "x"
    o = d / "in"
    o.mkdir(parents=True)
    (o / "b.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (o / "real.md").write_text("mio", encoding="utf-8")
    antes = _huella(o)
    with pytest.raises(ValueError):
        convertir_carpeta(o, d)
    assert _huella(o) == antes and not (d / "manifiesto.json").exists()


@requiere_enlaces
def test_nunca_escribe_ni_borra_dentro_de_origen_via_enlace(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    d.mkdir()
    (d / "via").symlink_to(o, target_is_directory=True)
    (o / "real.md").write_text("mio", encoding="utf-8")
    man = {"version": __version__, "archivos": {"f.csv": {
        "sha256": "a", "estado": "ok", "avisos": [], "md": "via/real.md"}}}
    (d / "manifiesto.json").write_text(json.dumps(man), encoding="utf-8")
    convertir_carpeta(o, d, procesos=2)  # no borra origen/real.md
    assert (o / "real.md").read_text(encoding="utf-8") == "mio"
    # y un archivo cuyo .md caeria dentro de origen via enlace no se escribe alli
    (o / "via").mkdir()
    (o / "via" / "n.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    antes = {p.name for p in o.rglob("*")}
    m = convertir_carpeta(o, d, procesos=2)
    assert {p.name for p in o.rglob("*")} == antes
    assert m["archivos"]["via/n.csv"]["md"] is None


@nombres_bytes_libres
def test_nombre_no_utf8_no_aborta_y_es_idempotente(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    with open(os.path.join(os.fsencode(o), b"caf\xe9.csv"), "wb") as f:
        f.write(b"x,y\n1,2\n")
    m = convertir_carpeta(o, d, procesos=2)
    claves = [k for k in m["archivos"] if k.startswith("caf")]
    assert len(claves) == 1
    claves[0].encode("utf-8")  # no lanza
    _viejo(d)
    antes = (d / "manifiesto.json").read_bytes()
    assert convertir_carpeta(o, d, procesos=2) == m
    assert (d / "manifiesto.json").read_bytes() == antes
    assert all(p.stat().st_mtime_ns == 10**9 for p in d.rglob("*.md"))


def test_carpeta_llamada_manifiesto_json_en_origen(tmp_path):
    o, d = tmp_path / "origen", tmp_path / "destino"
    (o / "manifiesto.json").mkdir(parents=True)
    (o / "manifiesto.json" / "z.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    m = convertir_carpeta(o, d, procesos=2)
    assert m["archivos"]["manifiesto.json/z.csv"]["estado"] == "ok"
    assert (d / "manifiesto.json").is_file()


def test_archivo_y_carpeta_con_nombre_de_salida_igual(tmp_path):
    o, d = tmp_path / "origen", tmp_path / "destino"
    (o / "a.csv.md").mkdir(parents=True)
    (o / "a.csv.md" / "q.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (o / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    m = convertir_carpeta(o, d, procesos=2)
    assert {k: e["estado"] for k, e in m["archivos"].items()} == {
        "a.csv": "ok", "a.csv.md/q.csv": "ok"}
    mds = [e["md"] for e in m["archivos"].values()]
    assert all((d / x).is_file() for x in mds)
    _viejo(d)
    assert convertir_carpeta(o, d, procesos=2) == m
    assert all(p.stat().st_mtime_ns == 10**9 for p in d.rglob("*.md"))


def test_destino_ocupado_por_directorio_no_aborta(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    (d / "a.csv.md").mkdir(parents=True)
    m = convertir_carpeta(o, d, procesos=2)
    assert m["archivos"]["a.csv"]["md"] is None
    assert m["archivos"]["sub/b.html"]["estado"] == "ok"


@requiere_enlaces
def test_leer_archivo_no_sigue_enlaces(tmp_path):
    from docintake.carpeta import _leer_archivo

    real = tmp_path / "real.csv"
    real.write_bytes(b"x,y\n1,2\n")  # bytes: write_text traduciria a CRLF en Windows
    enlace = tmp_path / "e.csv"
    enlace.symlink_to(real)
    assert _leer_archivo(str(real), Limites()) == (b"x,y\n1,2\n", None)
    assert _leer_archivo(str(enlace), Limites()) == (None, "enlace_simbolico")
    assert _leer_archivo(str(tmp_path), Limites())[1] == "no_regular"
    assert _leer_archivo(str(real), Limites(archivo_bytes=3)) == (None, "archivo_grande")


@requiere_enlaces
def test_archivo_cambiado_por_enlace_tras_listar(tmp_path, monkeypatch):
    from docintake import carpeta

    o, d = tmp_path / "origen", tmp_path / "destino"
    o.mkdir()
    fuera = tmp_path / "secreto.csv"
    fuera.write_text("x,y\n1,2\n", encoding="utf-8")
    (o / "s.csv").symlink_to(fuera)
    monkeypatch.setattr(carpeta, "_listar", lambda origen, excluir=frozenset(): (["s.csv"], [], []))
    m = carpeta.convertir_carpeta(o, d, procesos=2)
    assert m["archivos"]["s.csv"] == {
        "sha256": "", "estado": "no_soportado", "avisos": ["enlace_simbolico"], "md": None,
        "metadatos": None,
    }
    assert not list(d.glob("*.md"))


def test_leer_archivo_directorio_es_no_regular(tmp_path):
    from docintake.carpeta import _leer_archivo

    assert _leer_archivo(str(tmp_path), Limites()) == (None, "no_regular")
    assert _leer_archivo(str(tmp_path / "no_existe"), Limites()) == (None, "no_legible")


def test_archivo_reemplazado_entre_lstat_y_open(tmp_path, monkeypatch):
    """Otro archivo regular ocupa la ruta tras el lstat: el fd no es el archivo que se vio."""
    from docintake import carpeta

    ruta, otro = tmp_path / "a.csv", tmp_path / "otro.csv"
    ruta.write_text("x,y\n1,2\n", encoding="utf-8")
    otro.write_text("x,y\nOTRO,2\n", encoding="utf-8")
    abrir = os.open

    def cambiar_y_abrir(p, *args, **kwargs):
        if os.fspath(p) == str(ruta) and otro.exists():
            os.replace(otro, ruta)
        return abrir(p, *args, **kwargs)

    monkeypatch.setattr(carpeta.os, "open", cambiar_y_abrir)
    assert carpeta._leer_archivo(str(ruta), Limites()) == (None, "enlace_simbolico")
    monkeypatch.undo()
    assert ruta.read_text(encoding="utf-8") == "x,y\nOTRO,2\n"  # el cambio si ocurrio


class _St:
    def __init__(self, modo: int, etiqueta: int) -> None:
        self.st_mode = modo
        self.st_reparse_tag = etiqueta


def test_es_enlace_por_etiqueta_reparse():
    from docintake.carpeta import _es_enlace

    assert _es_enlace(_St(stat.S_IFDIR, 0xA0000003))  # junction (IO_REPARSE_TAG_MOUNT_POINT)
    assert _es_enlace(_St(stat.S_IFREG, 0xA000000C))  # symlink de Windows
    assert not _es_enlace(_St(stat.S_IFREG, 0x9000001A))  # placeholder de OneDrive: es un archivo
    assert not _es_enlace(_St(stat.S_IFREG, 0x80000013))  # deduplicado: es un archivo
    assert not _es_enlace(_St(stat.S_IFREG, 0))
    assert not _es_enlace(_St(stat.S_IFDIR, 0))
    assert _es_enlace(_St(stat.S_IFLNK, 0))


solo_windows = pytest.mark.skipif(os.name != "nt", reason="junctions solo en Windows")


def _junction(destino: Path, enlace: Path) -> None:
    import _winapi  # sin privilegios: crear una junction no requiere administrador

    _winapi.CreateJunction(str(destino), str(enlace))


@solo_windows
def test_no_entra_en_junction(tmp_path):
    o, d, fuera = tmp_path / "origen", tmp_path / "destino", tmp_path / "fuera"
    o.mkdir()
    fuera.mkdir()
    (fuera / "secreto.csv").write_text("x,y\nSECRETO,2\n", encoding="utf-8")
    (o / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    _junction(fuera, o / "j")
    try:
        m = convertir_carpeta(o, d, procesos=1)
        assert m["archivos"]["j"] == {
            "sha256": "", "estado": "no_soportado", "avisos": ["enlace_simbolico"], "md": None,
            "metadatos": None,
        }  # fmt: skip
        assert m["archivos"]["a.csv"]["estado"] == "ok"
        assert not any(k.startswith("j/") for k in m["archivos"])
        assert not (d / "j").exists()
        assert all("SECRETO" not in p.read_text(encoding="utf-8") for p in d.rglob("*.md"))
    finally:
        os.rmdir(o / "j")  # quita la junction, no su destino
    assert (fuera / "secreto.csv").is_file()


@solo_windows
def test_junction_creada_tras_listar(tmp_path, monkeypatch):
    """Subdirectorio real al listar el padre, junction al descender: el lstat previo lo corta."""
    from docintake import carpeta

    o, fuera = tmp_path / "origen", tmp_path / "fuera"
    (o / "sub").mkdir(parents=True)
    fuera.mkdir()
    (fuera / "secreto.csv").write_text("x,y\nSECRETO,2\n", encoding="utf-8")
    (o / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    listar = os.scandir
    cambiado: list[bool] = []

    def scandir_y_cambiar(p):
        it = listar(p)
        if os.fspath(p) != str(o) or cambiado:
            return it
        with it:
            entradas = list(it)  # cada DirEntry ya guarda su lstat: "sub" sigue siendo directorio
        (o / "sub").rmdir()
        _junction(fuera, o / "sub")
        cambiado.append(True)
        return contextlib.nullcontext(entradas)

    monkeypatch.setattr(carpeta.os, "scandir", scandir_y_cambiar)
    try:
        archivos, enlaces, ilegibles = carpeta._listar(o)
    finally:
        monkeypatch.undo()
        if cambiado:
            os.rmdir(o / "sub")
    assert cambiado
    assert (archivos, enlaces, ilegibles) == (["a.csv"], ["sub"], [])


def test_escritura_fallida_se_reintenta(tmp_path):
    o, d = _origen(tmp_path), tmp_path / "destino"
    (d / "a.csv.md").mkdir(parents=True)
    m1 = convertir_carpeta(o, d, procesos=2)
    assert "escritura_fallida" in m1["archivos"]["a.csv"]["avisos"]
    (d / "a.csv.md").rmdir()
    m2 = convertir_carpeta(o, d, procesos=2)
    assert m2["archivos"]["a.csv"]["estado"] == "ok" and m2["archivos"]["a.csv"]["md"] == "a.csv.md"
    assert (d / "a.csv.md").is_file()


def test_limites_previos_corruptos_se_tratan_como_cambio(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    convertir_carpeta(o, d)
    p = d / "manifiesto.json"
    m = json.loads(p.read_text(encoding="utf-8"))
    m["limites"] = "basura"
    p.write_text(json.dumps(m), encoding="utf-8")
    m2 = convertir_carpeta(o, d)
    assert m2["archivos"]["a.csv"]["estado"] == "ok"
    assert isinstance(m2["limites"], dict)


def test_manifiesto_lleva_metadatos(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    m = convertir_carpeta(o, d, metadatos="basicos")
    assert m["metadatos"] == "basicos"
    for e in m["archivos"].values():
        assert "metadatos" in e


def test_cambiar_modo_reconvierte(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    convertir_carpeta(o, d, metadatos="basicos")
    _viejo(d)
    mt = {p: p.stat().st_mtime_ns for p in d.rglob("*.md")}
    m2 = convertir_carpeta(o, d, metadatos="completos")
    assert m2["metadatos"] == "completos"
    assert {p: p.stat().st_mtime_ns for p in d.rglob("*.md")} != mt


def test_modo_invalido_no_toca_nada(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        convertir_carpeta(o, d, metadatos="todo")
    assert not d.exists()


def test_segunda_corrida_mismo_modo_reutiliza_no_reescribe(tmp_path):
    o, d = tmp_path / "o", tmp_path / "d"
    o.mkdir()
    (o / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    m1 = convertir_carpeta(o, d, metadatos="basicos")
    _viejo(d)
    antes = (d / "manifiesto.json").read_bytes()
    mt = {p: p.stat().st_mtime_ns for p in d.rglob("*.md")}
    m2 = convertir_carpeta(o, d, metadatos="basicos")
    assert m2 == m1
    assert (d / "manifiesto.json").read_bytes() == antes
    assert {p: p.stat().st_mtime_ns for p in d.rglob("*.md")} == mt


@pytest.mark.parametrize("aviso, esperado", [
    ("ocr_imagenes_incompleto", "ok"),
    ("ocr_no_disponible", "parcial"),
])
def test_reintento_en_carpeta(tmp_path, aviso, esperado):
    o, d = _origen(tmp_path), tmp_path / "destino"
    m = convertir_carpeta(o, d)
    m["archivos"]["a.csv"].update(estado="parcial", avisos=[aviso])
    (d / "manifiesto.json").write_text(json.dumps(m), encoding="utf-8")
    assert convertir_carpeta(o, d)["archivos"]["a.csv"]["estado"] == esperado


def test_reintentar_adjunto(tmp_path):
    from docintake.carpeta import _resultado_final

    (tmp_path / "a.md").write_text("texto")
    e = {"estado": "parcial", "avisos": ["adjunto:1:ocr_imagenes_incompleto"], "md": "a.md"}
    assert not _resultado_final(e, "a.md", tmp_path, tmp_path / "in")


def test_progreso(tmp_path):
    vistos = []
    convertir_carpeta(
        _origen(tmp_path), tmp_path / "d", progreso=lambda h, t: vistos.append((h, t))
    )
    assert vistos == [(0, 2), (1, 2), (2, 2)]


def test_progreso_cuenta_reutilizados(tmp_path):
    o, d, vistos = _origen(tmp_path), tmp_path / "d", []
    convertir_carpeta(o, d)
    convertir_carpeta(o, d, progreso=lambda h, t: vistos.append((h, t)))
    assert vistos == [(0, 2), (1, 2), (2, 2)]


def test_progreso_carpeta_vacia(tmp_path):
    o = tmp_path / "o"
    o.mkdir()
    vistos = []
    convertir_carpeta(o, tmp_path / "d", progreso=lambda h, t: vistos.append((h, t)))
    assert vistos == []


def test_progreso_no_invocable(tmp_path):
    o = _origen(tmp_path)
    d = tmp_path / "d"
    with pytest.raises(TypeError):
        convertir_carpeta(o, d, progreso=3)
    assert not d.exists()


def test_progreso_que_lanza_cancela(tmp_path):
    def parar(h, t):
        if h == 1:
            raise RuntimeError("cancelado")

    with pytest.raises(RuntimeError, match="cancelado"):
        convertir_carpeta(_origen(tmp_path), tmp_path / "d", progreso=parar)
    assert not (tmp_path / "d" / "manifiesto.json").exists()


@pytest.mark.parametrize("servidor", [True, False])
def test_workers_ignoran_ctrl_c_solo_en_el_servidor(tmp_path, monkeypatch, servidor):
    """En el servidor MCP solo el proceso principal decide la salida por Ctrl+C: un worker que
    muriera por SIGINT romperia el pool y la corrida anotaria fallos falsos. En la CLI, no."""
    import multiprocessing
    import signal
    from concurrent.futures import ProcessPoolExecutor

    from docintake import _temporales, carpeta
    from docintake.aislamiento import ejecutar_aislado

    usados: list[dict] = []

    def espia(*args, **kwargs):
        usados.append(kwargs)
        return ProcessPoolExecutor(*args, **kwargs)

    monkeypatch.setattr(carpeta, "ProcessPoolExecutor", espia)
    monkeypatch.setattr(_temporales, "servidor", servidor, raising=False)
    # Si pytest arranco con SIGINT ignorado, los procesos que lance lo heredarian: se fija el
    # manejador normal mientras dura la prueba.
    guardado = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        convertir_carpeta(_origen(tmp_path), tmp_path / "d", procesos=1)
        assert len(usados) == 1
        # Un pool nuevo con el mismo arranque que el de la corrida, para leer el manejador del
        # worker.
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn"),
            initializer=usados[0]["initializer"], initargs=usados[0]["initargs"],
        ) as pool:
            manejador = pool.submit(signal.getsignal, signal.SIGINT).result(timeout=60)
            # El hijo aislado que lanza el worker para convertir.
            del_hijo = pool.submit(
                ejecutar_aislado, signal.getsignal, signal.SIGINT, segundos=60, memoria_bytes=None,
            ).result(timeout=120)
    finally:
        signal.signal(signal.SIGINT, guardado)
    assert (manejador == signal.SIG_IGN) is servidor
    assert (del_hijo == signal.SIG_IGN) is servidor
