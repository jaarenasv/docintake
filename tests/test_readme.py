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
