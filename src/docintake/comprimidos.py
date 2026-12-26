"""Motor de extraccion seguro de comprimidos (zip, rar, 7z, tar, gz, bz2).

Corre dentro de un proceso hijo aislado. Valida todo el listado antes de escribir, no sigue
enlaces, limita tamano y cantidad, y rechaza entradas cifradas o peligrosas. Tras extraer con
7-Zip revisa lo que quedo en disco, por si el listado mintio.
"""

from __future__ import annotations

import bz2
import errno
import gzip
import io
import os
import re
import shutil
import subprocess
import tarfile
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from docintake.deteccion import _es_tar
from docintake.formatos.legado import _en_path
from docintake.tipos import Limites

_SIN_CLAVE = "docintake-sin-clave"  # contrasena falsa: 7-Zip nunca la pide por consola
_BLOQUE = 64 * 1024

_RE_LETRA_UNIDAD = re.compile(r"^[A-Za-z]:")
_RE_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MODOS_PELIGROSOS = {0o120000, 0o020000, 0o060000, 0o010000, 0o140000}
_ERRORES_ZIP = (
    zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError, zlib.error, EOFError)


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
    volumenes: int = 0


class _Falla(Exception):
    """Falla de todo el comprimido; lleva el aviso."""


def buscar_7zip() -> str | None:
    """Busca 7-Zip: `DOCINTAKE_7Z` (vacia = ninguno); en Windows `NanaZipC` en el PATH y
    `7-Zip\\7z.exe` en Program Files; despues `7zz` y `7z` en el PATH. Una `DOCINTAKE_7Z` que no es
    ruta absoluta se ignora (como si no hubiera 7-Zip): no se resuelve contra el directorio
    actual."""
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


_ERRORES_ESCRITURA = frozenset(
    e for e in (getattr(errno, nombre, None) for nombre in
                ("ENOSPC", "EACCES", "EPERM", "EROFS", "EDQUOT")) if e is not None
)


def _es_fallo_de_escritura(e: OSError) -> bool:
    """True si `e` es un fallo de escritura (disco lleno, sin permiso, solo lectura, cuota)."""
    return e.errno in _ERRORES_ESCRITURA


def _aviso_de_falla(e: BaseException) -> str:
    """Elige el aviso de una excepcion: `sin_espacio_temporal` para fallos de escritura,
    `comprimido_corrupto` para el resto."""
    if isinstance(e, OSError) and _es_fallo_de_escritura(e):
        return "sin_espacio_temporal"
    return "comprimido_corrupto"


_RESERVADOS = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{d}{n}" for d in ("com", "lpt") for n in [*"0123456789", "¹", "²", "³"]}
)


