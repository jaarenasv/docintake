"""scripts/revisar_fuga.sh: pasada generica sensible a mayusculas y lista privada sin eco.

En Windows `bash` desde subprocess puede resolver al lanzador de WSL, asi que estas pruebas se
saltan alli salvo que REVISAR_FUGA_BASH apunte a un bash (por ejemplo el de Git). La CI de Windows
igual corre el script con el bash de Git."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
_BASH = os.environ.get("REVISAR_FUGA_BASH") or (None if os.name == "nt" else shutil.which("bash"))

pytestmark = pytest.mark.skipif(
    _BASH is None, reason="sin bash utilizable (Windows sin REVISAR_FUGA_BASH)")

# Los ejemplos se arman por partes para que este archivo no dispare la pasada generica.
_UNIDAD = "D" + ":\\"
_ETIQUETA = "(" + "R" + "12)"
_TERMINO = "zz" + "secreto" + "zz"


def _arbol(tmp_path: Path, archivos: dict[str, str]) -> Path:
    raiz = tmp_path / "arbol"
    (raiz / "scripts").mkdir(parents=True)
    shutil.copy(RAIZ / "scripts" / "revisar_fuga.sh", raiz / "scripts" / "revisar_fuga.sh")
    for nombre, texto in archivos.items():
        p = raiz / nombre
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8", newline="\n")
    return raiz


def _correr(raiz: Path, **env: str) -> subprocess.CompletedProcess[str]:
    entorno = {k: v for k, v in os.environ.items() if not k.startswith("REVISAR_FUGA_")}
    entorno.update(env)
    return subprocess.run(
        [_BASH, str(raiz / "scripts" / "revisar_fuga.sh")],
        capture_output=True, text=True, encoding="utf-8", env=entorno, timeout=60,
    )  # fmt: skip


def test_arbol_limpio(tmp_path):
    r = _correr(_arbol(
        tmp_path, {"a.py": "x = 1\n", "README.md": "Program Files en C:\\Program Files\n"}))
    assert r.returncode == 0, r.stdout + r.stderr


def test_ruta_de_unidad(tmp_path):
    r = _correr(_arbol(tmp_path, {"a.md": f"ver {_UNIDAD}x\n"}))
    assert r.returncode == 1
    assert "a.md:1" in r.stdout


def test_etiqueta_de_revision(tmp_path):
    assert _correr(_arbol(tmp_path, {"a.md": f"arreglo {_ETIQUETA}\n"})).returncode == 1


def test_perfil_de_usuario(tmp_path):
    assert _correr(_arbol(tmp_path, {"a.md": "/ho" + "me/ana/x\n"})).returncode == 1


def test_minuscula_no_es_ruta(tmp_path):
    """Regresion: `campo_id:\\n` no es la unidad D: (la pasada generica distingue mayusculas)."""
    r = _correr(_arbol(tmp_path, {"a.py": 'f"campo_id:\\n"\n'}))
    assert r.returncode == 0, r.stdout + r.stderr


def test_correo_no_permitido(tmp_path):
    r = _correr(_arbol(tmp_path, {"a.md": "ana" + "@empresa.com\n"}))
    assert r.returncode == 1
    ok = _correr(_arbol(
        tmp_path / "b", {"a.md": "1+x" + "@users.noreply.github.com y a" + "@x.cl\n"}))
    assert ok.returncode == 0, ok.stdout + ok.stderr


def test_lista_privada_sin_eco(tmp_path):
    lista = tmp_path / "terminos.txt"
    lista.write_text(f"# comentario\n\n{_TERMINO}\r\n", encoding="utf-8", newline="")
    raiz = _arbol(tmp_path, {"docs/b.md": "uno\nhabla de ZZSecretoZZ aqui\n", "c.md": "nada\n"})
    r = _correr(raiz, REVISAR_FUGA_TERMINOS=str(lista))
    assert r.returncode == 1
    salida = r.stdout + r.stderr
    assert "docs/b.md:2" in salida
    assert _TERMINO not in salida.lower()
    assert "c.md" not in salida


def test_lista_privada_limpia(tmp_path):
    lista = tmp_path / "terminos.txt"
    lista.write_text(f"{_TERMINO}\n", encoding="utf-8")
    r = _correr(_arbol(tmp_path, {"a.md": "nada\n"}), REVISAR_FUGA_TERMINOS=str(lista))
    assert r.returncode == 0, r.stdout + r.stderr


def test_termino_en_nombre_de_archivo_sin_eco(tmp_path):
    lista = tmp_path / "terminos.txt"
    lista.write_text(f"{_TERMINO}\n", encoding="utf-8")
    r = _correr(_arbol(tmp_path, {f"x_{_TERMINO}.md": "nada\n"}), REVISAR_FUGA_TERMINOS=str(lista))
    assert r.returncode == 1
    assert _TERMINO not in (r.stdout + r.stderr).lower()


def test_estricto_sin_lista_falla(tmp_path):
    raiz = _arbol(tmp_path, {"a.md": "nada\n"})
    assert _correr(raiz).returncode == 0
    assert _correr(raiz, REVISAR_FUGA_ESTRICTO="1").returncode == 1
