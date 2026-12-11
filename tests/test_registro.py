import dataclasses
import math
import time

import pytest

from docintake.registro import Contexto, Conversion
from docintake.tipos import Limites, Tramo


def test_conversion_campos_por_defecto():
    c = Conversion("ok", [Tramo("seccion:1", "x")])
    assert c.avisos == []
    assert c.paginas is None
    assert c.hojas is None


def test_contexto_segundos_restantes():
    c = Contexto(Limites(), _fin=time.monotonic() + 5)
    assert 4 < c.segundos_restantes() <= 5
    assert Contexto(Limites()).segundos_restantes() == math.inf


def test_contexto_es_inmutable():
    c = Contexto(Limites())
    with pytest.raises(dataclasses.FrozenInstanceError):
        c.limites = Limites()  # type: ignore[misc]