def _es_reservado(parte: str) -> bool:
    """Nombre de dispositivo de Windows (`NUL`, `com1.txt`, `Aux .pdf`): escribirlo va al
    dispositivo.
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


def extraer(datos: bytes, tipo: str, destino: Path, trabajo: Path, limites: Limites, fin: float,
            nombre: str = "contenido") -> Extraccion:
    """Extrae `datos` (tipo "zip", "rar", "7z", "tar", "gz" o "bz2") en `destino`. `trabajo` es una
    carpeta privada para el comprimido de entrada; `fin` es un plazo absoluto de `time.monotonic()`;
    `nombre` es el del comprimido: da nombre al archivo unico de un `.gz`/`.bz2` que no es un
    tar."""
    try:
        destino.mkdir(parents=True, exist_ok=True)
        trabajo.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        if _es_fallo_de_escritura(e):
            return Extraccion([], {}, "sin_espacio_temporal")
        raise
    try:
        if tipo not in ("zip", "rar", "7z", "tar", "gz", "bz2"):
            raise _Falla("comprimido_corrupto")
        if len(datos) > limites.comprimido_entrada_bytes:
            raise _Falla("comprimido_demasiado_grande")
        if tipo == "zip":
            archivos, omitidos = _extraer_zip(datos, destino, limites, fin)
        elif tipo == "tar":
            archivos, omitidos = _extraer_tar(datos, tipo, destino, limites, fin)
        elif tipo in ("gz", "bz2"):
            archivos, omitidos = _extraer_comprimido_simple(
                datos, tipo, destino, limites, fin, nombre)
        else:
            archivo = trabajo / f"entrada.{tipo}"
            try:
                archivo.write_bytes(datos)
            except OSError as e:
                if _es_fallo_de_escritura(e):
                    raise _Falla("sin_espacio_temporal") from e
                raise
            archivos, omitidos, _ = _extraer_con_7zip(
                archivo, destino, limites, fin, permitir_volumenes=False)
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


def _extraer_zip(
    datos: bytes, destino: Path, limites: Limites, fin: float
) -> tuple[list[str], dict[str, str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            return _extraer_zip_abierto(z, destino, limites, fin)
    except _ERRORES_ZIP as e:
        raise _Falla(_aviso_de_falla(e)) from e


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
        # un nombre que este sistema no admite (`?` en Windows, choque archivo/carpeta) no tumba el
        # resto
        try:
            salida.parent.mkdir(parents=True, exist_ok=True)
            f = open(salida, "xb")
        except OSError as e:
            if _es_fallo_de_escritura(e) and not salida.is_dir():
                raise _Falla("sin_espacio_temporal") from e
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



# --- tar, gz y bz2: biblioteca estandar, sin programa externo ------------------------------------


class _Lector:
    """Envuelve el flujo ya descomprimido de un tar y lo acota: cuenta los bytes que `tarfile`
    consume (tambien los que salta) y vigila el plazo. Un tar comprimido con cabeceras que declaran
    poco pero
    con un flujo enorme, o con millones de miembros diminutos, se corta aqui y no al final.
    Guarda una cola con los ultimos bytes entregados para poder volver a leer desde una posicion
    ya consumida sin abrir el flujo otra vez."""

    def __init__(self, base: io.BufferedIOBase | io.BytesIO, tope: int, fin: float) -> None:
        self._base = base
        self._tope = tope
        self._fin = fin
        self._leidos = 0
        self._cola = bytearray()

    def read(self, n: int | None = -1) -> bytes:
        _plazo(self._fin)
        n = _BLOQUE if n is None or n < 0 else min(n, _BLOQUE)
        bloque = self._base.read(n)
        self._leidos += len(bloque)
        if self._leidos > self._tope:
            raise _Falla("comprimido_demasiado_grande")
        self._cola.extend(bloque)
        if len(self._cola) > 32 * 1024:
            del self._cola[: len(self._cola) - 32 * 1024]
        return bloque

    def bytes_desde(self, posicion: int, cuantos: int) -> bytes:
        """Bytes desde `posicion` (absoluta en el flujo): primero de la cola; si no alcanzan, se
        leen mas de la base."""
        while self._leidos < posicion + cuantos:
            bloque = self.read(posicion + cuantos - self._leidos)
            if not bloque:
                break
        inicio = self._leidos - len(self._cola)
        if posicion < inicio:
            raise _Falla("comprimido_corrupto")
        return bytes(self._cola[posicion - inicio : posicion - inicio + cuantos])


def _abrir_base(datos: bytes, tipo: str) -> io.BufferedIOBase | io.BytesIO:
    crudo = io.BytesIO(datos)
    if tipo == "gz":
        return gzip.GzipFile(fileobj=crudo)
    if tipo == "bz2":
        return bz2.BZ2File(crudo)
    return crudo


def _tope_flujo(limites: Limites) -> int:
    """Tope de bytes del flujo descomprimido de un tar (miembros + cabeceras + relleno)."""
    return limites.comprimido_bytes + (limites.comprimido_archivos + 2) * 1536 + 20 * 1024


def _comprobar_fin_de_tar(lector: _Lector, desde: int) -> None:
    """Desde `desde` (donde acaba el ultimo miembro) tiene que venir el marcador de fin (dos bloques
    de 512 bytes en cero) o, sin marcador, solo ceros: otro byte es un tar cortado o danado. Lo que
    siga a un marcador completo no se mira, como hace GNU tar. Usa el _Lector de la pasada de
    listado, sin abrir el flujo otra vez."""
    if any(lector.bytes_desde(desde, 2 * 512)):
        raise _Falla("comprimido_corrupto")


def _nuevo_lector(datos: bytes, tipo: str, limites: Limites, fin: float) -> _Lector:
    return _Lector(_abrir_base(datos, tipo), _tope_flujo(limites), fin)


def _abrir_tar(lector: _Lector) -> tarfile.TarFile:
    return tarfile.open(fileobj=lector, mode="r|")  # type: ignore[call-overload]


_ERRORES_TAR = (tarfile.TarError, OSError, EOFError, zlib.error)


def _extraer_tar(datos: bytes, tipo: str, destino: Path, limites: Limites,
                 fin: float) -> tuple[list[str], dict[str, str]]:
    """Valida todo el listado (sin escribir) y despues copia cada miembro regular con `extractfile`.
    El flujo se recorre dos veces, las dos acotadas por `_Lector`; no se usa `extractall`."""
    validas: dict[int, str] = {}
    vistos: set[str] = set()
    omitidos: dict[str, str] = {}
    total = [0]
    try:
        lector = _nuevo_lector(datos, tipo, limites, fin)
        with _abrir_tar(lector) as tar:
            for indice, m in enumerate(tar):
                _plazo(fin)
                if indice >= limites.comprimido_archivos:  # directorios incluidos: tambien cuestan
                    raise _Falla("demasiados_archivos")
                if m.issparse() or any(k.startswith("GNU.sparse") for k in m.pax_headers):
                    raise _Falla("comprimido_corrupto")
                ruta = _ruta_segura(m.name)
                if m.isdir():
                    if ruta is None and m.name not in (".", "./"):
                        # la raiz `./` es normal en un tar
                        raise _Falla("ruta_insegura")
                    continue
                if not m.isreg():  # enlaces, dispositivos, fifos y tipos desconocidos
                    raise _Falla("enlace_en_comprimido")
                if ruta is None:
                    raise _Falla("ruta_insegura")
                if _aceptar(ruta, m.size, vistos, omitidos, total, limites):
                    validas[indice] = ruta
            _comprobar_fin_de_tar(lector, tar.offset)
        return _copiar_tar(datos, tipo, destino, limites, fin, validas, omitidos)
    except _ERRORES_TAR as e:
        raise _Falla(_aviso_de_falla(e)) from e


def _copiar_tar(datos: bytes, tipo: str, destino: Path, limites: Limites, fin: float,
                validas: dict[int, str], omitidos: dict[str, str]
                ) -> tuple[list[str], dict[str, str]]:
    escritas: list[str] = []
    real = 0
    if not validas:
        return escritas, omitidos
    ultimo = max(validas)
    with _abrir_tar(_nuevo_lector(datos, tipo, limites, fin)) as tar:
        for indice, m in enumerate(tar):
            if indice > ultimo:
                break
            ruta = validas.get(indice)
            if ruta is None:
                continue
            if not m.isreg() or m.issparse():
                raise _Falla("comprimido_corrupto")  # el flujo cambio entre las dos pasadas
            origen = tar.extractfile(m)
            if origen is None:
                raise _Falla("comprimido_corrupto")
            salida = destino / ruta
            try:  # un nombre que este sistema no admite no tumba el resto
                salida.parent.mkdir(parents=True, exist_ok=True)
                f = open(salida, "xb")
            except OSError as e:
                if _es_fallo_de_escritura(e) and not salida.is_dir():
                    raise _Falla("sin_espacio_temporal") from e
                omitidos[ruta] = "no_extraido"
                continue
            leido = 0
            with origen, f:
                while bloque := origen.read(_BLOQUE):
                    _plazo(fin)
                    leido += len(bloque)
                    real += len(bloque)
                    if leido > m.size or real > limites.comprimido_bytes:
                        raise _Falla("comprimido_demasiado_grande")
                    f.write(bloque)
            if leido != m.size:
                raise _Falla("comprimido_corrupto")  # tar truncado
            if salida.is_file() and not salida.is_symlink():
                escritas.append(ruta)
            else:  # nombre reservado de Windows: fue a un dispositivo
                omitidos[ruta] = "no_extraido"
    return escritas, omitidos


def _nombre_unico(nombre: str) -> str:
    """Nombre del archivo de un `.gz`/`.bz2` simple: el del comprimido sin su ultimo sufijo. Si
    queda
    vacio, oculto o inseguro, `contenido`."""
    base = os.path.splitext(nombre)[0] if nombre else ""
    ruta = _ruta_segura(base) if base else None
    if ruta is None or "/" in ruta or ruta.startswith("."):
        return "contenido"
    return ruta


def _extraer_comprimido_simple(datos: bytes, tipo: str, destino: Path, limites: Limites, fin: float,
                               nombre: str) -> tuple[list[str], dict[str, str]]:
    """`.gz`/`.bz2`: si lo descomprimido empieza como tar se expande como tar; si no, es un archivo
    unico."""
    try:
        with _abrir_base(datos, tipo) as lector:
            cabecera = lector.read(512)
        if _es_tar(cabecera):
            return _extraer_tar(datos, tipo, destino, limites, fin)
        return _extraer_un_archivo(datos, tipo, destino, limites, fin, nombre)
    except (OSError, EOFError, zlib.error) as e:
        raise _Falla(_aviso_de_falla(e)) from e


def _extraer_un_archivo(datos: bytes, tipo: str, destino: Path, limites: Limites, fin: float,
                        nombre: str) -> tuple[list[str], dict[str, str]]:
    ruta = _nombre_unico(nombre)
    real = 0
    with _abrir_base(datos, tipo) as origen, open(destino / ruta, "xb") as f:
        while bloque := origen.read(_BLOQUE):
            _plazo(fin)
            real += len(bloque)
            if real > limites.comprimido_bytes:
                raise _Falla("comprimido_demasiado_grande")
            f.write(bloque)
    return [ruta], {}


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


def _falla_de_salida(proceso: subprocess.CompletedProcess[bytes], permitir_volumenes: bool,
                     partes: list[Path] | None = None) -> _Falla:
    texto = _texto(proceso).lower()
    if permitir_volumenes and ("unexpected end of archive" in texto or "missing volume" in texto):
        return _Falla("volumen_faltante")
    if "password" in texto or "encrypted" in texto:
        return _Falla("cifrado")
    if permitir_volumenes and partes and len(partes) >= 2:
        try:
            tamanos = {p.stat().st_size for p in partes}
        except OSError:
            tamanos = set()
        if len(tamanos) == 1:
            return _Falla("volumen_faltante")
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


def extraer_volumenes(
    partes: list[Path], tipo: str, destino: Path, limites: Limites, fin: float
) -> Extraccion:
    """Las partes ya estan en una carpeta privada exclusiva del grupo."""
    try:
        try:
            destino.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            if _es_fallo_de_escritura(e):
                raise _Falla("sin_espacio_temporal") from e
            raise
        _plazo(fin)
        if not partes or tipo not in ("rar", "7z"):
            raise _Falla("comprimido_corrupto")
        archivos, omitidos, usados = _extraer_con_7zip(
            partes[0], destino, limites, fin, permitir_volumenes=True, partes=partes)
        return Extraccion(sorted(archivos), omitidos, None, usados)
    except (_Falla, OSError, ValueError) as falla:
        if destino.is_dir():
            _vaciar(destino)
        return Extraccion(
            [], {}, str(falla) if isinstance(falla, _Falla) else "comprimido_corrupto")


def _volumenes_usados(info: dict[str, str], partes: list[Path]) -> int:
    cantidad = info.get("volumes", "")
    if not cantidad.isdecimal() or not 1 <= int(cantidad) <= len(partes):
        raise _Falla("comprimido_corrupto")
    usados = int(cantidad)
    if partes[0].suffix.lower() != ".rar":
        # Volumes incluye ficheros sobrantes. El ultimo Physical Size es del 7z interior.
        fisico = info.get("physical size", "")
        if info.get("type") != "7z" or not fisico.isdecimal():
            raise _Falla("comprimido_corrupto")
        total = 0
        for i, parte in enumerate(partes[:usados], 1):
            tamano = parte.stat().st_size
            if not tamano:
                raise _Falla("comprimido_corrupto")
            total += tamano
            if total >= int(fisico):
                if total != int(fisico):
                    raise _Falla("comprimido_corrupto")
                usados = i
                break
        else:
            raise _Falla("volumen_faltante")
    return usados


def _extraer_con_7zip(archivo: Path, destino: Path, limites: Limites, fin: float, *,
                      permitir_volumenes: bool, partes: list[Path] | None = None
                      ) -> tuple[list[str], dict[str, str], int]:
    programa = buscar_7zip()
    if programa is None:
        raise _Falla("requiere_7zip")

    listado = _correr([programa, "l", "-slt", "-sccUTF-8", "-p" + _SIN_CLAVE, str(archivo)], fin)
    if listado.returncode != 0:
        raise _falla_de_salida(listado, permitir_volumenes, partes)
    info, entradas = _parsear_listado(listado.stdout.decode("utf-8", errors="replace"))
    usados = _volumenes_usados(info, partes) if partes else 0
    if not permitir_volumenes and (info.get("multivolume") == "+" or "volume index" in info):
        raise _Falla("comprimido_por_volumenes")

    validas: list[str] = []
    vistos: set[str] = set()
    omitidos: dict[str, str] = {}
    total = [0]
    for entrada in entradas:
        _plazo(fin)
        if not entrada.get("path"):
            # un bloque sin ruta es un listado que no se entiende
            raise _Falla("comprimido_corrupto")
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
        raise _falla_de_salida(extraccion, permitir_volumenes, partes)
    archivos, faltan = _revisar_destino(destino, validas, limites)
    return archivos, {**omitidos, **faltan}, usados


def _revisar_destino(
    destino: Path, validas: list[str], limites: Limites
) -> tuple[list[str], dict[str, str]]:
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
