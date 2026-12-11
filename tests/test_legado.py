"""`.doc`, `.xls` y `.ppt` (contenedor OLE) a traves de LibreOffice, con un `soffice` falso y, si esta
instalado, con el real."""

import io
import json
import subprocess

import pytest
from procesos import esperar_muertos
from soffice_falso import instalar_soffice

from docintake import Limites, convertir
from docintake.formatos.legado import buscar_soffice

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504


def _docx(texto: str) -> bytes:
    from docx import Document

    d = Document()
    d.add_paragraph(texto)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_doc_con_soffice(tmp_path, monkeypatch):
    instalar_soffice(tmp_path, monkeypatch, _docx("texto del documento antiguo"))
    r = convertir(OLE, "viejo.doc")
    assert r.estado == "ok", r.avisos
    assert "texto del documento antiguo" in r.markdown
    assert "convertido_con_libreoffice" in r.avisos


def test_sin_soffice(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    r = convertir(OLE, "viejo.doc")
    assert r.estado == "no_soportado" and "requiere_libreoffice" in r.avisos


def test_ole_extension_desconocida(tmp_path, monkeypatch):
    registro = tmp_path / "argv.json"
    instalar_soffice(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_REGISTRO", str(registro))
    r = convertir(OLE, "correo.msg")
    assert r.estado == "no_soportado" and "ole_no_reconocido" in r.avisos
    assert not registro.exists()


def test_soffice_argumentos(tmp_path, monkeypatch):
    registro = tmp_path / "argv.json"
    instalar_soffice(tmp_path, monkeypatch, _docx("x"))
    monkeypatch.setenv("FALSO_REGISTRO", str(registro))
    convertir(OLE, "-Informe con tildes ñ.doc")
    args = json.loads(registro.read_text(encoding="utf-8"))
    assert "--headless" in args
    assert args[args.index("--convert-to") + 1] == "docx"
    assert any(a.startswith("-env:UserInstallation=file:") for a in args)
    assert args[-1].endswith("entrada.doc")
    assert not any("Informe" in a for a in args)


def test_soffice_lento_se_corta(tmp_path, monkeypatch):
    pids = tmp_path / "pids.txt"
    instalar_soffice(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_DORMIR", "1")
    monkeypatch.setenv("FALSO_PIDS", str(pids))
    r = convertir(OLE, "viejo.doc", limites=Limites(segundos=8))
    assert r.estado == "rechazado" and "tiempo" in r.avisos
    assert pids.exists(), "el soffice falso no llego a arrancar"
    vivos = [int(p) for p in pids.read_text(encoding="utf-8").split()]
    assert esperar_muertos(vivos) == [], "quedaron procesos vivos"


@pytest.mark.skipif(buscar_soffice() is None, reason="LibreOffice no esta instalado")
def test_doc_real(tmp_path):
    origen = tmp_path / "nuevo.docx"
    origen.write_bytes(_docx("contenido real convertido por LibreOffice"))
    perfil = (tmp_path / "perfil").as_uri()
    subprocess.run(
        [buscar_soffice(), "--headless", "--norestore", f"-env:UserInstallation={perfil}",
         "--convert-to", "doc", "--outdir", str(tmp_path), str(origen)],
        capture_output=True, timeout=180, check=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    r = convertir(tmp_path / "nuevo.doc", "nuevo.doc")
    assert r.estado in ("ok", "parcial"), r.avisos
    assert "contenido real convertido por LibreOffice" in r.markdown
