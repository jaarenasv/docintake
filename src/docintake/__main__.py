"""`python -m docintake doctor [--json]`: diagnostico del OCR, e informa LibreOffice y 7-Zip.

LibreOffice y 7-Zip no cambian el codigo de salida. Codigo de salida de `doctor` =
`Diagnostico.codigo` (0 ok, 1 falta algo obligatorio, 2 solo falta osd); uso incorrecto = 64.

`python -m docintake convertir <archivo|carpeta|comprimido> --salida <dir> [--json] [--silencioso]`:
una linea por archivo con estado, ruta y avisos. Sale con 0 si todo quedo `ok` o `parcial`, 1 si no,
64 si la entrada o la salida no sirven.

`python -m docintake trocear <archivo.md> [--max-caracteres N] [--solape N] [--json]`: corta el
Markdown en trozos con procedencia. Con `--json` imprime una lista de objetos
`{"indice", "texto", "refs", "inicio", "fin"}`; sin `--json`, una linea por trozo,
`<indice>  <inicio>-<fin>  <refs separadas por coma>`, sin el texto del documento. Sale con 0 si
todo salio bien, 1 si no se pudo leer el archivo o no es UTF-8, 64 de uso incorrecto.

`python -m docintake mcp --leer <carpeta> [--leer ...] [--escribir <carpeta> ...]`: servidor MCP
por stdio con las herramientas convertir, convertir_carpeta, convertir_comprimido y doctor.
--leer es obligatorio. El SDK se importa solo al entrar en este subcomando (extra mcp)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
from pathlib import Path

from docintake import (
    Limites,
    __version__,
    convertir,
    convertir_carpeta,
    convertir_comprimido,
    trocear,
)
from docintake import _temporales
from docintake._saneado import visible as _visible
from docintake._temporales import borrar_vivas
from docintake.deteccion import COMPRIMIDOS, detectar_tipo, es_comprimido_por_firma
from docintake.doctor import SCRIPT_WINDOWS, URL_SCRIPT_WINDOWS, Diagnostico, diagnosticar

_EX_USAGE = 64
_ETIQUETA = {"ok": "[ok]", "falta": "[missing]", "opcional_falta": "[optional]"}


def _descarga_windows() -> list[str]:
    """Comandos para bajar y ejecutar el script de esta version (los mismos que el README; Windows
    PowerShell 5.1 necesita TLS 1.2 y -UseBasicParsing)."""
    url = URL_SCRIPT_WINDOWS.format(version=__version__)
    return [
        "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol"
        " -bor [Net.SecurityProtocolType]::Tls12",
        f"Invoke-WebRequest -UseBasicParsing -Uri {url} -OutFile instalar-ocr.ps1",
        r"powershell -ExecutionPolicy Bypass -File .\instalar-ocr.ps1",
    ]


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse sale con 2; aqui un uso incorrecto es 64
        self.print_usage(sys.stderr)
        self.exit(_EX_USAGE, f"{self.prog}: error: {message}\n")


def _texto(d: Diagnostico) -> str:
    ancho = max(len(c.nombre) for c in d.componentes)
    lineas = [f"{_ETIQUETA[c.estado]:<10} {c.nombre:<{ancho}}  {c.detalle}" for c in d.componentes]
    comandos = list(dict.fromkeys(c.comando for c in d.componentes if c.comando))
    if comandos:
        # En Windows cada comando es "<script>  (or manually: <manual>)":
        # el script se muestra una sola vez.
        manuales: list[str] = []
        sueltos: list[str] = []
        for cmd in comandos:
            cabeza, sep, resto = cmd.partition("  (or manually: ")
            if cabeza == SCRIPT_WINDOWS and sep:
                manuales.append(resto.removesuffix(")"))
            else:
                sueltos.append(cmd)
        manuales = list(dict.fromkeys(manuales))
        lineas += ["", "To install:"]
        if manuales:
            lineas += [
                "  Download the installer script for this version, read it, then run it "
                "(PowerShell):",
                *(f"    {c}" for c in _descarga_windows()),
                f"  From a clone of the repository: {SCRIPT_WINDOWS}",
                "Or manually:",
                *(f"  {m}" for m in manuales),
            ]
        lineas += [f"  {cmd}" for cmd in sueltos]
    return "\n".join(lineas)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m docintake")
    sub = p.add_subparsers(dest="comando", required=True, metavar="{doctor,convertir,trocear,mcp}")
    doc = sub.add_parser(
        "doctor",
        help="check the OCR components, LibreOffice and 7-Zip, and show how to install "
        "what is missing",
    )
    doc.add_argument("--json", action="store_true", help="print the diagnosis as JSON")
    conv = sub.add_parser("convertir", help="convert a file, archive or folder to Markdown")
    conv.add_argument("entrada", type=Path, help="file, archive or folder to convert")
    conv.add_argument("--salida", type=Path, required=True, help="output folder for the .md files")
    conv.add_argument(
        "--json", action="store_true",
        help="print the result (file) or the manifest (folder/archive) as JSON")
    conv.add_argument("--metadatos", choices=["ninguno", "basicos", "completos"], default="basicos",
                      help="document metadata mode (default: basicos)")
    conv.add_argument("--silencioso", action="store_true", help="do not show progress")
    tro = sub.add_parser("trocear", help="cut a Markdown file into chunks with provenance")
    tro.add_argument("entrada", type=Path, help="Markdown file to chunk")
    tro.add_argument("--max-caracteres",
                     type=int, default=2000, help="max characters per chunk (default: 2000)")
    tro.add_argument("--solape", type=int, default=200,
                     help="overlap between chunks (default: 200)")
    tro.add_argument("--json", action="store_true", help="print the chunks as JSON")

    mcp = sub.add_parser("mcp", help="run the MCP server over stdio")
    mcp.add_argument("--leer", action="append", type=Path, required=True,
                     help="folder allowed for reading (repeatable)")
    mcp.add_argument("--escribir", action="append", type=Path,
                     help="folder allowed for writing (repeatable)")
    return p


def _json(obj: object, *, ordenar: bool = False) -> str:
    """JSON con todo lo no ASCII escapado: sirve en cualquier codificacion de consola."""
    return json.dumps(obj, ensure_ascii=True, indent=2, sort_keys=ordenar)


def _linea(estado: str, ruta: str, avisos: list[str]) -> str:
    return _visible(f"{estado:<13}{ruta}" + (f"  {', '.join(avisos)}" if avisos else ""))


def _error(mensaje: str) -> int:
    print(f"python -m docintake: error: {_visible(mensaje)}", file=sys.stderr)
    return _EX_USAGE


def _escribir(ruta: Path, texto: str) -> None:
    tmp = ruta.with_name(f".{ruta.name}.tmp")
    try:
        tmp.write_text(texto, encoding="utf-8", newline="\n")
        os.replace(tmp, ruta)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _mostrar_manifiesto(manifiesto: dict, como_json: bool) -> int:
    """Imprime el manifiesto (JSON o lineas) y devuelve el codigo (0 si todo ok/parcial)."""
    archivos = manifiesto["archivos"]
    if como_json:
        print(_json(manifiesto, ordenar=True))
    else:
        for ruta in sorted(archivos):
            e = archivos[ruta]
            print(_linea(e["estado"], ruta, list(e["avisos"])))
    return 0 if all(e["estado"] in ("ok", "parcial") for e in archivos.values()) else 1


def _es_comprimido(ruta: Path) -> bool:
    """zip, rar, 7z, tar, gz o bz2, segun la firma y el contenido.

    Un .docx tambien empieza con PK: si la firma coincide se mira el archivo entero (hasta el tope
    de comprimidos; uno mas grande lo rechaza `convertir_comprimido`)."""
    with ruta.open("rb") as f:
        cabecera = f.read(512)
        if not es_comprimido_por_firma(cabecera):
            return False
        if ruta.stat().st_size > Limites().comprimido_entrada_bytes:
            return True
        f.seek(0)
        return detectar_tipo(f.read(), ruta.suffix.lower()) in COMPRIMIDOS


@contextlib.contextmanager
def _progreso(silencioso: bool):
    """Entrega una funcion de progreso o None si no hay terminal o modo silencioso."""
    escribio = False
    roto = False
    devnull = None
    stderr_original = sys.stderr

    def progreso(hechos: int, total: int) -> None:
        nonlocal escribio, roto, devnull
        if roto:
            return
        escribio = True
        try:
            sys.stderr.write(f"\r[{hechos}/{total}]")
            sys.stderr.flush()
        except OSError:
            roto = True
            if devnull is None:
                devnull = open(os.devnull, "w", encoding="utf-8")
                sys.stderr = devnull

    if silencioso or not sys.stderr.isatty():
        yield None
    else:
        try:
            yield progreso
        finally:
            if sys.stderr is not stderr_original:
                sys.stderr = stderr_original
                if devnull is not None:
                    devnull.close()
            if escribio and not roto:
                try:
                    sys.stderr.write("\n")
                except OSError:
                    pass


def _convertir(args: argparse.Namespace) -> int:
    """0 si todo salio `ok` o `parcial`, 1 si no; 64 si la entrada o la salida no sirven."""
    entrada, salida = args.entrada, args.salida
    if salida.exists() and not salida.is_dir():
        return _error(f"--salida is not a folder: {salida}")

    if entrada.is_file():
        try:
            comprimido = _es_comprimido(entrada)
        except OSError as e:
            print(
                f"python -m docintake: error: cannot read {_visible(str(entrada))}: {e.strerror}",
                file=sys.stderr)
            return 1
        if comprimido:
            try:
                with _progreso(args.silencioso) as progreso:
                    manifiesto = convertir_comprimido(
                        entrada, salida, metadatos=args.metadatos, progreso=progreso
                    )
            except ValueError as e:
                return _error(str(e))
            except OSError as e:
                return _error(f"cannot use {salida}: {e.strerror}")
            return _mostrar_manifiesto(manifiesto, args.json)
        try:
            r = convertir(entrada, entrada.name, metadatos=args.metadatos)
        except OSError as e:
            print(
                f"python -m docintake: error: cannot read {_visible(str(entrada))}: {e.strerror}",
                file=sys.stderr)
            return 1
        md = salida / f"{entrada.name}.md"
        try:
            if r.estado in ("ok", "parcial"):
                salida.mkdir(parents=True, exist_ok=True)
                _escribir(md, r.markdown)
            elif md.is_file():
                md.unlink()  # un .md de una corrida anterior ya no corresponde a este archivo
        except OSError as e:
            return _error(f"cannot write {md}: {e.strerror}")
        if args.json:
            datos = r.to_json()
            datos.pop("markdown", None)
            print(_json(datos))
        else:
            print(_linea(r.estado, entrada.name, list(r.avisos)))
        return 0 if r.estado in ("ok", "parcial") else 1

    if not entrada.is_dir():
        return _error(f"not a file, archive or folder: {entrada}")

    try:
        with _progreso(args.silencioso) as progreso:
            manifiesto = convertir_carpeta(
                entrada, salida, metadatos=args.metadatos, progreso=progreso
            )
    except ValueError as e:
        return _error(str(e))
    except OSError as e:
        return _error(f"cannot use {salida}: {e.strerror}")

    return _mostrar_manifiesto(manifiesto, args.json)


def _trocear(args: argparse.Namespace) -> int:
    """Corta un archivo Markdown en trozos con procedencia y los imprime."""
    entrada: Path = args.entrada
    if not entrada.is_file():
        return _error(f"no such file: {entrada}")
    try:
        texto = entrada.read_bytes().decode("utf-8-sig")
    except OSError as e:
        mensaje = f"cannot read {entrada}: {e.strerror}"
        print(f"python -m docintake: error: {_visible(mensaje)}", file=sys.stderr)
        return 1
    except UnicodeDecodeError:
        mensaje = f"not UTF-8 text: {entrada}"
        print(f"python -m docintake: error: {_visible(mensaje)}", file=sys.stderr)
        return 1
    try:
        trozos = trocear(texto, max_caracteres=args.max_caracteres, solape=args.solape)
    except ValueError:
        return _error("--max-caracteres must be at least 1 and --solape between 0 and"
                      " --max-caracteres // 2")
    if args.json:
        campos = ("indice", "texto", "refs", "inicio", "fin")
        print(_json([{c: getattr(t, c) for c in campos} for t in trozos]))
    else:
        for t in trozos:
            print(_visible(f"{t.indice}  {t.inicio}-{t.fin}  {', '.join(t.refs)}"))
    return 0


def main(argv: list[str] | None = None) -> int:
    for flujo in (sys.stdout, sys.stderr):
        # una consola o un redirect en cp1252 no tumba la salida por un nombre con otros caracteres
        try:
            flujo.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    args = _parser().parse_args(argv)
    if args.comando == "convertir":
        return _convertir(args)
    if args.comando == "trocear":
        return _trocear(args)
    if args.comando == "mcp":
        return _mcp(args)
    d = diagnosticar()
    if args.json:
        print(_json(d.to_json()))
    else:
        print(_texto(d))
    return d.codigo


def _mcp(args: argparse.Namespace) -> int:
    """Ejecuta el servidor MCP por stdio.

    Primero valida las carpetas con `Carpetas.crear` (ValueError -> error 64) y solo despues
    importa el SDK de MCP (dentro del try/except ModuleNotFoundError -> error 1, sin traceback).
    """
    from docintake.herramientas_mcp import Carpetas

    try:
        carpetas = Carpetas.crear(args.leer, args.escribir or [])
    except ValueError as e:
        return _error(str(e))
    try:
        from docintake import servidor_mcp
    except ModuleNotFoundError as e:
        if e.name != "mcp" and not (e.name or "").startswith("mcp."):
            raise
        print(
            'python -m docintake: error: the MCP server needs the extra: '
            'pip install "docintake[mcp]"',
            file=sys.stderr,
        )
        return 1
    # El hilo que lee stdin no se puede cancelar: asyncio solo cancela la tarea
    # principal al llegar SIGINT y queda esperando ese hilo, por lo que nunca se
    # alcanza el except KeyboardInterrupt. Se instala un manejador propio que
    # termina el proceso con codigo 130.
    anterior = None
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:

        def salir(numero, marco):
            # os._exit no corre los finally que terminan los hijos aislados y borran las
            # carpetas de trabajo.
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                borrar_vivas()
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                sys.stdout.flush()
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                sys.stderr.flush()
            os._exit(130)

        anterior = signal.signal(signal.SIGINT, salir)
    # Los workers y los hijos aislados que se lancen desde ahora ignoran SIGINT.
    _temporales.servidor = True
    try:
        servidor_mcp.servir(carpetas)
    except KeyboardInterrupt:
        return 130
    finally:
        _temporales.servidor = False
        if anterior is not None:
            signal.signal(signal.SIGINT, anterior)
    return 0


if __name__ == "__main__":
    sys.exit(main())
