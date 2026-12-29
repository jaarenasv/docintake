"""`convertir_carpeta` y `convertir_comprimido`: arboles de documentos a Markdown, idempotente.

Manifiesto (`destino/manifiesto.json`, UTF-8, claves ordenadas, escritura atomica):
`{"version": <version_docintake>, "limites": {campo: valor},
  "archivos": {ruta_relativa: {sha256, estado, avisos, md}}}`.
- `limites` son los `Limites` de la corrida. Una entrada `rechazado` se reconvierte si el manifiesto
  previo no los trae o si alguno difiere de los actuales (tambien las internas de un comprimido).
- `md` es la ruta relativa (a `destino`) del `.md`; solo se escribe para `ok` y `parcial`,
  en los demas estados es `null`.
- Los enlaces simbolicos (archivo o directorio) y, en Windows, las junctions y demas reparse
  points que redirigen a otro nombre nunca se siguen: salen con estado `no_soportado` y aviso
  `enlace_simbolico`. Cada archivo se mira con `lstat`, se abre (con O_NOFOLLOW donde existe), se
  exige que el descriptor sea el mismo archivo `(st_dev, st_ino)` que vio el `lstat` y se lee una
  sola vez. Las carreras sobre los componentes de directorio de la ruta se aceptan, tambien en
  Windows (no hay forma portable de evitarlas).
- Las claves del manifiesto son siempre UTF-8 valido (nombres no UTF-8 salen con `\\xNN`).
- `origen` y `destino` no pueden solaparse, y nunca se escribe ni borra nada que resuelva dentro
  de `origen`. Ocultos (`.x`) y bloqueos de Office (`~$x`) se saltan sin rastro.
- Un archivo no se reconvierte si su sha-256 y la version de docintake coinciden con el
  manifiesto previo y su `.md` existe. Un sha-256 vacio (rechazado por tamano sin leerlo)
  se reevalua siempre, porque solo cuesta un `stat`.
- `origen` solo se lee; nada se escribe, mueve ni renombra alli.
- Los comprimidos (zip, rar, 7z, tar, gz, bz2) se expanden y sus archivos salen como
  `<ruta del comprimido>/<ruta interna>`; la entrada del comprimido queda `ok` +
  `comprimido_expandido` sin md, o con el estado de la falla.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import multiprocessing
import re
import os
import shutil
import signal
import stat
import tempfile
import time
from dataclasses import asdict, replace
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

from docintake import comprimidos
from docintake import _temporales, registro
from docintake._temporales import comprobar_salida, olvidar, registrar
from docintake.aislamiento import MEMORIA_POR_DEFECTO, Falla, ejecutar_aislado
from docintake.deteccion import COMPRIMIDOS, detectar_tipo, es_comprimido_por_firma
from docintake.metadatos import Modo, validar_modo
from docintake.nucleo import _FALLAS, convertir
from docintake.tipos import Limites

_log = logging.getLogger("docintake")

Manifiesto = dict[str, Any]

# bit "name surrogate" de las etiquetas reparse: symlink, junction, LX
_SUSTITUTO_DE_NOMBRE = 0x20000000
_MAX_COMPONENTE = 150  # caracteres por componente del nombre de salida
_MAX_BYTES = 200  # bytes UTF-8 por componente (los sistemas de archivos topan en 255)


def _sanear(parte: str) -> str:
    limpio = "".join("_" if (c in "/\\" or not c.isprintable()) else c for c in parte)
    return "_" if limpio in ("", ".", "..") else limpio


def _corto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8", "surrogatepass")).hexdigest()[:8]


def _componente(parte: str, ruta: str, es_archivo: bool) -> str:
    """Un componente seguro; si se cambio o acorto, lleva el sha-256 corto de la ruta."""
    limpio = _sanear(parte)
    ext = os.path.splitext(limpio)[1] if es_archivo else ""
    if len(ext) > 10:
        ext = ""
    cuerpo = limpio[: len(limpio) - len(ext)] if ext else limpio
    cambio = limpio != parte
    if len(cuerpo) + len(ext) > _MAX_COMPONENTE or len((cuerpo + ext).encode()) > _MAX_BYTES:
        cambio = True
    if cambio:
        cuerpo = cuerpo[: _MAX_COMPONENTE - len(ext) - 9]
        while len(cuerpo.encode()) + len(ext.encode()) > _MAX_BYTES - 9 and len(cuerpo) > 1:
            cuerpo = cuerpo[:-1]
        cuerpo = cuerpo.rstrip() + "~" + _corto(ruta)
    return cuerpo + ext


def _ruta_md(rel: str, archivos: set[str], dirs: set[str]) -> str:
    """Nombre de salida unico: no choca con ningun otro archivo ni directorio."""
    partes = rel.split("/")
    comp = [
        _componente(p, "/".join(partes[: i + 1]), i == len(partes) - 1)
        for i, p in enumerate(partes)
    ]
    comp[-1] += ".md"
    for i in range(len(comp) - 1):  # un directorio de salida no puede ser un archivo ya reservado
        if "/".join(comp[: i + 1]).casefold() in archivos:
            comp[i] += "~" + _corto("/".join(partes[: i + 1]))
    salida = "/".join(comp)
    if salida.casefold() in archivos or salida.casefold() in dirs:
        comp[-1] = comp[-1][:-3] + "~" + _corto(rel) + ".md"
        salida = "/".join(comp)
    archivos.add(salida.casefold())
    for i in range(len(comp) - 1):
        dirs.add("/".join(comp[: i + 1]).casefold())
    return salida


def _clave(rel: str) -> str:
    """Clave de manifiesto siempre UTF-8 valida y estable entre corridas."""
    return os.fsencode(rel).decode("utf-8", "backslashreplace")


def _es_enlace(st: os.stat_result) -> bool:
    """Enlace simbolico o reparse point que redirige a otro nombre (junction, punto de montaje).
    Los placeholders de nube (OneDrive) y los archivos deduplicados no lo son: son archivos."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & _SUSTITUTO_DE_NOMBRE)


