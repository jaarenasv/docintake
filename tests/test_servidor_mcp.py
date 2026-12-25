"""Pruebas del servidor MCP por stdio de docintake (subcomando `mcp`)."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import pytest

from docintake.dato import AVISO

pytest.importorskip("mcp")

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
import mcp.types as mcp_types

from docintake import servidor_mcp
from docintake.herramientas_mcp import Carpetas


def _llamar(servidor, nombre: str, args: dict):
    """Llama a una herramienta del servidor en proceso y devuelve el CallToolResult."""

    async def _uno():
        async with Client(servidor) as c:
            return await c.call_tool(nombre, args)

    return anyio.run(_uno)


def _lanzador_con_ruido(tmp_path: Path, leer: Path, ruido_previo: bool = False) -> Path:
    """Escribe un lanzador que registra ruido en stdout y sirve el servidor MCP."""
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
    %s
    from pathlib import Path
    servidor_mcp.servir(Carpetas.crear([Path(%r)], []))
"""
        % (
            str(Path(__file__).resolve().parent),
            "os.write(1, b\"ruido-previo\\n\")" if ruido_previo else "",
            str(leer),
        ),
        encoding="utf-8",
    )
    return lanzador


def _cliente_stdio(lanzador: Path, leer: Path):
    """Abre un Client(stdio) con el lanzador y devuelve (resultado, excepciones)."""

    async def _cliente():
        excepciones: list = []

        async def guardar(mensaje):
            if isinstance(mensaje, Exception):
                excepciones.append(mensaje)

        env = {**os.environ, "DOCINTAKE_SOFFICE": ""}
        async with Client(
            StdioServerParameters(command=sys.executable, args=[str(lanzador)], env=env),
            message_handler=guardar,
        ) as c:
            r = await c.call_tool("convertir", {"ruta": str(leer / "a.ruido")})
            await anyio.sleep(0.5)
            return r, excepciones

    return anyio.run(_cliente)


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


def test_descripcion_de_doctor_nombra_lo_que_diagnostica(tmp_path):
    srv = _servidor(tmp_path)
    doctor = next(t for t in anyio.run(lambda: _listar(srv)) if t.name == "doctor")
    for nombre in ("OCR", "LibreOffice", "7-Zip"):
        assert nombre in doctor.description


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

    lanzador = _lanzador_con_ruido(tmp_path, leer, ruido_previo=False)
    resultado, excepciones = _cliente_stdio(lanzador, leer)
    assert not resultado.is_error
    assert resultado.structured_content["estado"] == "ok"
    assert excepciones == []


def test_detector_de_ruido_detecta_basura_en_stdout(tmp_path):
    """Basura en stdout antes de servir: el detector la registra como excepcion."""
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.ruido").write_text("x", encoding="utf-8")

    lanzador = _lanzador_con_ruido(tmp_path, leer, ruido_previo=True)
    resultado, excepciones = _cliente_stdio(lanzador, leer)
    assert excepciones != []
    assert not resultado.is_error
    assert resultado.structured_content["estado"] == "ok"


def test_crear_servidor_no_toca_el_logger_raiz(tmp_path, monkeypatch):
    """crear_servidor con log_level=None no configura el logger raiz (no toca handlers ni nivel)."""
    from docintake.servidor_mcp import crear_servidor

    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    carpetas = Carpetas.crear([leer], [escribir])
    monkeypatch.setattr(logging.root, "handlers", [])
    nivel_antes = logging.root.level
    try:
        crear_servidor(carpetas)
        assert logging.root.handlers == []
        assert logging.root.level == nivel_antes
    finally:
        logging.root.setLevel(nivel_antes)


def test_servir_acota_el_logger_mcp(tmp_path, monkeypatch):
    """servir() pone logging.getLogger("mcp") en CRITICAL antes de run."""
    from docintake import servidor_mcp

    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    carpetas = Carpetas.crear([leer], [escribir])
    ejecutado = []

    def _falso_run(self, *a, **k):
        ejecutado.append(True)

    monkeypatch.setattr(servidor_mcp.MCPServer, "run", _falso_run)
    logger = logging.getLogger("mcp")
    nivel_antes = logger.level
    try:
        servidor_mcp.servir(carpetas)
        assert ejecutado
        assert logger.level == logging.CRITICAL
    finally:
        logger.setLevel(nivel_antes)


