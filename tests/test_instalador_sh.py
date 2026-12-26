"""scripts/instalar-ocr.sh sin un Python que importe docintake: sale con 3 antes de instalar nada.
Solo fuera de Windows (en Windows `bash` puede ser el de WSL)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "instalar-ocr.sh"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("bash") is None, reason="bash de POSIX")


def test_sin_python_con_docintake_sale_3_sin_instalar(tmp_path):
    py = tmp_path / "python-sin-docintake"
    py.write_text("#!/bin/sh\nexit 1\n")
    py.chmod(0o755)
    env = {**os.environ, "PYTHON": str(py)}
    r = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
        timeout=60,
    )  # fmt: skip
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert "cannot import docintake" in r.stderr and "PYTHON=" in r.stderr
    assert "Installing" not in r.stdout and "Already installed" not in r.stdout