def _listar(
    origen: Path, excluir: frozenset[Path] = frozenset()
) -> tuple[list[str], list[str], list[str]]:
    """(archivos regulares, enlaces, directorios ilegibles) como rutas relativas con '/'.
    Sin seguir enlaces simbolicos ni junctions. Salta los directorios cuya ruta resuelta esta en
    `excluir` (los temporales de la propia corrida)."""
    archivos: list[str] = []
    enlaces: list[str] = []
    ilegibles: list[str] = []
    pila = [(origen, "")]
    while pila:
        base, prefijo = pila.pop()
        if prefijo:  # acota el cambio de un subdirectorio por un enlace entre listar y descender
            try:
                st_base = os.lstat(base)
            except OSError:
                ilegibles.append(prefijo.rstrip("/"))
                continue
            if _es_enlace(st_base):
                enlaces.append(prefijo.rstrip("/"))
                continue
        try:
            with os.scandir(base) as it:
                entradas = sorted(it, key=lambda e: e.name)
        except OSError:  # un directorio ilegible no aborta la corrida
            if prefijo:
                ilegibles.append(prefijo.rstrip("/"))
                continue
            raise
        for e in entradas:
            if e.name.startswith(".") or e.name.startswith("~$"):
                continue
            rel = prefijo + e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:  # desaparecio entre el listado y el stat
                continue
            if e.is_symlink() or e.is_junction() or _es_enlace(st):
                enlaces.append(rel)
            elif e.is_dir(follow_symlinks=False):
                if excluir and Path(e.path).resolve() in excluir:
                    continue
                pila.append((Path(e.path), rel + "/"))
            elif e.is_file(follow_symlinks=False):
                archivos.append(rel)
    return sorted(archivos), sorted(enlaces), sorted(ilegibles)


_VOLUMEN = re.compile(r"(.+)\.(?:7z\.([0-9]{3,})|part([0-9]+)\.rar)", re.I | re.ASCII | re.S)


def _grupos_de_volumenes(archivos: list[str]) -> dict[str, list[str]]:
    """Conserva la carpeta exacta y compara solo la base sin distinguir mayusculas."""
    grupos: dict[tuple[str, str, str], list[tuple[int, str]]] = {}
    for rel in archivos:
        carpeta, _, nombre = rel.rpartition("/")
        m = _VOLUMEN.fullmatch(nombre)
        if m:
            tipo = "7z" if m[2] else "rar"
            numero = int(m[2] or m[3])
            if numero:
                grupos.setdefault((carpeta, m[1].casefold(), tipo), []).append((numero, rel))
    resultado = {}
    for grupo in grupos.values():
        grupo.sort()
        if grupo[0][0] == 1:
            resultado[grupo[0][1]] = [rel for _, rel in grupo]
    return resultado


def _leer_archivo(
    ruta: str, limites: Limites, tope: int | None = None
) -> tuple[bytes | None, str | None]:
    """(bytes, None) o (None, codigo_de_aviso). `lstat` primero (rechaza enlaces y lo no regular),
    abre sin seguir enlaces donde se puede (O_NOFOLLOW) y exige que el fd sea el mismo archivo que
    vio el `lstat`: en Windows, donde `open` sigue enlaces, asi se detecta un cambio entre ambos."""
    try:
        antes = os.lstat(ruta)
    except OSError:
        return None, "no_legible"
    if _es_enlace(antes):
        return None, "enlace_simbolico"
    if not stat.S_ISREG(antes.st_mode):
        return None, "no_regular"
    flags = (
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )  # fmt: skip
    try:
        fd = os.open(ruta, flags)
    except OSError as e:
        return None, "enlace_simbolico" if e.errno == errno.ELOOP else "no_legible"
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (antes.st_dev, antes.st_ino):
            return None, "enlace_simbolico"  # cambiado entre el lstat y el open
        if not stat.S_ISREG(st.st_mode):
            return None, "no_regular"
        with os.fdopen(fd, "rb", closefd=False) as f:
            # Un comprimido tiene su propio tope de entrada: basta la firma para elegirlo.
            volumen = tope is not None
            if tope is None:
                cabecera = f.read(512)
                tope = (limites.comprimido_entrada_bytes if es_comprimido_por_firma(cabecera)
                        else limites.archivo_bytes)
            if st.st_size > tope:
                return None, "archivo_grande"  # sin leer el resto
            f.seek(0)
            datos = f.read(tope + 1)
        # Un .docx tambien empieza con PK: el tope mayor solo vale si de verdad es zip, rar o 7z.
        if len(datos) > tope:
            return None, "archivo_grande"
        if (not volumen and len(datos) > limites.archivo_bytes
                and detectar_tipo(datos, os.path.splitext(ruta)[1].lower()) not in COMPRIMIDOS):
            return None, "archivo_grande"
        return datos, None
    except OSError:
        return None, "no_legible"
    finally:
        os.close(fd)


