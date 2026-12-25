"""El primer ejemplo del README se ejecuta tal cual y el README en espanol lleva el mismo codigo."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_BLOQUE = re.compile(r"```python\n(.*?)```", re.DOTALL)


def _primer_bloque(nombre: str) -> str:
    texto = (RAIZ / nombre).read_text(encoding="utf-8")
    m = _BLOQUE.search(texto)
    assert m, f"{nombre} no tiene un bloque python"
    return m.group(1)


def test_readme_ejemplo(tmp_path):
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="Informe de prueba")
    pdf.output(str(tmp_path / "informe.pdf"))

    (tmp_path / "ejemplo.py").write_text(_primer_bloque("README.md"), encoding="utf-8")
    p = subprocess.run(
        [sys.executable, "-I", "ejemplo.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines()[0] in {"ok", "parcial"}, p.stdout


def test_readme_es_igual_codigo():
    assert _primer_bloque("README.es.md") == _primer_bloque("README.md")


def _bloques_instalacion(nombre: str) -> list[str]:
    """Bloques de codigo sin lenguaje de la seccion de instalacion (todo lo anterior al ejemplo)."""
    texto = (RAIZ / nombre).read_text(encoding="utf-8")
    antes = texto[: texto.index("```python")]
    return re.findall(r"```\n(.*?)```", antes, re.DOTALL)


def test_readme_ocr_bloques_identicos():
    en = _bloques_instalacion("README.md")
    assert len(en) >= 4, "faltan bloques de la seccion OCR setup"
    assert _bloques_instalacion("README.es.md") == en


def test_readme_scripts_apuntan_a_la_version():
    from docintake import __version__

    texto = "".join(_bloques_instalacion("README.md"))
    for script in ("instalar-ocr.sh", "instalar-ocr.ps1"):
        assert f"/v{__version__}/scripts/{script}" in texto


def test_cambios_salida():
    for nombre in ("README.md", "README.es.md", "CHANGELOG.md"):
        texto = (RAIZ / nombre).read_text("utf-8")
        assert "PPTX" in texto and "ODP" in texto and "[imagen]" in texto
        assert "docx_ilegible" in texto and "imagenes_no_extraidas:" in texto
        assert "[i]" in texto and "Comentarios:" in texto


def test_troceado_documentado():
    for nombre in ("README.md", "README.es.md", "CHANGELOG.md"):
        texto = (RAIZ / nombre).read_text("utf-8")
        for palabra in ("trocear", "max_caracteres", "progreso", "--silencioso"):
            assert palabra in texto, (nombre, palabra)


def test_mcp_documentado():
    for nombre in ("README.md", "README.es.md"):
        texto = (RAIZ / nombre).read_text(encoding="utf-8")
        for frase in (
            'pip install "docintake[mcp]"',
            "python -m docintake mcp",
            "--leer",
            "--escribir",
            "respuesta_truncada",
            "convertir_comprimido",
            "doctor",
        ):
            assert frase in texto, (nombre, frase)
