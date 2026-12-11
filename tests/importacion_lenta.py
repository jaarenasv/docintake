"""Modulo que tarda en importarse: el hijo (spawn) lo importa al deserializar `fn`, antes de saludar."""

import time

from docintake.tipos import Tramo

time.sleep(20)


def fn(*_args):
    return 1


def fn_conversor(datos, limites, opciones):
    return ("ok", [Tramo("pagina:1", "x")], [], None, None)