def _iniciar_worker(estado: dict, ignorar_sigint: bool) -> None:
    """Arranque de cada worker del pool. En el servidor MCP el worker ignora SIGINT: el Ctrl+C
    de la consola (Windows) o del grupo de procesos (POSIX) lo decide solo el proceso principal.
    Un worker muerto por SIGINT romperia el pool y la corrida anotaria fallos falsos. Sus hijos
    aislados tambien lo ignoran (en Windows no heredan el SIG_IGN)."""
    if ignorar_sigint:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        _temporales.servidor = True
    registro.restaurar(estado)


def _trabajar(
    ruta: str, nombre: str, limites: Limites, sha_previo: str | None, temporal: str | None = None,
    volumen: bool = False, metadatos: Modo = "basicos",
) -> tuple[dict[str, Any], str | None, bool]:
    """Trabajo del worker: un solo open/read; hash y conversion salen de los mismos bytes.
    Devuelve (entrada sin md, markdown, sin_cambio). `convertir` abre su hijo aislado con topes.
    Con `temporal`, el directorio de trabajo de `convertir` se crea alli (el worker es un proceso
    propio: fijar `tempfile.tempdir` no toca al que llama)."""
    if temporal is not None:
        tempfile.tempdir = temporal
    datos, aviso = _leer_archivo(
        ruta, limites, limites.comprimido_entrada_bytes if volumen else None)
    if aviso == "archivo_grande" and not volumen:
        # De un GeoTIFF grande salen los metadatos; de lo demas, el mismo aviso sin leerlo.
        r = convertir(Path(ruta), nombre, limites=limites, metadatos=metadatos)
        if r.procedencia.sha256 and r.procedencia.sha256 == sha_previo:
            return {"sha256": sha_previo}, None, True
        md = r.markdown if r.estado in ("ok", "parcial") else None
        return {"sha256": r.procedencia.sha256, "estado": r.estado, "avisos": list(r.avisos),
                "metadatos": r.procedencia.metadatos}, md, False
    if datos is None:
        return {"sha256": "", "estado": "no_soportado", "avisos": [aviso],
                "metadatos": None}, None, False
    sha = hashlib.sha256(datos).hexdigest()
    if volumen:
        # La primera parte sola no se convierte ni permite reutilizar el grupo.
        return (
            {"sha256": sha, "estado": "no_soportado", "avisos": [], "metadatos": None},
            None, False)
    if sha == sha_previo:
        return {"sha256": sha}, None, True
    r = convertir(datos, nombre, limites=limites, metadatos=metadatos)
    md = r.markdown if r.estado in ("ok", "parcial") else None
    return {"sha256": sha, "estado": r.estado, "avisos": list(r.avisos),
            "metadatos": r.procedencia.metadatos}, md, False


def _cargar_previo(destino: Path) -> dict[str, Any]:
    try:
        datos = json.loads((destino / "manifiesto.json").read_text(encoding="utf-8"))
        if isinstance(datos, dict) and isinstance(datos.get("archivos"), dict):
            return datos
    except (OSError, ValueError):
        pass
    return {}


def _dentro(destino: Path, origen: Path, md: Any) -> Path | None:
    """La ruta del .md si resuelve dentro de `destino` y fuera de `origen`; si no, None."""
    if not isinstance(md, str) or not md:
        return None
    p = (destino / md).resolve()
    if p == destino or not p.is_relative_to(destino) or p == origen or p.is_relative_to(origen):
        return None
    return p


def _es_expandido(e: dict[str, Any]) -> bool:
    """True si es un comprimido expandido reutilizable (ok, sin md, aviso comprimido_expandido)."""
    return (
        isinstance(e, dict)
        and e.get("estado") == "ok"
        and e.get("md") is None
        and "comprimido_expandido" in e.get("avisos", [])
    )


def _resultado_final(
    e: dict[str, Any], md: str, destino: Path, origen: Path, *, reintentar_rechazos: bool = False
) -> bool:
    """El resultado previo se puede reutilizar.

    Lo son ok/parcial con su .md presente y los estados finales sin .md. No son finales y se
    reintentan: una escritura fallida, lo que dependia de un programa que faltaba (LibreOffice,
    OCR), los fallos pasajeros del entorno (arranque, directorio temporal) y, con
    `reintentar_rechazos` (cambiaron los limites), cualquier `rechazado`."""
    if not isinstance(e["avisos"], list) or not isinstance(e["estado"], str):
        return False
    if reintentar_rechazos and e["estado"] == "rechazado":
        return False
    if _es_expandido(e):
        return True  # sus internas se revisan aparte (_Corrida._internas)
    if not all(isinstance(a, str) for a in e["avisos"]):
        return False
    codigos = {a.rsplit(":", 1)[-1] for a in e["avisos"]}
    if "ocr_imagenes_incompleto" in codigos:
        return False
    if e["estado"] in ("ok", "parcial"):
        return e["md"] == md and (_dentro(destino, origen, md) or Path("/-")).is_file()
    return e["md"] is None and not _REINTENTAR.intersection(codigos)


