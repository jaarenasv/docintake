"""Diagnostico del OCR: que componentes del sistema estan, cuales faltan y como instalarlos.

Solo lectura y sin red: busca los binarios (`tesseract`, `ocrmypdf`, Ghostscript) y los ejecuta con
`--version` / `--list-langs`, con lista de argumentos, sin shell, con tiempo maximo y stdin cerrado.
Es la unica implementacion de la deteccion: `ocr.ocr_disponible()` usa `_ghostscript()`,
`_listar_idiomas()` y `_falta_configs()` de aqui.

Codigos de `Diagnostico.codigo`: 0 todo bien; 1 falta algo obligatorio (tesseract, spa, eng,
ocrmypdf, y ghostscript si ocrmypdf es anterior a la 17); 2 solo falta `osd` (opcional: sin el, el
OCR no endereza paginas). Un ghostscript que no hace falta queda `opcional_falta` y no cambia el
codigo.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from docintake.aislamiento import _TASKKILL

EstadoComponente = Literal["ok", "falta", "opcional_falta"]
Sistema = Literal["linux", "macos", "windows", "otro"]

_SISTEMAS: tuple[str, ...] = ("linux", "macos", "windows", "otro")
_SEGUNDOS = 10  # por cada ejecucion de un binario del diagnostico
_CABECERA = "List of available languages"
# Configs de Tesseract que OCRmyPDF pasa siempre (`... hocr txt`); Tesseract los busca en
# <tessdata>/configs.
_CONFIGS_OCRMYPDF = ("hocr", "txt")

# Comandos de instalacion sugeridos (datos, no logica). Linux y macOS: un solo comando instala todo
# (el paquete ocrmypdf de apt trae Ghostscript). Windows: el script oficial y su equivalente manual.
COMANDO_LINUX = (
    "sudo apt-get install -y tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng "
    "tesseract-ocr-osd ocrmypdf"
)
COMANDO_MACOS = "brew install tesseract tesseract-lang ocrmypdf ghostscript"
SCRIPT_WINDOWS = r"powershell -ExecutionPolicy Bypass -File scripts\instalar-ocr.ps1"
# Quien instalo desde PyPI no tiene scripts/: la CLI muestra de donde bajar el script de su version.
URL_SCRIPT_WINDOWS = (
    "https://raw.githubusercontent.com/jaarenasv/docintake/v{version}/scripts/instalar-ocr.ps1")
MANUAL_WINDOWS = {
    "tesseract": "winget install UB-Mannheim.TesseractOCR",
    "spa": "download spa.traineddata from the tesseract-ocr/tessdata repository into the "
    "tessdata folder",
    "eng": "winget install UB-Mannheim.TesseractOCR",
    "osd": "winget install UB-Mannheim.TesseractOCR",
    "ocrmypdf": "pip install --user ocrmypdf",
    "ghostscript": "install Ghostscript (64-bit) from https://ghostscript.com/releases/gsdnld.html",
}

_COMPONENTES = ("tesseract", "spa", "eng", "osd", "ocrmypdf", "ghostscript")
_OBLIGATORIOS = frozenset({"tesseract", "spa", "eng", "ocrmypdf", "ghostscript"})

# Herramientas adicionales que solo se informan (no cambian el codigo de salida)
_HERRAMIENTAS = ("libreoffice", "7zip")
_COMANDOS_HERRAMIENTAS = {
    "linux": {
        "libreoffice": "sudo apt-get install libreoffice-writer-nogui",
        "7zip": "sudo apt-get install 7zip 7zip-rar",
    },
    "macos": {"libreoffice": "brew install --cask libreoffice", "7zip": "brew install sevenzip"},
    "windows": {
        "libreoffice": "winget install TheDocumentFoundation.LibreOffice",
        "7zip": "winget install 7zip.7zip",
    },
}


@dataclass(frozen=True)
class Componente:
    nombre: str
    estado: EstadoComponente
    detalle: str
    comando: str | None


@dataclass(frozen=True)
class Diagnostico:
    componentes: tuple[Componente, ...]
    codigo: int
    sistema: Sistema

    def to_json(self) -> dict:
        return {
            "codigo": self.codigo,
            "sistema": self.sistema,
            "componentes": [asdict(c) for c in self.componentes],
        }


def _en_windows() -> bool:
    return os.name == "nt"


def _sistema() -> Sistema:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "otro"


def _comando(sistema: str, nombre: str) -> str | None:
    if sistema == "linux":
        return COMANDO_LINUX
    if sistema == "macos":
        return COMANDO_MACOS
    if sistema == "windows":
        return f"{SCRIPT_WINDOWS}  (or manually: {MANUAL_WINDOWS[nombre]})"
    return None


def _ejecutar(args: list[str], segundos: float) -> str | None:
    """stdout+stderr si el binario termina bien dentro del plazo; None si no arranca, falla o cuelga
    (en ese caso se mata, en Windows con su arbol: un .cmd deja hijos que retienen las tuberias)."""
    try:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace",
        )  # fmt: skip
    except (OSError, ValueError):
        return None
    try:
        salida, error = proc.communicate(timeout=segundos)
    except BaseException as e:
        _matar(proc)
        if isinstance(e, subprocess.TimeoutExpired):
            return None
        raise
    if proc.returncode != 0:
        return None
    return (salida or "") + (error or "")


def _matar(proc: subprocess.Popen) -> None:
    if _en_windows():
        try:
            subprocess.run(
                [_TASKKILL, "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def _listar_idiomas(segundos: float) -> frozenset[str] | None:
    """Lineas de `tesseract --list-langs` (cabecera incluida) con el PATH actual, o None si
    tesseract no esta, falla o no responde a tiempo."""
    tesseract = shutil.which("tesseract")
    if tesseract is None:
        return None
    salida = _ejecutar([tesseract, "--list-langs"], segundos)
    if salida is None:
        return None
    return frozenset(linea.strip() for linea in salida.splitlines())


def _clave_version(carpeta: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", carpeta.name))


def _ghostscript_en_path() -> str | None:
    """En Windows solo `gswin64c`: es el unico nombre que ejecuta ocrmypdf ("gswin32c is not
    supported"); fuera de Windows, `gs`."""
    return shutil.which("gswin64c" if _en_windows() else "gs")


def _ghostscript_no_usable() -> str | None:
    """En Windows, un Ghostscript en el PATH que ocrmypdf no ejecuta (`gswin32c` o `gs`)."""
    if not _en_windows():
        return None
    return shutil.which("gswin32c") or shutil.which("gs")


def _ghostscript_program_files() -> str | None:
    """El `gswin64c.exe` mas nuevo bajo `%ProgramFiles%\\gs\\gs*\\bin`, o None.

    Alli lo deja el instalador oficial y alli lo busca tambien ocrmypdf en Windows."""
    base = os.environ.get("ProgramFiles")
    if not base:
        return None
    try:
        candidatos = [
            c for c in (Path(base) / "gs").glob("gs*") if (c / "bin" / "gswin64c.exe").is_file()
        ]
    except OSError:
        return None
    if not candidatos:
        return None
    return str(max(candidatos, key=_clave_version) / "bin" / "gswin64c.exe")


def _ghostscript() -> str | None:
    """Ruta del Ghostscript que ocrmypdf ejecutara: `gs` en el PATH; en Windows solo `gswin64c`, en
    el PATH o, si no, el mas nuevo de `%ProgramFiles%\\gs` (ocrmypdf tambien lo busca ahi)."""
    ruta = _ghostscript_en_path()
    if ruta is None and _en_windows():
        ruta = _ghostscript_program_files()
    return ruta


def _primera_linea(texto: str) -> str:
    return next((linea.strip() for linea in texto.splitlines() if linea.strip()), "")


def _version_sin_ghostscript(texto: str) -> bool:
    """True si la primera version de ocrmypdf en `texto` es >= 17.0.0 final.

    `17.0.0b1` (o a/rc de la 17.0.0) da False; texto vacio o sin version, False."""
    m = re.search(r"\d+(?:\.\d+)*", texto)
    if not m:
        return False
    mayor, *resto = (int(n) for n in m.group(0).split("."))
    if mayor != 17 or any(resto):
        return mayor >= 17
    return re.match(r"(?:a|b|rc)\d", texto[m.end():]) is None  # previa de la 17.0.0


def _binario(nombre: str, ruta: str | None) -> tuple[bool, str]:
    if ruta is None:
        return False, f"{nombre} not found in PATH"
    salida = _ejecutar([ruta, "--version"], _SEGUNDOS)
    if salida is None:
        return False, f"{ruta} does not answer --version"
    version = _primera_linea(salida)
    return True, f"{ruta} ({version})" if version else ruta


def _carpeta_tessdata(idiomas: frozenset[str]) -> str | None:
    for linea in idiomas:
        if linea.startswith(_CABECERA):
            m = re.search(r'"(.+)"', linea)
            if m:
                return m.group(1)
    return os.environ.get("TESSDATA_PREFIX") or None


def _falta_configs(idiomas: frozenset[str]) -> str | None:
    """Detalle si la carpeta tessdata en uso no tiene `configs/hocr` o `configs/txt`.

    Tambien vale su equivalente en `tessconfigs/`. None si los tiene o si la carpeta no se conoce
    (sin ruta en la cabecera ni TESSDATA_PREFIX: Tesseract usa la suya de compilacion). OCRmyPDF
    ejecuta Tesseract con esos configs; sin ellos Tesseract no produce nada y todo OCR termina en
    `ocr_fallido`. Lo comparten `diagnosticar_ocr()` y `ocr_disponible()`."""
    carpeta = _carpeta_tessdata(idiomas)
    if not carpeta:
        return None
    # Tesseract busca cada config en <tessdata>/configs y, si no esta, en <tessdata>/tessconfigs.
    faltan = [
        f"configs/{n}"
        for n in _CONFIGS_OCRMYPDF
        if not any((Path(carpeta) / sub / n).is_file() for sub in ("configs", "tessconfigs"))
    ]
    if not faltan:
        return None
    return (
        f"{carpeta} has no {' or '.join(faltan)} (ocrmypdf needs them): copy the configs folder "
        "from"
        " the Tesseract install into it"
    )


_VARIABLES = {"libreoffice": "DOCINTAKE_SOFFICE", "7zip": "DOCINTAKE_7Z"}


def _herramienta(nombre: str, ruta: str | None, argumentos: list[str]) -> tuple[bool, str]:
    if ruta is None:
        variable = _VARIABLES.get(nombre)
        valor = os.environ.get(variable) if variable else None
        if valor and not os.path.isabs(valor):
            return False, f"{variable} ignored: not an absolute path"
        if nombre == "libreoffice":
            return False, "LibreOffice (soffice) not found"
        return False, "7-Zip (7z, 7zz or NanaZipC) not found"
    salida = _ejecutar([ruta, *argumentos], _SEGUNDOS)
    if salida is None:
        return True, f"{ruta} (version unknown)"
    primera = _primera_linea(salida)
    if primera:
        return True, f"{ruta} ({primera})"
    return True, ruta


def _tesseract_en_programas_windows() -> str | None:
    """Ruta de `tesseract.exe` en `%ProgramFiles%\\Tesseract-OCR` o
    `%LOCALAPPDATA%\\Programs\\Tesseract-OCR`, o None si no esta definida la variable ni existe."""
    for variable, sub in (("ProgramFiles", ""), ("LOCALAPPDATA", "Programs")):
        base = os.environ.get(variable)
        if not base:
            continue
        carpeta = Path(base) / sub / "Tesseract-OCR"
        if (carpeta / "tesseract.exe").is_file():
            return str(carpeta)
    return None


def diagnosticar_ocr(*, sistema: str | None = None) -> Diagnostico:
    """Estado de cada componente del OCR y el comando para instalar lo que falta.

    `sistema` (linux | macos | windows | otro) solo cambia los comandos sugeridos; por defecto, el
    detectado. Pensado para pruebas."""
    if sistema is None:
        sistema = _sistema()
    elif sistema not in _SISTEMAS:
        raise ValueError(f"sistema desconocido: {sistema!r} (use {', '.join(_SISTEMAS)})")

    estados: dict[str, tuple[bool, str]] = {}

    ok, detalle = _binario("tesseract", shutil.which("tesseract"))
    fuera_del_path = _tesseract_en_programas_windows() if not ok and _en_windows() else None
    if fuera_del_path:
        detalle = f"installed in {fuera_del_path} but not in PATH"
    idiomas: frozenset[str] | None = None
    if ok:
        idiomas = _listar_idiomas(_SEGUNDOS)
        if idiomas is None:
            ok, detalle = False, f"{detalle}: --list-langs failed or timed out"
        elif not any(linea.startswith(_CABECERA) for linea in idiomas):
            ok, detalle, idiomas = False, f"{detalle}: unexpected --list-langs output", None
        elif (sin_configs := _falta_configs(idiomas)) is not None:
            ok, detalle = False, sin_configs
    estados["tesseract"] = (ok, detalle)

    carpeta = _carpeta_tessdata(idiomas) if idiomas is not None else None
    for idioma in ("spa", "eng", "osd"):
        if idiomas is None:
            estados[idioma] = (False, "tesseract is not usable")
        elif idioma in idiomas:
            estados[idioma] = (True, "installed")
        elif carpeta:
            estados[idioma] = (False, f"{idioma}.traineddata not found in {carpeta}")
        else:
            estados[idioma] = (False, f"{idioma}.traineddata not installed")

    estados["ocrmypdf"] = _binario("ocrmypdf", shutil.which("ocrmypdf"))

    ruta_gs = _ghostscript()
    if ruta_gs is None and _en_windows():
        otro = _ghostscript_no_usable()
        if otro:
            ok, detalle = False, f"found {otro}, but ocrmypdf only runs the 64-bit gswin64c"
        else:
            ok, detalle = False, "gswin64c not found in PATH nor in %ProgramFiles%\\gs"
    else:
        ok, detalle = _binario("gs", ruta_gs)
    if ok and ruta_gs is not None and _ghostscript_en_path() is None:
        detalle += f"; not in PATH, found in {Path(ruta_gs).parent} (ocrmypdf looks there too)"
    estados["ghostscript"] = (ok, detalle)

    # Con ocrmypdf 17 o posterior, Ghostscript no hace falta: solo se informa. La version se
    # consulta aparte (en el detalle va junto a la ruta, que tambien puede llevar numeros).
    gs_opcional = False
    ruta_ocrmypdf = shutil.which("ocrmypdf")
    if not ok and estados["ocrmypdf"][0] and ruta_ocrmypdf is not None:
        gs_opcional = _version_sin_ghostscript(_ejecutar([ruta_ocrmypdf, "--version"], _SEGUNDOS)
                                               or "")
        if gs_opcional:
            estados["ghostscript"] = (False, f"{detalle}; not needed with ocrmypdf 17 or newer")

    componentes = []
    for nombre in _COMPONENTES:
        ok, detalle = estados[nombre]
        comando = None if ok else _comando(sistema, nombre)
        if ok:
            estado: EstadoComponente = "ok"
        elif nombre == "ghostscript" and gs_opcional:
            estado, comando = "opcional_falta", None
        else:
            estado = "falta" if nombre in _OBLIGATORIOS else "opcional_falta"
        if nombre == "tesseract" and fuera_del_path:
            comando = f"add {fuera_del_path} to PATH"
        componentes.append(Componente(nombre, estado, detalle, comando))

    if any(c.estado == "falta" for c in componentes):
        codigo = 1
    elif any(c.nombre == "osd" and c.estado == "opcional_falta" for c in componentes):
        codigo = 2
    else:
        codigo = 0
    return Diagnostico(tuple(componentes), codigo, sistema)  # type: ignore[arg-type]


def diagnosticar(*, sistema: str | None = None) -> Diagnostico:
    """Diagnostico del OCR mas LibreOffice y 7-Zip (estos no cambian el codigo de salida)."""
    base = diagnosticar_ocr(sistema=sistema)
    componentes = list(base.componentes)
    for nombre in _HERRAMIENTAS:
        if nombre == "libreoffice":
            from docintake.formatos.legado import buscar_soffice
            ruta = buscar_soffice()
            ok, detalle = _herramienta(nombre, ruta, ["--headless", "--version"])
        else:
            from docintake.comprimidos import buscar_7zip
            ruta = buscar_7zip()
            ok, detalle = _herramienta(nombre, ruta, [])
        estado: EstadoComponente = "ok" if ok else "opcional_falta"
        comando = None if ok else _COMANDOS_HERRAMIENTAS.get(base.sistema, {}).get(nombre)
        componentes.append(Componente(nombre, estado, detalle, comando))
    return Diagnostico(tuple(componentes), base.codigo, base.sistema)
