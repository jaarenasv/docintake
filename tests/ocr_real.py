"""Marca de las pruebas con OCR real: se saltan si faltan los binarios, salvo que
`DOCINTAKE_OCR_OBLIGATORIO` este puesto (CI), donde faltar es un fallo."""

import os

import pytest
from docintake import ocr_disponible


def marca_ocr_real(*, obligatorio: bool | None = None, disponible: bool | None = None):
    if obligatorio is None:
        obligatorio = bool(os.environ.get("DOCINTAKE_OCR_OBLIGATORIO"))
    if disponible is None:
        disponible = ocr_disponible()
    if disponible:
        return pytest.mark.skipif(False, reason="OCR disponible")
    if obligatorio:
        return pytest.mark.usefixtures("ocr_obligatorio_ausente")
    return pytest.mark.skip(reason="tesseract/ocrmypdf no instalados")


requiere_ocr_real = marca_ocr_real()
