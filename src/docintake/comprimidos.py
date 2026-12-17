"""Motor de extraccion seguro de comprimidos (zip, rar, 7z).

Corre dentro de un proceso hijo aislado. Valida todo el listado antes de escribir, no sigue
enlaces, limita tamano y cantidad, y rechaza entradas cifradas o peligrosas. Tras extraer con
7-Zip revisa lo que quedo en disco, por si el listado mintio.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from docintake.formatos.legado import _en_path
from docintake.tipos import Limites

_SIN_CLAVE = "docintake-sin-clave"  # contrasena falsa: 7-Zip nunca la pide por consola
_BLOQUE = 64 * 1024

_RE_LETRA_UNIDAD = re.compile(r"^[A-Za-z]:")
_RE_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MODOS_PELIGROSOS = {0o120000, 0o020000, 0o060000, 0o010000, 0o140000}
_ERRORES_ZIP = (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError, zlib.error, EOFError)


@dataclass(frozen=True)
class Extraccion:
    """Resultado de la extraccion.

    archivos: rutas relativas con "/" de los archivos extraidos validos, ordenadas.
    omitidos: ruta -> aviso por entrada que no se entrega.
    aviso: falla de todo el comprimido; si no es None, `destino` queda vacio.
    """

    archivos: list[str]
    omitidos: dict[str, str]
    aviso: str | None


class _Falla(Exception):
    """Falla de todo el comprimido; lleva el aviso."""


def buscar_7zip() -> str | None:
    """Busca 7-Zip: `DOCINTAKE_7Z` (vacia = ninguno); en Windows `NanaZipC` en el PATH y
    `7-Zip\\7z.exe` en Program Files; despues `7zz` y `7z` en el PATH. Una `DOCINTAKE_7Z` que no es
    ruta absoluta se ignora (como si no hubiera 7-Zip): no se resuelve contra el directorio actual."""
    elegido = os.environ.get("DOCINTAKE_7Z")
    if elegido is not None:
        return elegido if elegido and os.path.isabs(elegido) else None
    if os.name == "nt":
        ruta = _en_path("NanaZipC")
        if ruta:
            return ruta
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            raiz = os.environ.get(var)
            if raiz and os.path.isabs(raiz):
                ruta = os.path.join(raiz, "7-Zip", "7z.exe")
                if os.path.isfile(ruta):
                    return ruta
    for nombre in ("7zz", "7z"):
        ruta = _en_path(nombre)
        if ruta:
            return ruta
    return None


_RESERVADOS = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{d}{n}" for d in ("com", "lpt") for n in [*"0123456789", "¹", "²", "³"]}
)


def _es_reservado(parte: str) -> bool:
    """Nombre de dispositivo de Windows (`NUL`, `com1.txt`, `Aux .pdf`): escribirlo va al dispositivo.
    Se rechaza en todos los sistemas para que un comprimido de el mismo resultado en todos."""
    return parte.split(".", 1)[0].rstrip(" .").casefold() in _RESERVADOS


def _ruta_segura(nombre: str) -> str | None:
    """Ruta relativa limpia con "/", o None si es insegura."""
    nombre = nombre.replace("\\", "/")
    if nombre.startswith("/") or _RE_LETRA_UNIDAD.match(nombre) or _RE_CONTROL.search(nombre):
        return None
    limpias: list[str] = []
    for parte in nombre.split("/"):
        if parte in ("", "."):
            continue
        if parte == ".." or ":" in parte or parte.endswith((".", " ")) or _es_reservado(parte):
            return None
        limpias.append(parte)
    return "/".join(limpias) or None


def _es_junction(ruta: Path) -> bool:
    return hasattr(os.path, "isjunction") and os.path.isjunction(ruta)


def _vaciar(destino: Path) -> None:
    """Borra el contenido de `destino` y deja la carpeta. Un enlace se borra a si mismo,
    nunca lo que apunta."""
    for hijo in destino.iterdir():
        try:
            if _es_junction(hijo):
                os.rmdir(hijo)
            elif hijo.is_symlink() or not hijo.is_dir():
                hijo.unlink()
            else:
                shutil.rmtree(hijo)
        except OSError:
            pass


def _plazo(fin: float) -> None:
    if time.monotonic() > fin:
        raise _Falla("tiempo")


def extraer(datos: bytes, tipo: str, destino: Path, trabajo: Path, limites: Limites, fin: float) -> Extraccion:
    """Extrae `datos` (tipo "zip", "rar" o "7z") en `destino`. `trabajo` es una carpeta privada
    para el comprimido de entrada; `fin` es un plazo absoluto de `time.monotonic()`."""
    destino.mkdir(parents=True, exist_ok=True)
    trabajo.mkdir(parents=True, exist_ok=True)
    try:
        if tipo not in ("zip", "rar", "7z"):
            raise _Falla("comprimido_corrupto")
        if len(datos) > limites.comprimido_entrada_bytes:
            raise _Falla("comprimido_demasiado_grande")
        if tipo == "zip":
            archivos, omitidos = _extraer_zip(datos, destino, limites, fin)
        else:
            archivos, omitidos = _extraer_con_7zip(datos, tipo, destino, trabajo, limites, fin)
    except _Falla as falla:
        _vaciar(destino)
        return Extraccion([], {}, str(falla))
    return Extraccion(sorted(archivos), omitidos, None)


def _aceptar(ruta: str, tamano: int, vistos: set[str], omitidos: dict[str, str],
             total: list[int], limites: Limites) -> bool:
    """Cuenta una entrada valida. Devuelve False si es un nombre duplicado (se omite)."""
    if ruta.casefold() in vistos:
        omitidos[ruta] = "nombre_duplicado"
        return False
    vistos.add(ruta.casefold())
    if len(vistos) > limites.comprimido_archivos:
        raise _Falla("demasiados_archivos")
    total[0] += tamano
    if total[0] > limites.comprimido_bytes:
        raise _Falla("comprimido_demasiado_grande")
    return True


# --- zip: biblioteca estandar, sin programa externo ---------------------------------------------


def _extraer_zip(datos: bytes, destino: Path, limites: Limites, fin: float) -> tuple[list[str], dict[str, str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            return _extraer_zip_abierto(z, destino, limites, fin)
    except _ERRORES_ZIP as e:
        raise _Falla("comprimido_corrupto") from e


def _extraer_zip_abierto(z: zipfile.ZipFile, destino: Path, limites: Limites,
                         fin: float) -> tuple[list[str], dict[str, str]]:
    validas: list[tuple[zipfile.ZipInfo, str]] = []
    vistos: set[str] = set()
    omitidos: dict[str, str] = {}
    total = [0]
    for info in z.infolist():  # todo el listado se valida antes de escribir
        _plazo(fin)
        if info.is_dir():
            continue
        ruta = _ruta_segura(info.filename)
        if ruta is None:
            raise _Falla("ruta_insegura")
        if (info.external_attr >> 16) & 0o170000 in _MODOS_PELIGROSOS:
            raise _Falla("enlace_en_comprimido")
        if info.flag_bits & 0x1:
            raise _Falla("cifrado")
        if _aceptar(ruta, info.file_size, vistos, omitidos, total, limites):
            validas.append((info, ruta))

    real = 0
    escritas: list[str] = []
    for info, ruta in validas:
        salida = destino / ruta
        try:  # un nombre que este sistema no admite (`?` en Windows, choque archivo/carpeta) no tumba el resto
            salida.parent.mkdir(parents=True, exist_ok=True)
            f = open(salida, "xb")
        except OSError:
            omitidos[ruta] = "no_extraido"
            continue
        leido = 0
        with z.open(info) as origen, f:
            while bloque := origen.read(_BLOQUE):
                _plazo(fin)
                leido += len(bloque)
                real += len(bloque)
                if leido > info.file_size or real > limites.comprimido_bytes:
                    raise _Falla("comprimido_demasiado_grande")  # el zip mintio sobre su tamano
                f.write(bloque)
        if salida.is_file() and not salida.is_symlink():
            escritas.append(ruta)
        else:  # nombre reservado de Windows (NUL, CON...): fue a un dispositivo
            omitidos[ruta] = "no_extraido"
    return escritas, omitidos


# --- rar y 7z: 7-Zip externo ---------------------------------------------------------------------


def _correr(argumentos: list[str], fin: float) -> subprocess.CompletedProcess[bytes]:
    restante = fin - time.monotonic()
    if restante <= 0:
        raise _Falla("tiempo")
    try:
        return subprocess.run(argumentos, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=restante, check=False)
    except subprocess.TimeoutExpired as e:
        raise _Falla("tiempo") from e
    except OSError as e:
        raise _Falla("requiere_7zip") from e


def _texto(proceso: subprocess.CompletedProcess[bytes]) -> str:
    return (proceso.stdout + b"\n" + proceso.stderr).decode("utf-8", errors="replace")


def _falla_de_salida(proceso: subprocess.CompletedProcess[bytes]) -> _Falla:
    texto = _texto(proceso).lower()
    if "password" in texto or "encrypted" in texto:
        return _Falla("cifrado")
    return _Falla("comprimido_corrupto")


def _bloques(texto: str) -> list[dict[str, str]]:
    """Bloques "Clave = valor" separados por lineas vacias."""
    bloques: list[dict[str, str]] = []
    actual: dict[str, str] = {}
    for linea in texto.splitlines():
        if not linea.strip():
            if actual:
                bloques.append(actual)
                actual = {}
        elif " = " in linea or linea.rstrip().endswith(" ="):
            clave, _, valor = linea.partition("=")
            actual[clave.strip().lower()] = valor.strip()
    if actual:
        bloques.append(actual)
    return bloques


def _parsear_listado(salida: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Salida de `7z l -slt` -> (bloque del archivo, bloques de entradas)."""
    cabecera, separador, cuerpo = salida.partition("\n----------")
    if not separador:
        return {}, []
    archivo: dict[str, str] = {}
    for bloque in _bloques(cabecera):
        archivo.update(bloque)
    return archivo, _bloques(cuerpo)


