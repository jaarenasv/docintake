import time

import conversores_prueba as cp
from docintake.aislamiento import Falla, ejecutar_aislado
from docintake.tipos import Limites
from procesos import esperar_muertos


def test_tiempo_mata_tambien_a_los_nietos(tmp_path):
    """El plazo del padre vence: caen el hijo y su nieto (grupo POSIX o taskkill /T en Windows)."""
    pids = tmp_path / "pids.txt"
    r = ejecutar_aislado(
        cp.dormir_con_nieto, b"", Limites(), {"pids": str(pids)}, segundos=5, memoria_bytes=None
    )
    assert r == Falla("tiempo")
    assert pids.exists(), "el hijo no llego a lanzar el nieto"
    vivos = [int(p) for p in pids.read_text(encoding="utf-8").split()]
    assert len(vivos) == 2
    assert esperar_muertos(vivos) == [], "quedaron procesos vivos"


def test_devuelve_lo_que_devuelve_fn():
    r = ejecutar_aislado(cp.texto_como_tramo, b"hola", Limites(), {}, segundos=30, memoria_bytes=None)
    assert r[0] == "ok" and r[1][0].texto == "hola"


def test_tiempo():
    t = time.monotonic()
    r = ejecutar_aislado(cp.dormir, b"", Limites(), {}, segundos=1, memoria_bytes=None)
    assert r == Falla("tiempo")
    assert time.monotonic() - t < 30


def test_hijo_caido():
    r = ejecutar_aislado(cp.morir, b"", Limites(), {}, segundos=30, memoria_bytes=None)
    assert r == Falla("hijo_caido")


def test_excepcion_del_conversor_no_filtra_texto():
    r = ejecutar_aislado(cp.explotar, b"", Limites(), {}, segundos=30, memoria_bytes=None)
    assert r == Falla("error")