def test_destino_que_es_un_archivo_dice_la_causa_sin_la_ruta(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.txt").write_text("hola", encoding="utf-8")
    destino = escribir / "ocupado"
    destino.write_text("x", encoding="utf-8")
    r = _llamar(
        _servidor(leer, escribir),
        "convertir_carpeta",
        {"origen": str(leer), "destino": str(destino)},
    )
    assert r.is_error
    assert "file system error: " in r.content[0].text
    assert "ocupado" not in r.content[0].text


@pytest.mark.parametrize(
    ("error", "causa"),
    [
        (PermissionError(13, "Permission denied", "C:/secret/x"), "Permission denied"),
        (OSError(), "OSError"),
    ],
)
def test_error_del_sistema_de_archivos_llega_sin_ruta(tmp_path, monkeypatch, error, causa):
    def _falla(*_args):
        raise error

    monkeypatch.setattr(servidor_mcp, "convertir_carpeta_ruta", _falla)
    r = _llamar(_servidor(tmp_path), "convertir_carpeta", {"origen": "o", "destino": "d"})
    assert r.is_error
    assert f"file system error: {causa}" in r.content[0].text
    assert "secret" not in r.content[0].text


def _escribir_txts(leer: Path, nombres: list[str]) -> None:
    for n in nombres:
        (leer / n).write_text("contenido de " + n, encoding="utf-8")


def _zip_de_txts(leer: Path, nombres: list[str]) -> Path:
    import zipfile

    zip_path = leer / "archivo.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        for n in nombres:
            z.writestr(n, "contenido de " + n)
    return zip_path


def _progreso_por_mcp_async(srv, nombre: str, args: dict, cb):
    async def _uno():
        async with Client(srv, mode="legacy") as c:
            return await c.call_tool(nombre, args, progress_callback=cb)

    return anyio.run(_uno)


def test_progreso_por_mcp(tmp_path):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    _escribir_txts(leer, ["a.txt", "b.txt", "c.txt"])
    srv = _servidor(leer, escribir)

    notificaciones: list[tuple[int, int, str | None]] = []

    async def cb(progress: int, total: int, message: str | None) -> None:
        notificaciones.append((progress, total, message))

    r = _progreso_por_mcp_async(
        srv, "convertir_carpeta",
        {"origen": str(leer), "destino": str(escribir / "d")}, cb,
    )
    assert not r.is_error
    assert len(notificaciones) >= 1
    assert notificaciones[-1][:2] == (3, 3)
    assert all(m is None for _, _, m in notificaciones)

    # Igual para convertir_comprimido con un zip de 3 .txt.
    zip_path = _zip_de_txts(leer, ["a.txt", "b.txt", "c.txt"])
    notificaciones2: list[tuple[int, int, str | None]] = []

    async def cb2(progress: int, total: int, message: str | None) -> None:
        notificaciones2.append((progress, total, message))

    r2 = _progreso_por_mcp_async(
        srv, "convertir_comprimido",
        {"origen": str(zip_path), "destino": str(escribir / "d2")}, cb2,
    )
    assert not r2.is_error
    assert len(notificaciones2) >= 1
    assert notificaciones2[-1][:2] == (3, 3)
    assert all(m is None for _, _, m in notificaciones2)


def test_sin_token_no_hay_progreso(tmp_path):
    leer = tmp_path / "leer"
    escribir1 = tmp_path / "escribir1"
    escribir2 = tmp_path / "escribir2"
    leer.mkdir()
    escribir1.mkdir()
    escribir2.mkdir()
    _escribir_txts(leer, ["a.txt", "b.txt", "c.txt"])
    srv = _servidor(leer, escribir1)

    llegadas: list = []

    async def guardar(mensaje):
        llegadas.append(mensaje)

    async def _sin_token():
        async with Client(srv, mode="legacy", message_handler=guardar) as c:
            return await c.call_tool(
                "convertir_carpeta",
                {"origen": str(leer), "destino": str(escribir1 / "d")},
            )

    r_sin = anyio.run(_sin_token)
    progresos = [m for m in llegadas if isinstance(m, mcp_types.ProgressNotification)]
    assert progresos == []

    # Llamada con progreso a otro destino para comparar structured_content.
    srv2 = _servidor(leer, escribir2)

    notificaciones: list[tuple[int, int, str | None]] = []

    async def cb(progress: int, total: int, message: str | None) -> None:
        notificaciones.append((progress, total, message))

    async def _con_token():
        async with Client(srv2, mode="legacy") as c:
            return await c.call_tool(
                "convertir_carpeta",
                {"origen": str(leer), "destino": str(escribir2 / "d")},
                progress_callback=cb,
            )

    r_con = anyio.run(_con_token)
    assert not r_con.is_error
    assert len(notificaciones) >= 1
    assert notificaciones[-1][:2] == (3, 3)

    sin_sc = dict(r_sin.structured_content)
    con_sc = dict(r_con.structured_content)
    for d in (sin_sc, con_sc):
        d.pop("destino", None)
        d.pop("manifiesto", None)
    assert sin_sc == con_sc


def test_descripciones_en_ingles(tmp_path):
    srv = _servidor(tmp_path)
    herramientas = anyio.run(lambda: _listar(srv))
    esperados = {"convertir", "convertir_carpeta", "convertir_comprimido", "doctor"}
    assert {t.name for t in herramientas} == esperados
    for t in herramientas:
        desc = t.description or ""
        assert "Convierte" not in desc, t.name
        assert "devuelve" not in desc, t.name
        assert ("Convert" in desc) or ("Check" in desc), t.name


def test_candado_serializa_llamadas(tmp_path, monkeypatch):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    (leer / "a.txt").write_text("hola", encoding="utf-8")
    srv = _servidor(leer, escribir)

    estado = {"activas": 0, "maximo": 0}

    def falso(carpetas, ruta):
        estado["activas"] += 1
        estado["maximo"] = max(estado["maximo"], estado["activas"])
        import time

        time.sleep(0.2)
        estado["activas"] -= 1
        return {"documento": "x", "estado": "ok", "avisos": []}

    monkeypatch.setattr(servidor_mcp, "convertir_ruta", falso)

    async def _dos():
        async with Client(srv) as c, anyio.create_task_group() as tg:
            tg.start_soon(c.call_tool, "convertir", {"ruta": str(leer / "a.txt")})
            tg.start_soon(c.call_tool, "convertir", {"ruta": str(leer / "a.txt")})

    anyio.run(_dos)
    assert estado["maximo"] == 1


def test_servir_pone_lastResort_en_none(tmp_path, monkeypatch):
    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    carpetas = Carpetas.crear([leer], [escribir])

    import logging

    monkeypatch.setattr(logging, "lastResort", logging.lastResort)
    antes = logging.lastResort
    try:
        ejecutado = []

        def _falso_run(self, *a, **k):
            ejecutado.append(True)

        monkeypatch.setattr(servidor_mcp.MCPServer, "run", _falso_run)
        servidor_mcp.servir(carpetas)
        assert ejecutado
        assert logging.lastResort is None
    finally:
        logging.lastResort = antes


def test_convertir_no_bloquea_el_bucle(tmp_path, monkeypatch):
    import threading

    ident_bucle = []
    ident_convertir = []

    def falsa_convertir_ruta(carpetas, ruta):
        ident_convertir.append(threading.get_ident())
        return {"documento": "x", "estado": "ok", "avisos": []}

    monkeypatch.setattr(servidor_mcp, "convertir_ruta", falsa_convertir_ruta)

    leer = tmp_path / "leer"
    escribir = tmp_path / "escribir"
    leer.mkdir()
    escribir.mkdir()
    srv = _servidor(leer, escribir)

    async def _uno():
        async with Client(srv) as c:
            ident_bucle.append(threading.get_ident())
            return await c.call_tool("convertir", {"ruta": str(leer / "a.txt")})

    anyio.run(_uno)
    assert ident_convertir
    assert ident_bucle
    assert ident_convertir[0] != ident_bucle[0]
