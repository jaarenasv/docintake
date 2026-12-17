"""Pruebas del modulo metadatos y de su integracion en convertir."""

import conversores_prueba as cp
import pytest

from docintake import convertir, registro
from docintake.metadatos import aplicar, fecha_iso
from docintake.tipos import Resultado


@pytest.fixture(autouse=True)
def registro_limpio():
    guardado = registro.estado()
    yield
    registro.restaurar(guardado)


@pytest.fixture
def registrar_meta(monkeypatch):
    registro.registrar("meta_prueba", cp.meta_prueba, extensiones=[".mp1"])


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


def test_aplicar_no_dict_es_none():
    assert aplicar(["x"], "completos") is None
    assert aplicar("x", "completos") is None
    assert aplicar(5, "basicos") is None


def test_conversor_metadatos_no_dict_sale_none(registrar_meta):
    registro.registrar("meta_lista", cp.meta_lista, extensiones=[".mp2"])
    r = convertir(b"...", "a.mp2", metadatos="completos")
    assert r.estado == "ok"
    assert r.procedencia.metadatos is None


@pytest.mark.parametrize("entrada,esperado", [
    ("D:20231201120000+03'00'", "2023-12-01T12:00:00+03:00"),
    ("D:20231201120000Z", "2023-12-01T12:00:00+00:00"),
    ("D:20231201120000", "2023-12-01T12:00:00"),
    ("D:20231201", "2023-12-01"),
    ("Tue, 1 Aug 2023 10:00:00 -0400", "2023-08-01T10:00:00-04:00"),
    ("2023-12-01", "2023-12-01"),
    ("2024-01-02T03:04:05", "2024-01-02T03:04:05"),
    ("2024-01-02T03:04:05Z", "2024-01-02T03:04:05+00:00"),
    ("2024-01-02T03:04:05+05:30", "2024-01-02T03:04:05+05:30"),
    ("2024-01-02T03:04:05+0530", "2024-01-02T03:04:05+05:30"),
    ("basura", None),
    ("2023-13-45", None),
    ("2023-02-30", None),
])
def test_fecha_iso(entrada, esperado):
    assert fecha_iso(entrada) == esperado


def test_saneado_unicode_control():
    assert aplicar({"titulo": "a\u202eb"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "a\u200bb"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "a\u2028b"}, "basicos") == {"titulo": "ab"}
    assert aplicar({"titulo": "\ud800"}, "basicos") is None
    r = aplicar({"titulo": "x"}, "basicos")
    assert r["titulo"].encode("utf-8")
    assert r["titulo"] == "x"


def test_json_ida_y_vuelta_y_json_viejo(registrar_meta):
    r = convertir(b"...", "a.mp1")
    d = r.to_json()
    assert Resultado.from_json(d).procedencia.metadatos == r.procedencia.metadatos
    del d["procedencia"]["metadatos"]
    assert Resultado.from_json(d).procedencia.metadatos is None


def test_aplicar_creado_basura_es_none():
    assert aplicar({"creado": "basura"}, "basicos") is None


def test_aplicar_creado_invalido_descarta_clave():
    assert aplicar({"creado": "2023-13-45", "titulo": "T"}, "basicos") == {"titulo": "T"}


def test_aplicar_modificado_pdf_z():
    assert aplicar({"modificado": "D:20231201120000Z"}, "basicos") == {"modificado": "2023-12-01T12:00:00+00:00"}
