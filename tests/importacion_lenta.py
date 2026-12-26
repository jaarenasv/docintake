"""Modulo que tarda en importarse: el hijo (spawn) lo importa al deserializar `fn`, antes de
saludar."""

import time

from docintake.registro import Conversion
from docintake.tipos import Tramo

time.sleep(20)


def fn(*_args):
    return 1


def fn_conversor(datos, contexto):
    return Conversion(
        estado="ok", tramos=[Tramo("pagina:1", "x")], avisos=[], paginas=None, hojas=None)
