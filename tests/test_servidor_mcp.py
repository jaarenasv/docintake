"""Pruebas del servidor MCP por stdio de docintake (subcomando `mcp`)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from docintake.dato import AVISO

pytest.importorskip("mcp")

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from docintake import servidor_mcp
from docintake.herramientas_mcp import Carpetas


def _llamar(servidor, nombre: str, args: dict):
    """Llama a una herramienta del servidor en proceso y devuelve el CallToolResult."""

    async def _uno():
        async with Client(servidor) as c:
            return await c.call_tool(nombre, args)

    return anyio.run(_uno)


def _servidor(leer: Path, escribir: Path | None = None):
    return servidor_mcp.crear_servidor(Carpetas.crear([leer], [escribir] if escribir else []))


def test_lista_las_cuatro_herramientas(tmp_path):
    srv = _servidor(tmp_path)
    herramientas = anyio.run(lambda: _listar(srv))
    assert {t.name for t in herramientas} == {
        "convertir",
        "convertir_carpeta",
        "convertir_comprimido",
        "doctor",
    }


async def _listar(servidor):
    async with Client(servidor) as c:
        return (await c.list_tools()).tools


def test_convertir_por_mcp(tmp_path):
    leer = tmp_path / "leer"
    leer.mkdir()
    (leer / "a.txt").write_text("hola mundo", encoding="utf-8")
    srv = _servidor(leer)
    r = _llamar(srv, "convertir", {"ruta": str(leer / "a.txt")})
    assert not r.is_error
    assert r.structured_content["estado"] == "ok"
    assert r.structured_content["documento"].startswith(AVISO)


def test_ruta_fuera_es_error(tmp_path):
    leer = tmp_path / "leer"
    leer.mkdir()
    srv = _servidor(leer)
    r = _llamar(srv, "convertir", {"ruta": str(tmp_path / "otro.txt")})
    assert r.is_error
    assert "outside the --leer folders" in r.content[0].text


def test_llamadas_simultaneas_mismo_destino(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.txt").write_text("hola", encoding="utf-8")
    (leer / "b.txt").write_text("mundo", encoding="utf-8")
    srv = _servidor(leer, escribir)

    async def _dos():
        async with Client(srv) as c:
            async with anyio.create_task_group() as tg:
                resultados: list = []

                async def uno(destino: Path):
                    r = await c.call_tool(
                        "convertir_carpeta",
                        {"origen": str(leer), "destino": str(destino)},
                    )
                    resultados.append(r)

                tg.start_soon(uno, escribir / "d1")
                tg.start_soon(uno, escribir / "d1")
        return resultados

    resultados = anyio.run(_dos)
    assert len(resultados) == 2
    assert all(not r.is_error for r in resultados), [r.content[0].text for r in resultados]
    manifiesto = json.loads((escribir / "d1" / "manifiesto.json").read_text(encoding="utf-8"))
    assert set(manifiesto["archivos"]) == {"a.txt", "b.txt"}


def test_instrucciones_nombran_carpetas(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    srv = servidor_mcp.crear_servidor(Carpetas.crear([leer], [escribir]))
    assert str(leer) in srv.instructions
    assert str(escribir) in srv.instructions


def test_stdio_extremo_a_extremo(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.txt").write_text("hola mundo", encoding="utf-8")
    env = {**os.environ, "DOCINTAKE_SOFFICE": ""}

    async def _cliente():
        async with Client(
            StdioServerParameters(
                command=sys.executable,
                args=["-m", "docintake", "mcp", "--leer", str(leer), "--escribir", str(escribir)],
                env=env,
            )
        ) as c:
            r1 = await c.call_tool("convertir", {"ruta": str(leer / "a.txt")})
            r2 = await c.call_tool("doctor", {})
            return r1, r2

    r1, r2 = anyio.run(_cliente)
    assert not r1.is_error
    assert r1.structured_content["estado"] == "ok"
    assert not r2.is_error


def test_ruido_en_stdout_no_rompe_el_protocolo(tmp_path):
    """El conversor escribe ruido en stdout (fd 1) y el protocolo MCP sigue funcionando."""
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.ruido").write_text("x", encoding="utf-8")

    lanzador = tmp_path / "lanzador.py"
    lanzador.write_text(
        r"""
import sys
import os
sys.path.insert(0, %r)
import conversores_prueba as cp
from docintake import registrar
from docintake.herramientas_mcp import Carpetas
from docintake import servidor_mcp

registrar("ruido", cp.ruido_en_stdout, extensiones=[".ruido"])

if __name__ == "__main__":
    from pathlib import Path
    servidor_mcp.servir(Carpetas.crear([Path(%r)], []))
"""
        % (str(Path(__file__).resolve().parent), str(leer)),
        encoding="utf-8",
    )

    env = {**os.environ, "DOCINTAKE_SOFFICE": ""}

    async def _cliente():
        async with Client(
            StdioServerParameters(
                command=sys.executable,
                args=[str(lanzador)],
                env=env,
            )
        ) as c:
            return await c.call_tool("convertir", {"ruta": str(leer / "a.ruido")})

    r = anyio.run(_cliente)
    assert not r.is_error
    assert r.structured_content["estado"] == "ok"
