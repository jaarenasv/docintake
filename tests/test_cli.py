"""CLI `python -m docintake doctor`, ejecutada como subproceso con los binarios falsos como unico PATH
(los reales de la maquina no se ven)."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conversores_prueba as cp
from docintake import __version__, diagnosticar_ocr, registro, trocear
from docintake.__main__ import _descarga_windows, _texto, main
from ocr_falso import GS_REAL_EN_PROGRAM_FILES, aislar, instalar_falsos, quitar, quitar_ghostscript


@pytest.fixture
def bin_falso(tmp_path, monkeypatch):
    d = instalar_falsos(tmp_path, monkeypatch)
    aislar(d, tmp_path, monkeypatch)
    return d


def _correr(*args):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "docintake", *args],
        capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=120,
    )  # fmt: skip


def test_doctor_ok_sale_0(bin_falso, monkeypatch):
    monkeypatch.setenv("DOCINTAKE_7Z", "")
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    r = _correr("doctor")
    assert r.returncode == 0, r.stderr
    lineas = [ln for ln in r.stdout.splitlines() if ln.startswith("[ok]")]
    assert len(lineas) == 6
    for nombre in ("tesseract", "spa", "eng", "osd", "ocrmypdf", "ghostscript"):
        assert any(nombre in ln for ln in lineas), nombre
    assert "[missing]" not in r.stdout


@pytest.mark.skipif(GS_REAL_EN_PROGRAM_FILES, reason="el subproceso ve el Ghostscript real de ProgramFiles")
def test_doctor_falta_sale_1_y_muestra_comando(bin_falso):
    quitar_ghostscript(bin_falso)
    r = _correr("doctor")
    assert r.returncode == 1, r.stderr
    assert any(ln.startswith("[missing]") and "ghostscript" in ln for ln in r.stdout.splitlines())
    assert "To install:" in r.stdout
    assert ("apt-get install" in r.stdout) or ("brew install" in r.stdout) or ("instalar-ocr.ps1" in r.stdout)


def test_doctor_osd_opcional_sale_2(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    r = _correr("doctor")
    assert r.returncode == 2, r.stderr
    assert any(ln.startswith("[optional]") and "osd" in ln for ln in r.stdout.splitlines())


def test_doctor_json(bin_falso, monkeypatch):
    monkeypatch.setenv("FALSO_IDIOMAS", "eng,spa")
    r = _correr("doctor", "--json")
    j = json.loads(r.stdout)
    assert j["codigo"] == r.returncode == 2
    assert [c["nombre"] for c in j["componentes"]][0] == "tesseract"
    assert [c["nombre"] for c in j["componentes"]][-2:] == ["libreoffice", "7zip"]


def test_sin_subcomando_sale_64(bin_falso):
    r = _correr()
    assert r.returncode == 64
    assert "usage" in r.stderr.lower() and r.stdout == ""


def test_subcomando_desconocido_sale_64(bin_falso):
    r = _correr("nada")
    assert r.returncode == 64
    assert "usage" in r.stderr.lower()


def test_texto_windows_script_una_sola_vez(bin_falso):
    quitar(bin_falso, "tesseract")
    quitar(bin_falso, "ocrmypdf")
    quitar_ghostscript(bin_falso)
    texto = _texto(diagnosticar_ocr(sistema="windows"))
    # Una vez la URL del script de esta version, una vez su ejecucion y una vez el clon.
    url = f"https://raw.githubusercontent.com/jaarenasv/docintake/v{__version__}/scripts/instalar-ocr.ps1"
    assert texto.count(url) == 1
    assert texto.count(r"-File .\instalar-ocr.ps1") == 1
    assert texto.count(r"-File scripts\instalar-ocr.ps1") == 1
    assert texto.count("instalar-ocr.ps1") == 4  # URL, -OutFile, ejecucion y clon
    assert "Tls12" in texto and "-UseBasicParsing" in texto
    assert "Or manually:" in texto
    assert texto.count("winget install UB-Mannheim.TesseractOCR") == 1
    assert "pip install --user ocrmypdf" in texto
    assert "https://ghostscript.com/releases/gsdnld.html" in texto
    assert "(or manually" not in texto


def test_descarga_windows_igual_al_readme():
    # Lo que muestra doctor es lo mismo que dice el README (ambos idiomas tienen el mismo bloque).
    raiz = Path(__file__).resolve().parent.parent
    readme = (raiz / "README.md").read_text(encoding="utf-8")
    assert "\n".join(_descarga_windows()) + "\n" in readme


def test_doctor_windows_muestra_url_de_la_version(bin_falso):
    quitar(bin_falso, "tesseract")  # tesseract solo se busca en el PATH (no en ProgramFiles)
    r = _correr("doctor")
    url = f"/jaarenasv/docintake/v{__version__}/scripts/instalar-ocr.ps1"
    if os.name == "nt":
        assert r.stdout.count(url) == 1
    else:
        assert url not in r.stdout


def test_texto_linux_comandos_unicos(bin_falso):
    quitar(bin_falso, "tesseract")
    quitar(bin_falso, "ocrmypdf")
    texto = _texto(diagnosticar_ocr(sistema="linux"))
    assert texto.count("apt-get install") == 1
    assert "Or manually" not in texto


def test_doctor_herramientas_no_cambian_codigo(bin_falso, monkeypatch):
    monkeypatch.setenv("DOCINTAKE_7Z", "")
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    r = _correr("doctor")
    assert r.returncode == 0
    assert any(ln.startswith("[optional]") and "7zip" in ln for ln in r.stdout.splitlines())
    assert any(ln.startswith("[optional]") and "libreoffice" in ln for ln in r.stdout.splitlines())


# --- convertir ---------------------------------------------------------------------------------

HTML = "<html><body><p>hola mundo</p></body></html>"


def test_cli_convertir_archivo(tmp_path):
    entrada = tmp_path / "a.html"
    entrada.write_text(HTML, encoding="utf-8")
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"))
    assert r.returncode == 0, r.stderr
    assert "hola mundo" in (tmp_path / "out" / "a.html.md").read_text(encoding="utf-8")
    assert r.stdout.split()[:2] == ["ok", "a.html"]


def test_cli_convertir_carpeta(tmp_path):
    origen = tmp_path / "origen"
    origen.mkdir()
    (origen / "a.html").write_text(HTML, encoding="utf-8")
    (origen / "b.bin").write_bytes(b"\x00\x01basura")
    r = _correr("convertir", str(origen), "--salida", str(tmp_path / "out"))
    assert r.returncode == 1, r.stderr
    assert (tmp_path / "out" / "manifiesto.json").is_file()
    lineas = r.stdout.strip().splitlines()
    assert len(lineas) == 2
    assert any(linea.startswith("no_soportado") and "b.bin" in linea for linea in lineas)


def test_cli_muestra_avisos(tmp_path):
    from test_office import _docx_con_imagen

    entrada = tmp_path / "a.docx"
    entrada.write_bytes(_docx_con_imagen("Texto del informe de obra con suficientes letras"))
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("parcial") and "imagenes_no_extraidas:1" in r.stdout


def test_cli_json(tmp_path):
    entrada = tmp_path / "a.html"
    entrada.write_text(HTML, encoding="utf-8")
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"), "--json")
    j = json.loads(r.stdout)
    assert j["estado"] == "ok" and "avisos" in j and "markdown" not in j


def test_cli_salida_dentro_de_entrada(tmp_path):
    origen = tmp_path / "origen"
    origen.mkdir()
    r = _correr("convertir", str(origen), "--salida", str(origen / "sub"))
    assert r.returncode == 64 and "usage" not in r.stdout


def test_cli_entrada_inexistente(tmp_path):
    r = _correr("convertir", str(tmp_path / "no-existe.pdf"), "--salida", str(tmp_path / "out"))
    assert r.returncode == 64


def test_cli_consola_no_utf8(tmp_path):
    origen = tmp_path / "origen"
    origen.mkdir()
    (origen / "报告.html").write_text(HTML, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    r = subprocess.run(
        [sys.executable, "-m", "docintake", "convertir", str(origen), "--salida", str(tmp_path / "out")],
        capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=120,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert b"Traceback" not in r.stderr


def test_cli_borra_md_viejo_si_falla(tmp_path):
    entrada = tmp_path / "a.html"
    entrada.write_text(HTML, encoding="utf-8")
    assert _correr("convertir", str(entrada), "--salida", str(tmp_path / "out")).returncode == 0
    assert (tmp_path / "out" / "a.html.md").is_file()
    entrada.write_bytes(b"")
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"))
    assert r.returncode == 1
    assert not (tmp_path / "out" / "a.html.md").exists()


def test_cli_salida_ocupada_sin_traceback(tmp_path):
    entrada = tmp_path / "a.html"
    entrada.write_text(HTML, encoding="utf-8")
    (tmp_path / "out" / "a.html.md").mkdir(parents=True)
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"))
    assert r.returncode == 64 and "Traceback" not in r.stderr
    assert not list((tmp_path / "out").glob(".*.tmp"))


def test_linea_escapa_controles():
    from docintake.__main__ import _linea

    linea = _linea("ok", "a\x1b[31m\udc80.html", ["x"])
    assert "\x1b" not in linea and "\udc80" not in linea
    assert linea.startswith("ok") and "a\\x1b[31m\\udc80.html" in linea


def test_cli_metadatos_completos_en_json(tmp_path, capsys):
    guardado = registro.estado()
    try:
        registro.registrar("meta_prueba", cp.meta_prueba, extensiones=[".mp1"])
        entrada = tmp_path / "a.mp1"
        entrada.write_text("x", encoding="utf-8")
        codigo = main(["convertir", str(entrada), "--salida", str(tmp_path / "out"),
                       "--json", "--metadatos", "completos"])
        capturado = capsys.readouterr()
        assert codigo == 0, capturado.err
        j = json.loads(capturado.out)
        assert j["procedencia"]["metadatos"]["titulo"] == "Informe final"
    finally:
        registro.restaurar(guardado)


def test_cli_metadatos_por_defecto_no_sale_remitente(tmp_path, capsys):
    guardado = registro.estado()
    try:
        registro.registrar("meta_prueba", cp.meta_prueba, extensiones=[".mp1"])
        entrada = tmp_path / "a.mp1"
        entrada.write_text("x", encoding="utf-8")
        codigo = main(["convertir", str(entrada), "--salida", str(tmp_path / "out"), "--json"])
        capturado = capsys.readouterr()
        assert codigo == 0, capturado.err
        j = json.loads(capturado.out)
        assert j["procedencia"]["metadatos"]["titulo"] == "Informe final"
        assert "remitente" not in j["procedencia"]["metadatos"]
        assert "autor" not in j["procedencia"]["metadatos"]
    finally:
        registro.restaurar(guardado)


def test_cli_metadatos_raro_sale_64(tmp_path):
    entrada = tmp_path / "a.html"
    entrada.write_text(HTML, encoding="utf-8")
    r = _correr("convertir", str(entrada), "--salida", str(tmp_path / "out"),
                "--metadatos", "raro")
    assert r.returncode == 64


def test_ayuda_metadatos():
    assert "document metadata" in _correr("convertir", "--help").stdout


class _Stderr(io.StringIO):
    def __init__(self, terminal):
        super().__init__()
        self._terminal = terminal

    def isatty(self):
        return self._terminal


def test_progreso_en_terminal(tmp_path, monkeypatch):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.html").write_text(HTML, encoding="utf-8")
    (origen / "b.html").write_text(HTML, encoding="utf-8")

    err = _Stderr(True)
    monkeypatch.setattr(sys, "stderr", err)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out")])
    assert codigo == 0
    assert "\r[2/2]" in err.getvalue()
    assert err.getvalue().endswith("\n")
    for linea in err.getvalue().splitlines():
        assert "a.html" not in linea and "b.html" not in linea


def test_progreso_con_stderr_roto_no_cancela(tmp_path, monkeypatch):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.txt").write_text("texto de mas de veinte caracteres aqui", encoding="utf-8")
    (origen / "b.txt").write_text("otro texto con mas de veinte caracteres aqui", encoding="utf-8")

    class _Roto(io.StringIO):
        def __init__(self):
            super().__init__()
            self.intentos_write = 0

        def isatty(self):
            return True

        def write(self, datos):
            self.intentos_write += 1
            raise BrokenPipeError("stderr roto")

        def flush(self):
            raise BrokenPipeError("stderr roto")

    err = _Roto()
    monkeypatch.setattr(sys, "stderr", err)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out")])
    assert codigo == 0
    assert (tmp_path / "out" / "a.txt.md").is_file()
    assert (tmp_path / "out" / "b.txt.md").is_file()
    assert err.intentos_write == 1


@pytest.mark.parametrize("fallo", ["write", "flush"])
def test_progreso_con_stderr_roto_solo_flush(tmp_path, monkeypatch, fallo):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.txt").write_text("texto de mas de veinte caracteres aqui", encoding="utf-8")
    (origen / "b.txt").write_text("otro texto con mas de veinte caracteres aqui", encoding="utf-8")

    class _Roto(io.StringIO):
        def __init__(self):
            super().__init__()
            self.intentos_write = 0

        def isatty(self):
            return True

        def write(self, datos):
            self.intentos_write += 1
            if fallo == "write":
                raise BrokenPipeError("stderr roto")
            return super().write(datos)

        def flush(self):
            if fallo == "flush":
                raise BrokenPipeError("stderr roto")
            return super().flush()

    err = _Roto()
    monkeypatch.setattr(sys, "stderr", err)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out")])
    assert codigo == 0
    assert (tmp_path / "out" / "a.txt.md").is_file()
    assert (tmp_path / "out" / "b.txt.md").is_file()
    assert err.intentos_write == 1


def test_sin_progreso_si_no_es_terminal(tmp_path, monkeypatch):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.html").write_text(HTML, encoding="utf-8")

    err = _Stderr(False)
    monkeypatch.setattr(sys, "stderr", err)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out")])
    assert codigo == 0
    assert err.getvalue() == ""


def test_silencioso(tmp_path, monkeypatch, capsys):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.html").write_text(HTML, encoding="utf-8")

    err = _Stderr(True)
    monkeypatch.setattr(sys, "stderr", err)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out")])
    assert codigo == 0
    out1 = capsys.readouterr().out

    err2 = _Stderr(True)
    monkeypatch.setattr(sys, "stderr", err2)
    codigo = main(["convertir", str(origen), "--salida", str(tmp_path / "out"), "--silencioso"])
    assert codigo == 0
    out2 = capsys.readouterr().out
    assert out1 == out2
    assert err2.getvalue() == ""


def test_progreso_termina_antes_de_los_resultados(tmp_path, monkeypatch):
    origen = tmp_path / "o"
    origen.mkdir()
    (origen / "a.html").write_text(HTML, encoding="utf-8")

    flujo = _Stderr(True)
    monkeypatch.setattr(sys, "stderr", flujo)
    monkeypatch.setattr(sys, "stdout", flujo)
    assert main(["convertir", str(origen), "--salida", str(tmp_path / "out")]) == 0
    progreso, resultado = flujo.getvalue().split("\r[1/1]\n")
    assert "a.html" not in progreso and "a.html" in resultado


MD_TROCEAR = """<!-- docintake: pagina=1 -->
# Titulo