def _es_enlace(entrada: dict[str, str]) -> bool:
    if entrada.get("symbolic link") or entrada.get("hard link"):
        return True
    for token in entrada.get("attributes", "").split():
        modo = token.lstrip("-")
        if modo.startswith("l") and len(modo) >= 4 and all(c in "rwx-" for c in modo[1:4]):
            return True
    return False


def _extraer_con_7zip(datos: bytes, tipo: str, destino: Path, trabajo: Path, limites: Limites,
                      fin: float) -> tuple[list[str], dict[str, str]]:
    programa = buscar_7zip()
    if programa is None:
        raise _Falla("requiere_7zip")
    archivo = trabajo / f"entrada.{tipo}"
    archivo.write_bytes(datos)

    listado = _correr([programa, "l", "-slt", "-sccUTF-8", "-p" + _SIN_CLAVE, str(archivo)], fin)
    if listado.returncode != 0:
        raise _falla_de_salida(listado)
    info, entradas = _parsear_listado(listado.stdout.decode("utf-8", errors="replace"))
    if info.get("multivolume") == "+" or "volume index" in info:
        raise _Falla("comprimido_por_volumenes")

    validas: list[str] = []
    vistos: set[str] = set()
    omitidos: dict[str, str] = {}
    total = [0]
    for entrada in entradas:
        _plazo(fin)
        if not entrada.get("path"):
            raise _Falla("comprimido_corrupto")  # un bloque sin ruta es un listado que no se entiende
        ruta = _ruta_segura(entrada["path"])
        if ruta is None:
            raise _Falla("ruta_insegura")
        if _es_enlace(entrada):  # antes de saltar carpetas: un enlace a carpeta tambien cuenta
            raise _Falla("enlace_en_comprimido")
        if entrada.get("folder") == "+" or entrada.get("attributes", "").startswith("D"):
            continue
        if entrada.get("encrypted") == "+":
            raise _Falla("cifrado")
        tamano = entrada.get("size", "")
        if not tamano.isdigit():
            raise _Falla("comprimido_corrupto")  # sin tamano no hay tope antes de extraer
        if _aceptar(ruta, int(tamano), vistos, omitidos, total, limites):
            validas.append(ruta)

    extraccion = _correr([programa, "x", "-y", "-aos", "-sccUTF-8", "-bso0", "-bsp0",
                          "-p" + _SIN_CLAVE, "-o" + str(destino), str(archivo)], fin)
    if extraccion.returncode >= 2:
        raise _falla_de_salida(extraccion)
    archivos, faltan = _revisar_destino(destino, validas, limites)
    return archivos, {**omitidos, **faltan}


