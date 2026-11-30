"""Fixtures sinteticas: ningun documento real."""

import io
import zipfile

import pytest
from ocr_falso import instalar_falsos


def zip_con(*nombres: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in nombres:
            z.writestr(n, b"x")
    return buf.getvalue()


@pytest.fixture
def falsos(tmp_path, monkeypatch):
    return instalar_falsos(tmp_path, monkeypatch)


@pytest.fixture
def ocr_obligatorio_ausente():
    pytest.fail("DOCINTAKE_OCR_OBLIGATORIO: faltan tesseract (spa+eng) u ocrmypdf")