Un par de lineas de texto para trocear.

<!-- docintake: pagina=2 -->
Otro bloque de texto.
"""


def test_trocear_json(tmp_path):
    entrada = tmp_path / "a.md"
    entrada.write_text(MD_TROCEAR, encoding="utf-8", newline="")
    r = _correr("trocear", str(entrada), "--json")
    assert r.returncode == 0, r.stderr
    j = json.loads(r.stdout)
    esperados = trocear(MD_TROCEAR)
    assert len(j) == len(esperados)
    for got, esp in zip(j, esperados):
        assert got["indice"] == esp.indice
        assert got["texto"] == esp.texto
        assert got["refs"] == list(esp.refs)
        assert got["inicio"] == esp.inicio
        assert got["fin"] == esp.fin


def test_trocear_lineas_sin_texto(tmp_path):
    entrada = tmp_path / "a.md"
    entrada.write_text(MD_TROCEAR, encoding="utf-8", newline="")
    r = _correr("trocear", str(entrada))
    assert r.returncode == 0, r.stderr
    assert "Un par de lineas" not in r.stdout
    esperado = [f"{t.indice}  {t.inicio}-{t.fin}  {', '.join(t.refs)}" for t in trocear(MD_TROCEAR)]
    assert r.stdout.splitlines() == esperado


def test_trocear_bom(tmp_path):
    entrada = tmp_path / "a.md"
    entrada.write_text("\ufeff" + MD_TROCEAR, encoding="utf-8", newline="")
    r = _correr("trocear", str(entrada), "--json", "--max-caracteres", "60", "--solape", "0")
    assert r.returncode == 0, r.stderr
    j = json.loads(r.stdout)
    assert j[0]["refs"] == ["pagina:1"]
    assert j[0]["inicio"] == MD_TROCEAR.index("# Titulo")


@pytest.mark.parametrize(
    "args",
    [
        ["no-existe.md"],
        ["{md}", "--solape", "1500"],
        ["{md}", "--max-caracteres", "x"],
    ],
)
def test_trocear_uso_incorrecto(args, tmp_path):
    if "{md}" in args:
        entrada = tmp_path / "a.md"
        entrada.write_text(MD_TROCEAR, encoding="utf-8")
        args = [str(entrada) if a == "{md}" else a for a in args]
    r = _correr("trocear", *args)
    assert r.returncode == 64, r.stderr
    assert r.stdout == ""


def test_trocear_no_utf8(tmp_path):
    entrada = tmp_path / "a.md"
    entrada.write_bytes(b"\xff\xfe\x00")
    r = _correr("trocear", str(entrada))
    assert r.returncode == 1, r.stderr
    assert r.stderr.startswith("python -m docintake: error: not UTF-8 text")


def _correr_cp1252(*args):
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
    return subprocess.run(
        [sys.executable, "-m", "docintake", *args],
        capture_output=True,
        text=True,
        encoding="cp1252",
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )


def test_json_valido_en_cp1252(tmp_path):
    md = tmp_path / "a.md"
    md.write_text("Titulo \U0001f4a1 \x81", encoding="utf-8")
    r = _correr_cp1252("trocear", str(md), "--json")
    assert r.returncode == 0, r.stderr
    assert r.stdout.isascii() and json.loads(r.stdout)[0]["texto"] == "Titulo \U0001f4a1 \x81"

    html = tmp_path / "b\U0001f4a1.html"
    html.write_text("<html><body>x</body></html>", encoding="utf-8")
    r = _correr_cp1252("convertir", str(html), "--salida", str(tmp_path / "out"), "--json")
    assert r.returncode == 0, r.stderr
    assert r.stdout.isascii() and json.loads(r.stdout)["procedencia"]["nombre"] == html.name


def test_trocear_nombre_con_control(tmp_path):
    r = _correr("trocear", str(tmp_path / "a\u202eb.md"))
    assert r.returncode == 64 and "\u202e" not in r.stderr and "\\u202e" in r.stderr


def test_trocear_crlf_sin_traducir(tmp_path):
    texto = MD_TROCEAR.replace("\n", "\r\n")
    entrada = tmp_path / "a.md"
    entrada.write_bytes(texto.encode("utf-8"))
    r = _correr("trocear", str(entrada), "--json")
    obtenido = [(t["inicio"], t["fin"]) for t in json.loads(r.stdout)]
    assert obtenido == [(t.inicio, t.fin) for t in trocear(texto)]


# --- mcp -----------------------------------------------------------------------------------------


def test_mcp_sin_leer_sale_64():
    r = _correr("mcp")
    assert r.returncode == 64
    assert "usage" in r.stderr.lower()


def test_mcp_carpeta_inexistente_sale_64(tmp_path):
    r = _correr("mcp", "--leer", str(tmp_path / "noexiste"))
    assert r.returncode == 64
    assert "does not exist" in r.stderr


def test_mcp_solape_sale_64(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "sub").mkdir()
    r = _correr("mcp", "--leer", str(leer), "--escribir", str(leer / "sub"))
    assert r.returncode == 64
    assert "overlap" in r.stderr


def test_mcp_sin_extra_sale_1(monkeypatch, capsys, tmp_path):
    import docintake

    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setitem(sys.modules, "anyio", None)
    for key in list(sys.modules):
        if key.startswith("mcp."):
            monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.delitem(sys.modules, "docintake.servidor_mcp", raising=False)
    monkeypatch.delattr(docintake, "servidor_mcp", raising=False)
    assert main(["mcp", "--leer", str(tmp_path)]) == 1
    assert 'pip install "docintake[mcp]"' in capsys.readouterr().err


class _Falla:
    def find_spec(self, nombre, ruta=None, destino=None):
        if nombre == "docintake.servidor_mcp":
            raise ModuleNotFoundError("falta", name="anyio")
        return None


def test_mcp_otro_import_error_se_propaga(monkeypatch, tmp_path):
    import docintake

    monkeypatch.delitem(sys.modules, "docintake.servidor_mcp", raising=False)
    monkeypatch.delattr(docintake, "servidor_mcp", raising=False)

    monkeypatch.setattr(sys, "meta_path", [_Falla(), *sys.meta_path])
    with pytest.raises(ModuleNotFoundError):
        main(["mcp", "--leer", str(tmp_path)])


class _FaltaExtra:
    def find_spec(self, nombre, ruta=None, destino=None):
        if nombre == "docintake.servidor_mcp":
            raise ModuleNotFoundError("falta", name="mcp.server")
        return None


def test_mcp_falta_extra_sale_1(monkeypatch, capsys, tmp_path):
    import docintake

    monkeypatch.delitem(sys.modules, "docintake.servidor_mcp", raising=False)
    monkeypatch.delattr(docintake, "servidor_mcp", raising=False)

    monkeypatch.setattr(sys, "meta_path", [_FaltaExtra(), *sys.meta_path])
    assert main(["mcp", "--leer", str(tmp_path)]) == 1
    assert 'pip install "docintake[mcp]"' in capsys.readouterr().err


def test_mcp_ctrl_c_sale_130(monkeypatch, capsys, tmp_path):
    import docintake.servidor_mcp as sm

    monkeypatch.setattr(sm, "servir", lambda carpetas: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert main(["mcp", "--leer", str(tmp_path)]) == 130
    err = capsys.readouterr().err
    assert "Traceback" not in err


def test_mcp_ctrl_c_con_stdin_abierto(tmp_path):
    pytest.importorskip("mcp")
    import json
    import signal
    import threading

    leer = tmp_path / "leer"
    leer.mkdir()
    bandera = tmp_path / "bandera"

    lanzador = tmp_path / "lanzador.py"
    lanzador.write_text(
        r"""
