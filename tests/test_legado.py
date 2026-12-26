"""`.doc`, `.xls` y `.ppt` (contenedor OLE) a traves de LibreOffice, con un `soffice` falso y, si
esta instalado, con el real."""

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


def _seguridad(xcu) -> dict[str, str]:
    import xml.etree.ElementTree as ET

    oor = "{http://openoffice.org/2001/registry}"
    datos = {}
    for item in ET.parse(xcu).getroot():
        if item.get(f"{oor}path") == "/org.openoffice.Office.Common/Security/Scripting":
            for prop in item:
                datos[prop.get(f"{oor}name")] = prop.find("value").text
    return datos


ESPERADO = {
    "DisableActiveContent": "true",
    "BlockUntrustedRefererLinks": "true",
    "DisableMacrosExecution": "true",
    "MacroSecurityLevel": "3",
}


def test_soffice_arranca_con_perfil_seguro(tmp_path, monkeypatch):
    copia = tmp_path / "perfil.xcu"
    instalar_soffice(tmp_path, monkeypatch, _docx("x"))
    monkeypatch.setenv("FALSO_PERFIL", str(copia))
    convertir(OLE, "viejo.doc")
    assert _seguridad(copia) == ESPERADO


def _sin_soffice_en_sistema(tmp_path, monkeypatch, path: str):
    vacia = tmp_path / "vacia"
    vacia.mkdir(exist_ok=True)
    monkeypatch.delenv("DOCINTAKE_SOFFICE", raising=False)
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("ProgramFiles", str(vacia))
    monkeypatch.setenv("ProgramFiles(x86)", str(vacia))


def _binario(carpeta, nombre="soffice"):
    import os

    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / (nombre + (".exe" if os.name == "nt" else ""))
    ruta.write_text("", encoding="utf-8")
    ruta.chmod(0o755)
    return ruta


def test_soffice_del_directorio_actual_no_cuenta(tmp_path, monkeypatch):
    actual = tmp_path / "descargas"
    _binario(actual)
    (actual / "soffice.bat").write_text("", encoding="utf-8")
    (actual / "soffice.cmd").write_text("", encoding="utf-8")
    _sin_soffice_en_sistema(
        tmp_path, monkeypatch, str(tmp_path / "vacia") + __import__("os").pathsep + ".")
    monkeypatch.chdir(actual)
    assert buscar_soffice() is None


def test_soffice_en_path(tmp_path, monkeypatch):
    ruta = _binario(tmp_path / "bin")
    _sin_soffice_en_sistema(tmp_path, monkeypatch, str(tmp_path / "bin"))
    assert buscar_soffice() == str(ruta)


@pytest.mark.parametrize(("nombre", "formato"), [("plantilla.dot", "docx"), ("libro.xlt", "xlsx"),
                                                 ("show.pps", "pptx"),
                                                 ("modelo.pot", "pptx")])  # fmt: skip
def test_variantes_ole(tmp_path, monkeypatch, nombre, formato):
    registro = tmp_path / "argv.json"
    instalar_soffice(tmp_path, monkeypatch)
    monkeypatch.setenv("FALSO_REGISTRO", str(registro))
    r = convertir(OLE, nombre)
    assert "ole_no_reconocido" not in r.avisos
    args = json.loads(registro.read_text(encoding="utf-8"))
    assert args[args.index("--convert-to") + 1] == formato


def test_carpeta_reintenta_tras_instalar_libreoffice(tmp_path, monkeypatch):
    from docintake import convertir_carpeta

    origen, destino = tmp_path / "origen", tmp_path / "destino"
    origen.mkdir()
    (origen / "viejo.doc").write_bytes(OLE)
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    m = convertir_carpeta(origen, destino, procesos=1)
    assert m["archivos"]["viejo.doc"]["avisos"] == ["requiere_libreoffice"]
    instalar_soffice(tmp_path, monkeypatch, _docx("ahora con LibreOffice"))
    m = convertir_carpeta(origen, destino, procesos=1)
    assert m["archivos"]["viejo.doc"]["estado"] == "ok", m["archivos"]["viejo.doc"]
    assert "convertido_con_libreoffice" in m["archivos"]["viejo.doc"]["avisos"]


@pytest.mark.skipif(buscar_soffice() is None, reason="LibreOffice no esta instalado")
def test_doc_real(tmp_path):
    origen = tmp_path / "nuevo.docx"
    origen.write_bytes(_docx("contenido real convertido por LibreOffice"))
    from docintake.formatos.legado import perfil_seguro

    perfil_seguro(tmp_path / "perfil")
    perfil = (tmp_path / "perfil").as_uri()
    subprocess.run(
        [buscar_soffice(), "--headless", "--norestore", f"-env:UserInstallation={perfil}",
         "--convert-to", "doc", "--outdir", str(tmp_path), str(origen)],
        capture_output=True, timeout=180, check=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    r = convertir(tmp_path / "nuevo.doc", "nuevo.doc")
    assert r.estado in ("ok", "parcial"), r.avisos
    assert "contenido real convertido por LibreOffice" in r.markdown
    # LibreOffice reescribe el perfil al salir: si acepto la configuracion, sigue ahi.
    assert _seguridad(tmp_path / "perfil" / "user" / "registrymodifications.xcu") == ESPERADO


def test_soffice_relativo_se_ignora(monkeypatch):
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "soffice")
    assert buscar_soffice() is None


def test_dos_adjuntos_doc_no_comparten_salida(tmp_path, monkeypatch):
    # Un segundo .doc que LibreOffice no convierte no hereda la salida del primero.
    from email.message import EmailMessage

    instalar_soffice(tmp_path, monkeypatch, _docx("CONTENIDO DEL PRIMERO"))
    monkeypatch.setenv("FALSO_SOLO_SI", "BUENO")
    m = EmailMessage()
    m["From"] = "a@ejemplo.cl"
    m["Subject"] = "s"
    m.set_content("hola")
    m.add_attachment(OLE + b"BUENO", maintype="application", subtype="msword", filename="uno.doc")
    m.add_attachment(OLE + b"MALO", maintype="application", subtype="msword", filename="dos.doc")
    r = convertir(m.as_bytes(), "c.eml")
    assert r.markdown.count("CONTENIDO DEL PRIMERO") == 1
    assert "adjunto_no_soportado:2" in r.avisos
