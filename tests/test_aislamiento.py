import subprocess
import sys
import time

import pytest

import conversores_prueba as cp
from docintake import aislamiento
from docintake.aislamiento import Falla, ejecutar_aislado
from docintake.registro import Contexto
from docintake.tipos import Limites
from procesos import esperar_muertos


def test_tiempo_mata_tambien_a_los_nietos(tmp_path):
    """El plazo del padre vence: caen el hijo y su nieto (grupo POSIX o taskkill /T en Windows)."""
    pids = tmp_path / "pids.txt"
    r = ejecutar_aislado(
        cp.dormir_con_nieto, b"", Contexto(Limites(), _extra={"pids": str(pids)}), segundos=5,
        memoria_bytes=None
    )
    assert r == Falla("tiempo")
    assert pids.exists(), "el hijo no llego a lanzar el nieto"
    vivos = [int(p) for p in pids.read_text(encoding="utf-8").split()]
    assert len(vivos) == 2
    assert esperar_muertos(vivos) == [], "quedaron procesos vivos"


def test_devuelve_lo_que_devuelve_fn():
    r = ejecutar_aislado(
        cp.texto_como_tramo, b"hola", Contexto(Limites()), segundos=30, memoria_bytes=None)
    assert r.estado == "ok" and r.tramos[0].texto == "hola"


def test_tiempo():
    t = time.monotonic()
    r = ejecutar_aislado(cp.dormir, b"", Contexto(Limites()), segundos=1, memoria_bytes=None)
    assert r == Falla("tiempo")
    assert time.monotonic() - t < 30


def test_hijo_caido():
    r = ejecutar_aislado(cp.morir, b"", Contexto(Limites()), segundos=30, memoria_bytes=None)
    assert r == Falla("hijo_caido")


SIN_GUARDA = """\
from docintake import {fn}
r = {llamada}
print("RESULTADO", {salida})
"""


def _correr_sin_guarda(tmp_path, fn: str, llamada: str, salida: str) -> tuple[float, str, str]:
    script = tmp_path / "sin_guarda.py"
    script.write_text(SIN_GUARDA.format(fn=fn, llamada=llamada, salida=salida), encoding="utf-8")
    t = time.monotonic()
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=110, stdin=subprocess.DEVNULL,
                       cwd=tmp_path)  # fmt: skip
    return time.monotonic() - t, r.stdout, r.stderr


def test_sin_guarda_falla_rapido(tmp_path):
    dura, out, err = _correr_sin_guarda(
        tmp_path, "convertir", 'convertir(b"<html><body>x</body></html>", "a.html")',
        "r.estado, list(r.avisos)"
    )
    assert dura < 25, dura  # el hijo muere al arrancar: no se espera el plazo del saludo (30 s)
    assert 'if __name__ == "__main__":' in err
    assert "RESULTADO rechazado ['arranque_fallido']" in out


def test_sin_guarda_carpeta(tmp_path):
    origen = tmp_path / "origen"
    origen.mkdir()
    (origen / "a.html").write_text("<html><body>x</body></html>", encoding="utf-8")
    llamada = (f"convertir_carpeta(__import__('pathlib').Path({str(origen)!r}), "
               f"__import__('pathlib').Path({str(tmp_path / 'destino')!r}))")
    dura, out, err = _correr_sin_guarda(
        tmp_path, "convertir_carpeta", llamada,
        "sorted((e['estado'], e['avisos']) for e in r['archivos'].values())"
    )
    assert dura < 60, dura
    assert 'if __name__ == "__main__":' in err
    assert "RESULTADO [('rechazado', ['arranque_fallido'])]" in out


def test_saludo_no_llega_es_arranque(monkeypatch):
    import importacion_lenta

    monkeypatch.setattr(aislamiento, "ARRANQUE_S", 3)
    t = time.monotonic()
    r = ejecutar_aislado(importacion_lenta.fn, segundos=60, memoria_bytes=None)
    assert r == Falla("arranque")
    assert time.monotonic() - t < 15


def test_arranque_fallido_en_resultado(monkeypatch):
    import importacion_lenta
    from docintake import convertir, registro

    monkeypatch.setattr(aislamiento, "ARRANQUE_S", 3)
    monkeypatch.setitem(registro._CONVERSORES, "html", importacion_lenta.fn_conversor)
    r = convertir(b"<html><body>x</body></html>", "a.html")
    assert r.estado == "rechazado" and "arranque_fallido" in r.avisos


def test_excepcion_del_conversor_no_filtra_texto():
    r = ejecutar_aislado(cp.explotar, b"", Contexto(Limites()), segundos=30, memoria_bytes=None)
    assert r == Falla("error")


def test_hijo_terminado_se_saca_del_registro(monkeypatch):
    """Al acabar normalmente, el hijo sale del registro que termina el Ctrl+C del servidor."""
    from docintake import _temporales

    monkeypatch.setattr(_temporales, "_procesos", set(), raising=False)
    r = ejecutar_aislado(
        cp.texto_como_tramo, b"hola", Contexto(Limites()), segundos=30, memoria_bytes=None)
    assert r.estado == "ok"
    assert _temporales._procesos == set()


@pytest.mark.parametrize("servidor", [True, False])
def test_hijo_ignora_ctrl_c_solo_en_el_servidor(monkeypatch, servidor):
    """En el servidor MCP el hijo aislado ignora SIGINT: lo termina el manejador del padre."""
    import signal

    from docintake import _temporales

    monkeypatch.setattr(_temporales, "servidor", servidor, raising=False)
    # Si pytest arranco con SIGINT ignorado (con `&` desde un shell no interactivo, o tras
    # `trap "" INT`), el hijo lo heredaria: se fija el manejador normal mientras dura la prueba.
    guardado = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        manejador = ejecutar_aislado(
            signal.getsignal, signal.SIGINT, segundos=60, memoria_bytes=None)
    finally:
        signal.signal(signal.SIGINT, guardado)
    assert (manejador == signal.SIG_IGN) is servidor