import sys
import signal
import threading
import time
from pathlib import Path
from docintake import servidor_mcp
from docintake.__main__ import main


def _esperar_bandera():
    while not Path(sys.argv[2]).exists():
        time.sleep(0.05)
    signal.raise_signal(signal.SIGINT)


# En POSIX la senal debe enviarla el padre al proceso; en Windows se lanza
# el hilo que la levanta desde el propio hijo.
signal.signal(signal.SIGINT, signal.default_int_handler)
if sys.platform == "win32":
    threading.Thread(target=_esperar_bandera, daemon=True).start()
sys.exit(main(["mcp", "--leer", sys.argv[1]]))
""",
        encoding="utf-8",
    )

    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0.0.0"},
        },
    }

    proc = subprocess.Popen(
        [sys.executable, str(lanzador), str(leer), str(bandera)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "DOCINTAKE_SOFFICE": ""},
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write((json.dumps(initialize) + "\n").encode("utf-8"))
        proc.stdin.flush()

        respuesta = []

        def _leer_respuesta():
            respuesta.append(proc.stdout.readline())

        hilo = threading.Thread(target=_leer_respuesta, daemon=True)
        hilo.start()
        hilo.join(timeout=30)
        assert respuesta and respuesta[0], "no se recibio respuesta a initialize"

        if sys.platform == "win32":
            bandera.write_text("x", encoding="utf-8")
        else:
            proc.send_signal(signal.SIGINT)

        proc.wait(timeout=10)
        errores = proc.stderr.read()
        assert proc.returncode == 130, errores
        assert b"Traceback" not in errores, errores
        assert len(errores.splitlines()) <= 1, errores
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
