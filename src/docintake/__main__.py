"""`python -m docintake doctor [--json]`: diagnostico del OCR. La salida es en ingles (la CLI es para
los usuarios del README). Codigo de salida de `doctor` = `Diagnostico.codigo` (0 ok, 1 falta algo
obligatorio, 2 solo falta osd); uso incorrecto = 64."""

from __future__ import annotations

import argparse
import json
import sys

from docintake.doctor import Diagnostico, diagnosticar_ocr

_EX_USAGE = 64
_ETIQUETA = {"ok": "[ok]", "falta": "[falta]", "opcional_falta": "[opcional]"}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse sale con 2; aqui un uso incorrecto es 64
        self.print_usage(sys.stderr)
        self.exit(_EX_USAGE, f"{self.prog}: error: {message}\n")


def _texto(d: Diagnostico) -> str:
    ancho = max(len(c.nombre) for c in d.componentes)
    lineas = [f"{_ETIQUETA[c.estado]:<10} {c.nombre:<{ancho}}  {c.detalle}" for c in d.componentes]
    comandos = list(dict.fromkeys(c.comando for c in d.componentes if c.comando))
    if comandos:
        lineas += ["", "To install:", *(f"  {cmd}" for cmd in comandos)]
    return "\n".join(lineas)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m docintake")
    sub = p.add_subparsers(dest="comando", required=True, metavar="{doctor}")
    doc = sub.add_parser("doctor", help="check the OCR components and show how to install what is missing")
    doc.add_argument("--json", action="store_true", help="print the diagnosis as JSON")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    d = diagnosticar_ocr()
    if args.json:
        print(json.dumps(d.to_json(), indent=2))
    else:
        print(_texto(d))
    return d.codigo


if __name__ == "__main__":
    sys.exit(main())