def _revisar_destino(destino: Path, validas: list[str], limites: Limites) -> tuple[list[str], dict[str, str]]:
    """Revisa lo que 7-Zip dejo en disco: solo archivos regulares y carpetas dentro de `destino`,
    dentro de los limites. Borra los duplicados que un sistema sensible a mayusculas guardo."""
    raiz = destino.resolve()
    en_disco: dict[str, Path] = {}
    total = 0
    for carpeta, carpetas, archivos in os.walk(destino, followlinks=False):
        for nombre in carpetas:
            ruta = Path(carpeta) / nombre
            if ruta.is_symlink() or _es_junction(ruta):
                raise _Falla("enlace_en_comprimido")
        for nombre in archivos:
            ruta = Path(carpeta) / nombre
            estado = os.lstat(ruta)
            if (estado.st_mode & 0o170000) != 0o100000 or _es_junction(ruta):
                raise _Falla("enlace_en_comprimido")
            if not ruta.resolve().is_relative_to(raiz):
                raise _Falla("ruta_insegura")
            en_disco[ruta.relative_to(destino).as_posix()] = ruta
            total += estado.st_size
            if total > limites.comprimido_bytes:
                raise _Falla("comprimido_demasiado_grande")
            if len(en_disco) > limites.comprimido_archivos:
                raise _Falla("demasiados_archivos")

    # En un sistema sin mayusculas, `dir/b.pdf` queda dentro de la carpeta `Dir/` ya creada: se
    # reconoce por casefold y se entrega con el nombre que quedo en disco.
    plegado: dict[str, str] = {}
    for ruta in en_disco:
        plegado.setdefault(ruta.casefold(), ruta)
    archivos: list[str] = []
    faltan: dict[str, str] = {}
    tomadas: set[str] = set()
    for ruta in validas:
        real = ruta if ruta in en_disco else plegado.get(ruta.casefold())
        if real is None or real in tomadas:
            faltan[ruta] = "no_extraido"
            continue
        archivos.append(real)
        tomadas.add(real)
    buenas = {ruta.casefold(): en_disco[ruta] for ruta in archivos}
    for ruta, camino in en_disco.items():
        if ruta in tomadas:
            continue
        buena = buenas.get(ruta.casefold())
        if buena is None:
            archivos.append(ruta)  # nombre que 7-Zip ajusto al sistema; paso todas las defensas
        elif not os.path.samefile(camino, buena):
            camino.unlink()  # duplicado por mayusculas: la primera aparicion ya se entrega
    return archivos, faltan
