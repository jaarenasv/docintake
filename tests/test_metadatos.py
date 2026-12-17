"""Pruebas del modulo metadatos y de su integracion en convertir."""

import conversores_prueba as cp
import pytest

from docintake import convertir, registro
from docintake.metadatos import aplicar, fecha_iso


@pytest.fixture(autouse=True)
def registro_limpio():
    guardado = registro.estado()
    yield
    registro.restaurar(guardado)


@pytest.fixture
def registrar_meta(monkeypatch):
    registro.registrar("meta_prueba", cp.meta_prueba, extensiones=[".mp1"])


CRUDOS = {"titulo": "Informe\x07 final", "autor": "Ana", "empresa": "X", "creado": "2024-01-02T03:04:05",
          "inventada": "no", "idioma": "es-CL"}


def test_basicos_por_defecto_sin_datos_personales(registrar_meta):
    r = convertir(b"...", "a.mp1")
    assert r.procedencia.metadatos == {"titulo": "Informe final", "creado": "2024-01-02T03:04:05", "idioma": "es-CL"}


def test_completos_y_ninguno(registrar_meta):
    assert convertir(b"...", "a.mp1", metadatos="completos").procedencia.metadatos["autor"] == "Ana"
    assert convertir(b"...", "a.mp1", metadatos="ninguno").procedencia.metadatos is None


def test_modo_invalido(registrar_meta):
    with pytest.raises(ValueError):
        convertir(b"...", "a.mp1", metadatos="todo")


def test_saneado():
    assert aplicar({"titulo": "a" * 10_000_000}, "basicos") == {"titulo": "a" * 300}
    assert aplicar({"titulo": 5, "creado": "", "zz": "x"}, "completos") is None


@pytest.mark.parametrize("entrada,esperado", [
    ("D:20231201120000+03'00'", "2023-12-01T12:00:00+03:00"),
    ("Tue, 1 Aug 2023 10:00:00 -0400", "2023-08-01T10:00:00-04:00"),
    ("2023-12-01", "2023-12-01"), ("basura", None)])
def test_fecha_iso(entrada, esperado):
    assert fecha_iso(entrada) == esperado


def test_json_ida_y_vuelta_y_json_viejo(registrar_meta):
    r = convertir(b"...", "a.mp1")
    d = r.to_json()
    assert Resultado.from_json(d).procedencia.metadatos == r.procedencia.metadatos
    del d["procedencia"]["metadatos"]
    assert Resultado.from_json(d).procedencia.metadatos is None


from docintake.tipos import Resultado  # noqa: E402