_REINTENTAR = frozenset(
    {"escritura_fallida", "requiere_libreoffice", "ocr_no_disponible", "ocr_imagenes_incompleto",
     "arranque_fallido", "sin_espacio_temporal", "requiere_7zip"}
)


def _escribir_atomico(ruta: Path, contenido: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-docintake-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(contenido)
        comprobar_salida()
        os.replace(tmp, ruta)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _escribir_md(destino: Path, origen: Path, md: str, contenido: str) -> bool:
    """Escribe `destino/md` solo si, aun via enlaces, queda en destino y fuera de origen."""
    if _dentro(destino, origen, md) is None:
        return False
    try:
        (destino / md).parent.mkdir(parents=True, exist_ok=True)
        if _dentro(destino, origen, md) is None:
            return False
        _escribir_atomico(destino / md, contenido)
    except OSError:
        return False
    return True


_NO_SOPORTADO = frozenset({
    "demasiados_volumenes", "volumen_faltante", "requiere_7zip", "comprimido_por_volumenes",
    "conversion_fallida",
})


def _estado_de(aviso: str) -> str:
    """Estado de la entrada de un comprimido que no se pudo abrir."""
    return "no_soportado" if aviso in _NO_SOPORTADO else "rechazado"


def _copiar_volumenes(
    partes: list[Path], trabajo: Path, limites: Limites, fin: float
) -> list[Path]:
    """Comprueba el total antes de copiar y de nuevo al leer, por si cambia el origen."""
    if len(partes) > limites.comprimido_archivos:
        raise comprimidos._Falla("demasiados_volumenes")
    copias = []
    total = 0
    for i, parte in enumerate(partes, 1):
        comprimidos._plazo(fin)
        m = _VOLUMEN.fullmatch(parte.name)
        if not m or int(m[2] or m[3]) != i:
            raise comprimidos._Falla("volumen_faltante")
        sufijo = parte.name[m.end(1):].lower()
        copias.append(trabajo / ("entrada" + sufijo))
        try:
            total += parte.lstat().st_size
        except OSError:
            raise comprimidos._Falla("volumen_faltante") from None
    restante = limites.comprimido_entrada_bytes
    if total > restante:
        raise comprimidos._Falla("comprimido_demasiado_grande")
    for parte, copia in zip(partes, copias):
        comprimidos._plazo(fin)
        datos, aviso = _leer_archivo(str(parte), limites, tope=restante)
        if datos is None:
            if aviso == "archivo_grande":
                raise comprimidos._Falla("comprimido_demasiado_grande")
            raise comprimidos._Falla(aviso or "no_legible")
        if parte == partes[0]:
            esperado = "rar" if parte.suffix.lower() == ".rar" else "7z"
            if detectar_tipo(datos[:512], "") != esperado:
                raise comprimidos._Falla("comprimido_corrupto")
        restante -= len(datos)
        comprimidos._plazo(fin)
        try:
            copia.write_bytes(datos)
        except OSError as e:
            if comprimidos._es_fallo_de_escritura(e):
                raise comprimidos._Falla("sin_espacio_temporal") from e
            raise
    return copias


def _extraer(datos: bytes | list[Path], tipo: str, temporal: Path, limites: Limites,
             nombre: str = "contenido") -> comprimidos.Extraccion:
    """Extrae en `temporal/arbol` dentro de un hijo aislado; una falla del hijo sale como aviso."""
    arbol, trabajo = temporal / "arbol", temporal / "trabajo"
    try:
        fin = time.monotonic() + limites.segundos
        arbol.mkdir()
        trabajo.mkdir()
        if isinstance(datos, list):
            copias = _copiar_volumenes(datos, trabajo, limites, fin)
            restante = fin - time.monotonic()
            if restante <= 0:
                raise comprimidos._Falla("tiempo")
    except comprimidos._Falla as falla:
        return comprimidos.Extraccion([], {}, str(falla))
    except OSError:
        return comprimidos.Extraccion([], {}, "sin_espacio_temporal")
    try:
        if isinstance(datos, list):
            salida = ejecutar_aislado(
                comprimidos.extraer_volumenes, copias, tipo, arbol, limites, fin,
                segundos=restante, memoria_bytes=MEMORIA_POR_DEFECTO,
            )
        else:
            salida = ejecutar_aislado(
                comprimidos.extraer, datos, tipo, arbol, trabajo, limites, fin, nombre,
                segundos=limites.segundos, memoria_bytes=MEMORIA_POR_DEFECTO,
            )
    # sin procesos o sin memoria para lanzar el hijo: falla del entorno, no del documento
    except OSError:
        return comprimidos.Extraccion([], {}, "arranque_fallido")
    if isinstance(salida, Falla):
        return comprimidos.Extraccion(
            [], {}, _FALLAS.get(salida.codigo, ("", "conversion_fallida"))[1])
    return salida


class _Corrida:
    """Estado compartido de una corrida completa (carpeta o comprimido expandido)."""

    def __init__(
        self,
        destino_r: Path,
        origen_r: Path,
        limites: Limites,
        procesos: int,
        reciclar_cada: int,
        previos: dict[str, Any],
        mismo_version: bool,
        mismos_limites: bool,
        mismo_metadatos: bool,
        metadatos: Modo = "basicos",
        temporal_base: Path | None = None,
        progreso: Callable[[int, int], None] | None = None,
    ) -> None:
        self.destino_r = destino_r
        self.origen_r = origen_r
        self.limites = limites
        self.procesos = procesos
        self.reciclar_cada = reciclar_cada
        self.previos = previos
        self.mismo_version = mismo_version
        self.mismos_limites = mismos_limites
        self.mismo_metadatos = mismo_metadatos
        self.metadatos = metadatos
        self.temporal_base = temporal_base
        # carpetas de extraccion de esta corrida (no se recorren)
        self.temporales: set[Path] = set()
        self.reservados: set[str] = {"manifiesto.json"}
        self.dirs: set[str] = set()
        self.nuevo: dict[str, dict[str, Any]] = {}
        self.reconvertidos = 0
        self.enlaces = 0
        self._resto = [self.limites.comprimido_bytes, self.limites.comprimido_archivos]
        self.progreso = progreso
        self.hechos = 0
        self.total = 0

    def _internas(self, clave: str) -> dict[str, dict] | None:
        """Entradas internas de un expandido previo si todas son reutilizables; si no, None."""
        prefijo = clave + "/"
        internas: dict[str, dict] = {}
        for k, e in self.previos.items():
            if not k.startswith(prefijo):
                continue
            if not (
                isinstance(e, dict)
                and set(e.keys()) == {"sha256", "estado", "avisos", "md", "metadatos"}
            ):
                return None
            if not _resultado_final(e, e["md"], self.destino_r, self.origen_r,
                                    reintentar_rechazos=not self.mismos_limites):
                return None
            internas[k] = e
        return internas

    def arbol(self, base: Path, prefijo: str, profundidad: int) -> None:
        """Procesa el arbol bajo `base` (ya resuelto) con prefijo de clave `prefijo`."""
        archivos, enlaces, ilegibles = _listar(base, frozenset(self.temporales))
        self.enlaces += len(enlaces)

        self._procesar(base, prefijo, profundidad, archivos, enlaces, ilegibles)

    def _procesar(self, base: Path, prefijo: str, profundidad: int, archivos: list[str],
                  enlaces: list[str], ilegibles: list[str]) -> None:
        grupos = _grupos_de_volumenes(archivos)
        usados: dict[str, int | None] = {}
        secundarios = {rel for grupo in grupos.values() for rel in grupo[1:]}
        trabajos: list[tuple[str, str, str]] = []  # (rel, clave, md)
        sha_previos: dict[str, str | None] = {}

        for rel in archivos:
            clave = _clave(prefijo + rel)
            if rel in secundarios:
                continue
            md = _ruta_md(prefijo + rel, self.reservados, self.dirs)
            e = self.previos.get(clave)
            sha_previo = None
            if (
                rel not in grupos and self.mismo_version and self.mismo_metadatos
                and isinstance(e, dict)
                and set(e) == {"sha256", "estado", "avisos", "md", "metadatos"}
                and isinstance(e["sha256"], str) and e["sha256"]
                and _resultado_final(e, md, self.destino_r, self.origen_r,
                                     reintentar_rechazos=not self.mismos_limites)
            ):  # fmt: skip
                if _es_expandido(e):
                    if self._internas(clave) is not None:
                        sha_previo = e["sha256"]
                else:
                    sha_previo = e["sha256"]
            sha_previos[rel] = sha_previo
            trabajos.append((rel, clave, md))

        for rel in enlaces:
            self.nuevo[_clave(prefijo + rel)] = {
                "sha256": "", "estado": "no_soportado", "avisos": ["enlace_simbolico"], "md": None,
                "metadatos": None,
            }  # fmt: skip

        for rel in ilegibles:
            self.nuevo[_clave(prefijo + rel)] = {
                "sha256": "", "estado": "no_soportado", "avisos": ["no_legible"], "md": None,
                "metadatos": None,
            }  # fmt: skip

        salidas: dict[str, tuple[dict[str, Any], str | None, bool] | None] = {}
        sin_arranque = False
        if trabajos:
            self.total += len(trabajos)
            if self.progreso is not None:
                self.progreso(self.hechos, self.total)
            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(
                max_workers=self.procesos, mp_context=ctx, max_tasks_per_child=self.reciclar_cada,
                initializer=_iniciar_worker,
                initargs=(registro.estado(), _temporales.servidor),
            ) as pool:
                futuros = {
                    pool.submit(
                        _trabajar, str(base / rel), rel.rsplit("/", 1)[-1], self.limites,
                        sha_previos[rel],
                        None if self.temporal_base is None else str(self.temporal_base),
                        rel in grupos,
                        self.metadatos,
                    ): rel
                    for rel, _, _ in trabajos
                }
                rotos = 0
                try:
                    for fut in as_completed(futuros):
                        rel = futuros[fut]
                        try:
                            salidas[rel] = fut.result()
                        except BrokenProcessPool:
                            salidas[rel] = None
                            rotos += 1
                        except Exception:  # un worker caido no tumba la corrida
                            salidas[rel] = None
                        self.hechos += 1
                        if self.progreso is not None:
                            self.progreso(self.hechos, self.total)
                except BaseException:
                    pool.shutdown(wait=True, cancel_futures=True)
                    raise
                sin_arranque = rotos == len(trabajos)

        for rel, clave, md in trabajos:
            out = salidas.get(rel)
            if out is None:
                if sin_arranque:
                    self.nuevo[clave] = {
                        "sha256": "", "estado": "rechazado", "avisos": ["arranque_fallido"],
                        "md": None, "metadatos": None}
                else:
                    self.nuevo[clave] = {
                        "sha256": "", "estado": "no_soportado", "avisos": ["conversion_fallida"],
                        "md": None, "metadatos": None}
                continue
            entrada, markdown, igual = out
            if igual:
                self.nuevo[clave] = self.previos[clave]
                if _es_expandido(self.previos[clave]):
                    internas = self._internas(clave)
                    if internas is not None:
                        for k_int, e_int in internas.items():
                            self.nuevo[k_int] = e_int
                            md_int = e_int.get("md")
                            if isinstance(md_int, str):
                                self.reservados.add(md_int.casefold())
                                partes = md_int.split("/")
                                for i in range(len(partes) - 1):
                                    self.dirs.add("/".join(partes[: i + 1]).casefold())
                continue
            self.reconvertidos += 1
            entrada["md"] = None
            if markdown is not None:
                if _escribir_md(self.destino_r, self.origen_r, md, markdown):
                    entrada["md"] = md
                else:
                    entrada["estado"], entrada["avisos"] = (
                        "no_soportado", [*entrada["avisos"], "escritura_fallida"])
            self.nuevo[clave] = entrada

            # Expandir comprimidos marcados por el worker
            if rel in grupos and entrada["avisos"] == ["archivo_grande"]:
                entrada["avisos"] = ["comprimido_demasiado_grande"]
            elif rel in grupos and entrada["sha256"]:
                partes = [base / parte for parte in grupos[rel]]
                usados[rel] = self._expandir(base / rel, prefijo + rel, clave, profundidad, partes)
            elif "es_comprimido" in entrada.get("avisos", []):
                self._expandir(base / rel, prefijo + rel, clave, profundidad)

        sobrantes = []
        for primera, grupo in grupos.items():
            entrada = self.nuevo[_clave(prefijo + primera)]
            cantidad = usados.get(primera)
            avisos = ["volumen_de_comprimido"]
            if _es_expandido(entrada) and cantidad:
                sobrantes.extend(grupo[cantidad:])
                grupo = grupo[:cantidad]
            else:
                avisos.extend(entrada["avisos"])
            for parte in grupo[1:]:
                self.nuevo[_clave(prefijo + parte)] = {
                    "sha256": "", "estado": entrada["estado"], "avisos": avisos.copy(), "md": None,
                    "metadatos": None}
        if sobrantes:
            self._procesar(base, prefijo, profundidad, sobrantes, [], [])

    def _expandir(
        self, ruta: Path, rel: str, clave: str, profundidad: int,
        partes: list[Path] | None = None,
    ) -> int | None:
        """Expande el comprimido `ruta` (clave `clave`) y convierte su contenido bajo `rel/`."""
        avisos = [a for a in self.nuevo[clave]["avisos"] if a != "es_comprimido"]
        sha = self.nuevo[clave]["sha256"]
        if profundidad + 1 > self.limites.anidacion:
            self.nuevo[clave] = {"sha256": sha, "estado": "rechazado",
                                 "avisos": [*avisos, "anidacion"],
                                 "md": None, "metadatos": None}
            return
        if partes:
            tipo = "rar" if ruta.suffix.lower() == ".rar" else "7z"
            return self.desplegar(partes, tipo, clave, [], rel + "/", profundidad + 1)
        # se relee: el worker no devuelve los bytes
        datos, aviso = _leer_archivo(str(ruta), self.limites)
        if datos is None:
            estado = "rechazado" if aviso == "archivo_grande" else "no_soportado"
            self.nuevo[clave] = {"sha256": "", "estado": estado, "avisos": [*avisos, aviso],
                                 "md": None, "metadatos": None}
            return
        tipo = detectar_tipo(datos, os.path.splitext(ruta.name)[1].lower())
        if tipo not in COMPRIMIDOS:
            return  # cambio entre la conversion y la relectura: queda como lo dejo el worker
        self.desplegar(datos, tipo, clave, avisos, rel + "/", profundidad + 1, nombre=ruta.name)

    def desplegar(self, datos: bytes | list[Path], tipo: str, clave: str, avisos: list[str],
                  prefijo: str, profundidad: int, *, con_entrada: bool = True,
                  nombre: str = "contenido") -> int | None:
        """Extrae `datos` en una carpeta temporal privada y convierte su arbol con `prefijo`.
        La entrada del comprimido (`clave`) queda `ok` + `comprimido_expandido` o con la falla;
        con `con_entrada=False` solo aparece si falla."""
        sha = (self.nuevo[clave]["sha256"] if isinstance(datos, list)
               else hashlib.sha256(datos).hexdigest())
        if profundidad == 1:  # comprimido de primer nivel: los anidados comparten su presupuesto
            self._resto = [self.limites.comprimido_bytes, self.limites.comprimido_archivos]
        if self._resto[0] <= 0 or self._resto[1] <= 0:
            self.nuevo[clave] = {"sha256": sha, "estado": "rechazado",
                                 "avisos": [*avisos, "comprimido_demasiado_grande"], "md": None,
                                 "metadatos": None}  # fmt: skip
            return
        try:
            temporal = Path(
                tempfile.mkdtemp(prefix="docintake-comprimido-", dir=self.temporal_base))
            self.temporales.add(temporal.resolve())
            registrar(temporal)
        except OSError:
            self.nuevo[clave] = {"sha256": sha, "estado": "rechazado",
                                 "avisos": [*avisos, "sin_espacio_temporal"], "md": None,
                                 "metadatos": None}  # fmt: skip
            return
        try:
            limites = replace(
                self.limites, comprimido_bytes=self._resto[0],
                comprimido_archivos=self._resto[1])
            salida = _extraer(datos, tipo, temporal, limites, nombre)
            # lo extraido se descuenta del presupuesto del comprimido de arriba
            if salida.aviso is None:
                self._resto[0] -= sum(
                    f.stat().st_size for f in (temporal / "arbol").rglob("*") if f.is_file())
                self._resto[1] -= len(salida.archivos)
            if salida.aviso is not None:
                self.nuevo[clave] = {"sha256": sha, "estado": _estado_de(salida.aviso),
                                     "avisos": [*avisos, salida.aviso], "md": None,
                                     "metadatos": None}  # fmt: skip
                return
            if con_entrada:
                self.nuevo[clave] = {"sha256": sha, "estado": "ok",
                                     "avisos": [*avisos, "comprimido_expandido"], "md": None,
                                     "metadatos": None}  # fmt: skip
            for interna, aviso in salida.omitidos.items():
                self.nuevo[_clave(prefijo + interna)] = {
                    "sha256": "", "estado": "no_soportado", "avisos": [aviso], "md": None,
                    "metadatos": None,
                }  # fmt: skip
            self.arbol(temporal / "arbol", prefijo, profundidad)
            return salida.volumenes
        finally:
            shutil.rmtree(temporal, ignore_errors=True)
            olvidar(temporal)

    def cerrar(self) -> Manifiesto:
        """Borra .md viejos, escribe manifiesto atomico, loguea y devuelve el manifiesto."""
        from docintake import __version__

        vigentes = {e["md"] for e in self.nuevo.values() if e["md"]}
        for e in self.previos.values():
            md = e.get("md") if isinstance(e, dict) else None
            if isinstance(md, str) and md not in vigentes:
                p = _dentro(self.destino_r, self.origen_r, md)
                if p is not None and p.suffix == ".md" and p.is_file():
                    comprobar_salida()
                    p.unlink()

        manifiesto: Manifiesto = {"version": __version__, "metadatos": self.metadatos,
                                  "limites": asdict(self.limites), "archivos": self.nuevo}
        _escribir_atomico(
            self.destino_r / "manifiesto.json",
            json.dumps(manifiesto, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        )
        _log.info(
            "carpeta archivos=%d reconvertidos=%d enlaces=%d",
            len(self.nuevo), self.reconvertidos, self.enlaces,
        )
        return manifiesto




def _preparar(
    procesos: int, reciclar_cada: int, destino: Path
) -> tuple[Path, dict[str, Any], bool, Any, str | None]:
    """Validaciones comunes de una corrida.

    Devuelve (destino resuelto, manifiesto previo, misma version, limites previos, modo previo)."""
    from docintake import __version__
    from docintake.aislamiento import verificar_guarda

    verificar_guarda()
    if procesos < 1 or reciclar_cada < 1:
        raise ValueError("procesos y reciclar_cada deben ser >= 1")
    destino_r = Path(destino).resolve()
    previo = _cargar_previo(destino_r)
    return (destino_r, previo.get("archivos", {}), previo.get("version") == __version__,
            previo.get("limites"), previo.get("metadatos"))


def _base_temporal(origen_r: Path, destino_r: Path) -> Path | None:
    """`destino_r` si el temporal del sistema es `origen_r` o esta dentro de el; si no, None.

    Alli no se puede extraer: se escribiria en origen y el recorrido veria lo extraido. None es el
    temporal del sistema. `convertir_carpeta` crea en `destino_r` una carpeta `.docintake-tmp-*`
    nueva y solo borra esa."""
    sistema = Path(tempfile.gettempdir()).resolve()
    if sistema == origen_r or sistema.is_relative_to(origen_r):
        return destino_r
    return None


def _mismos(previos_lim: Any, limites: Limites) -> bool:
    """True si el manifiesto previo trae exactamente estos limites (algo raro es un cambio)."""
    return isinstance(previos_lim, dict) and previos_lim == asdict(limites)


def convertir_carpeta(
    origen: Path,
    destino: Path,
    *,
    limites: Limites | None = None,
    procesos: int = 2,
    reciclar_cada: int = 50,
    metadatos: Modo = "basicos",
    progreso: Callable[[int, int], None] | None = None,
) -> Manifiesto:
    """Convierte cada archivo de `origen` a `destino/<ruta>.md` y devuelve el manifiesto.

    Los comprimidos que encuentra se expanden (ver el docstring del modulo).

    `progreso` (si no es None) es invocable con `(hechos, total)`: una vez al conocer los
    trabajos nuevos (total sube) y una por trabajo terminado (hechos sube en 1), siempre desde el
    hilo que llamo. Sin trabajos no hay llamadas. Algo que no sea None ni invocable lanza
    TypeError antes de tocar destino. Si una llamada lanza, la excepcion cancela la corrida y no
    se escribe el manifiesto.

    Usa procesos `spawn`, que vuelven a importar el script principal: el script que llama necesita
    la guarda `if __name__ == "__main__":`. Sin ella, el hijo lanza RuntimeError con ese mensaje
    (sale por stderr) al reimportar el script y cada archivo sale
    `rechazado` + `arranque_fallido` en el acto."""
    validar_modo(metadatos)
    if progreso is not None and not callable(progreso):
        raise TypeError("progreso debe ser invocable o None")
    destino_r, previos, mismo_version, previos_lim, previo_metadatos = _preparar(
        procesos, reciclar_cada, destino)
    limites = limites or Limites()
    origen_r = Path(origen).resolve()
    if not origen_r.is_dir():
        raise ValueError("origen debe ser un directorio existente")
    if destino_r == origen_r or origen_r in destino_r.parents or destino_r in origen_r.parents:
        raise ValueError("origen y destino no pueden solaparse")
    destino_r.mkdir(parents=True, exist_ok=True)
    base = _base_temporal(origen_r, destino_r)
    if base is not None:
        # Nombre nuevo y aleatorio: nunca se reutiliza ni se borra una carpeta ajena (ni un enlace
        # con ese nombre). Si destino no admite escribir, falla aqui como fallaria el manifiesto.
        base = Path(tempfile.mkdtemp(prefix=".docintake-tmp-", dir=base))
        registrar(base)
    corrida = _Corrida(destino_r, origen_r, limites, procesos, reciclar_cada, previos,
                       mismo_version,
                       _mismos(previos_lim, limites), previo_metadatos == metadatos, metadatos,
                       base, progreso=progreso)
    try:
        corrida.arbol(origen_r, "", 0)
        return corrida.cerrar()
    finally:
        if base is not None:
            shutil.rmtree(base, ignore_errors=True)
            olvidar(base)


def convertir_comprimido(
    origen: Path,
    destino: Path,
    *,
    limites: Limites | None = None,
    procesos: int = 2,
    reciclar_cada: int = 50,
    metadatos: Modo = "basicos",
    progreso: Callable[[int, int], None] | None = None,
) -> Manifiesto:
    """Expande un comprimido en una carpeta temporal privada y convierte su contenido.

    Admite `.zip`, `.rar`, `.7z`, `.tar`, `.gz` y `.bz2`. Como `convertir_carpeta`: mismo
    manifiesto, con las rutas internas del comprimido como claves. Si el comprimido no se puede
    abrir, el manifiesto trae una sola entrada (su nombre) con el estado y el aviso. Lanza
    ValueError si `origen` no es un comprimido. Necesita la misma guarda `__main__`.

    `progreso` (si no es None) es invocable con `(hechos, total)`: una vez al conocer los
    trabajos nuevos (total sube) y una por trabajo terminado (hechos sube en 1), siempre desde el
    hilo que llamo. Sin trabajos no hay llamadas. Algo que no sea None ni invocable lanza
    TypeError antes de tocar destino. Si una llamada lanza, la excepcion cancela la corrida y no
    se escribe el manifiesto."""
    validar_modo(metadatos)
    if progreso is not None and not callable(progreso):
        raise TypeError("progreso debe ser invocable o None")
    destino_r, previos, mismo_version, previos_lim, previo_metadatos = _preparar(
        procesos, reciclar_cada, destino)
    limites = limites or Limites()
    origen_r = Path(origen).resolve()
    if not origen_r.is_file():
        raise ValueError("origen debe ser un archivo comprimido existente")
    if destino_r == origen_r:
        raise ValueError("origen y destino no pueden solaparse")
    datos, aviso = _leer_archivo(str(origen_r), limites)
    if aviso == "archivo_grande":
        raise ValueError("origen supera comprimido_entrada_bytes")
    tipo = detectar_tipo(datos, origen_r.suffix.lower()) if datos is not None else ""
    if datos is None or tipo not in COMPRIMIDOS:
        raise ValueError("origen no es un comprimido zip, rar, 7z, tar, gz o bz2")
    destino_r.mkdir(parents=True, exist_ok=True)
    # origen_r es el propio archivo: _dentro nunca deja escribir ni borrar sobre el.
    corrida = _Corrida(destino_r, origen_r, limites, procesos, reciclar_cada, previos,
                       mismo_version,
                       _mismos(previos_lim, limites), previo_metadatos == metadatos, metadatos,
                       progreso=progreso)
    corrida.desplegar(
        datos, tipo, _clave(origen_r.name), [], "", 1, con_entrada=False, nombre=origen_r.name)
    return corrida.cerrar()
