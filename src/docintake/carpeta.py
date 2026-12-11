"""`convertir_carpeta`: convierte un arbol de documentos a Markdown, de forma idempotente.

Manifiesto (`destino/manifiesto.json`, UTF-8, claves ordenadas, escritura atomica):
`{"version": <version_docintake>, "archivos": {ruta_relativa: {sha256, estado, avisos, md}}}`.
- `md` es la ruta relativa (a `destino`) del `.md`; solo se escribe para `ok` y `parcial`,
  en los demas estados es `null`.
- Los enlaces simbolicos (archivo o directorio) y, en Windows, las junctions y demas reparse
  points que redirigen a otro nombre nunca se siguen: salen con estado `no_soportado` y aviso
  `enlace_simbolico`. Cada archivo se mira con `lstat`, se abre (con O_NOFOLLOW donde existe), se
  exige que el descriptor sea el mismo archivo `(st_dev, st_ino)` que vio el `lstat` y se lee una
  sola vez. Las carreras sobre los componentes de directorio de la ruta se aceptan, tambien en
  Windows (no hay forma portable de evitarlas).
- Las claves del manifiesto son siempre UTF-8 valido (nombres no UTF-8 salen con `\\xNN`).
- `origen` y `destino` no pueden solaparse, y nunca se escribe ni borra nada que resuelva dentro de `origen`. Ocultos (`.x`) y bloqueos de Office (`~$x`) se saltan sin rastro.
- Un archivo no se reconvierte si su sha-256 y la version de docintake coinciden con el
  manifiesto previo y su `.md` existe. Un sha-256 vacio (rechazado por tamano sin leerlo)
  se reevalua siempre, porque solo cuesta un `stat`.
- `origen` solo se lee; nada se escribe, mueve ni renombra alli.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import multiprocessing
import os
import stat
import tempfile
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

from docintake import registro
from docintake.nucleo import convertir
from docintake.deteccion import es_comprimido_por_firma
from docintake.tipos import Limites

_log = logging.getLogger("docintake")

Manifiesto = dict[str, Any]

_SUSTITUTO_DE_NOMBRE = 0x20000000  # bit "name surrogate" de las etiquetas reparse: symlink, junction, LX
_MAX_COMPONENTE = 150  # caracteres por componente del nombre de salida
_MAX_BYTES = 200  # bytes UTF-8 por componente (los sistemas de archivos topan en 255)


def _sanear(parte: str) -> str:
    limpio = "".join("_" if (c in "/\\" or not c.isprintable()) else c for c in parte)
    return "_" if limpio in ("", ".", "..") else limpio


def _corto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8", "surrogatepass")).hexdigest()[:8]


def _componente(parte: str, ruta: str, es_archivo: bool) -> str:
    """Un componente seguro. Si hubo que cambiarlo o acortarlo, lleva el sha-256 corto de la ruta."""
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
    """Nombre de salida unico: ningun archivo comparte nombre con otro archivo ni con un directorio."""
    partes = rel.split("/")
    comp = [
        _componente(p, "/".join(partes[: i + 1]), i == len(partes) - 1) for i, p in enumerate(partes)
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


def _listar(origen: Path) -> tuple[list[str], list[str], list[str]]:
    """(archivos regulares, enlaces, directorios ilegibles) como rutas relativas con '/'.
    Sin seguir enlaces simbolicos ni junctions."""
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
                pila.append((Path(e.path), rel + "/"))
            elif e.is_file(follow_symlinks=False):
                archivos.append(rel)
    return sorted(archivos), sorted(enlaces), sorted(ilegibles)


def _leer_archivo(ruta: str, limites: Limites) -> tuple[bytes | None, str | None]:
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
            cabecera = f.read(8)
            tope = (limites.comprimido_entrada_bytes if es_comprimido_por_firma(cabecera)
                    else limites.archivo_bytes)  # fmt: skip
            if st.st_size > tope:
                return None, "archivo_grande"  # sin leer el resto
            f.seek(0)
            return f.read(tope + 1), None
    except OSError:
        return None, "no_legible"
    finally:
        os.close(fd)


def _trabajar(
    ruta: str, nombre: str, limites: Limites, sha_previo: str | None
) -> tuple[dict[str, Any], str | None, bool]:
    """Trabajo del worker: un solo open/read; hash y conversion salen de los mismos bytes.
    Devuelve (entrada sin md, markdown, sin_cambio). `convertir` abre su hijo aislado con topes."""
    datos, aviso = _leer_archivo(ruta, limites)
    if datos is None:
        estado = "rechazado" if aviso == "archivo_grande" else "no_soportado"
        return {"sha256": "", "estado": estado, "avisos": [aviso]}, None, False
    sha = hashlib.sha256(datos).hexdigest()
    if sha == sha_previo:
        return {"sha256": sha}, None, True
    r = convertir(datos, nombre, limites=limites)
    md = r.markdown if r.estado in ("ok", "parcial") else None
    return {"sha256": sha, "estado": r.estado, "avisos": list(r.avisos)}, md, False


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


def _resultado_final(e: dict[str, Any], md: str, destino: Path, origen: Path) -> bool:
    """El resultado previo se puede reutilizar: ok/parcial con su .md presente, o un estado final sin .md.
    No son finales y se reintentan: una escritura fallida, lo que dependia de un programa que faltaba
    (LibreOffice, OCR) y los fallos pasajeros del entorno (arranque, directorio temporal)."""
    if not isinstance(e["avisos"], list) or not isinstance(e["estado"], str):
        return False
    if e["estado"] in ("ok", "parcial"):
        return e["md"] == md and (_dentro(destino, origen, md) or Path("/-")).is_file()
    return e["md"] is None and not _REINTENTAR.intersection(e["avisos"])


_REINTENTAR = frozenset(
    {"escritura_fallida", "requiere_libreoffice", "ocr_no_disponible", "arranque_fallido", "sin_espacio_temporal"}
)


def _escribir_atomico(ruta: Path, contenido: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-docintake-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(contenido)
        os.replace(tmp, ruta)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _escribir_md(destino: Path, origen: Path, md: str, contenido: str) -> bool:
    """Escribe `destino/md` solo si queda dentro de destino y fuera de origen (tambien via enlaces)."""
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


def convertir_carpeta(
    origen: Path,
    destino: Path,
    *,
    limites: Limites | None = None,
    procesos: int = 2,
    reciclar_cada: int = 50,
) -> Manifiesto:
    """Convierte cada archivo de `origen` a `destino/<ruta>.md` y devuelve el manifiesto.

    Usa procesos `spawn`, que vuelven a importar el script principal: el script que llama necesita la
    guarda `if __name__ == "__main__":`. Sin ella, el hijo lanza RuntimeError con ese mensaje (sale por stderr)
    al reimportar el script y cada archivo sale `rechazado` + `arranque_fallido` en el acto."""
    from docintake import __version__
    from docintake.aislamiento import verificar_guarda

    verificar_guarda()
    if procesos < 1 or reciclar_cada < 1:
        raise ValueError("procesos y reciclar_cada deben ser >= 1")
    limites = limites or Limites()
    origen_r = Path(origen).resolve()
    destino_r = Path(destino).resolve()
    if not origen_r.is_dir():
        raise ValueError("origen debe ser un directorio existente")
    if (
        destino_r == origen_r
        or origen_r in destino_r.parents
        or destino_r in origen_r.parents
    ):
        raise ValueError("origen y destino no pueden solaparse")
    destino_r.mkdir(parents=True, exist_ok=True)

    previo = _cargar_previo(destino_r)
    mismo_version = previo.get("version") == __version__
    previos: dict[str, Any] = previo.get("archivos", {})
    archivos, enlaces, ilegibles = _listar(origen_r)

    reservados: set[str] = {"manifiesto.json"}
    dirs: set[str] = set()
    nuevo: dict[str, dict[str, Any]] = {}
    trabajos: list[tuple[str, str, str]] = []  # (rel, clave, md)
    sha_previos: dict[str, str | None] = {}
    for rel in archivos:
        clave = _clave(rel)
        md = _ruta_md(rel, reservados, dirs)
        e = previos.get(clave)
        sha_previo = None
        if (
            mismo_version and isinstance(e, dict)
            and set(e) == {"sha256", "estado", "avisos", "md"}
            and isinstance(e["sha256"], str) and e["sha256"]
            and _resultado_final(e, md, destino_r, origen_r)
        ):  # fmt: skip
            sha_previo = e["sha256"]
        sha_previos[rel] = sha_previo
        trabajos.append((rel, clave, md))
    for rel in enlaces:
        nuevo[_clave(rel)] = {
            "sha256": "", "estado": "no_soportado", "avisos": ["enlace_simbolico"], "md": None,
        }  # fmt: skip

    for rel in ilegibles:
        nuevo[_clave(rel)] = {
            "sha256": "", "estado": "no_soportado", "avisos": ["no_legible"], "md": None,
        }  # fmt: skip

    salidas: dict[str, tuple[dict[str, Any], str | None, bool] | None] = {}
    sin_arranque = False
    if trabajos:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=procesos, mp_context=ctx, max_tasks_per_child=reciclar_cada,
            initializer=registro.restaurar, initargs=(registro.estado(),)
        ) as pool:
            futuros = {
                rel: pool.submit(
                    _trabajar, str(origen_r / rel), rel.rsplit("/", 1)[-1], limites, sha_previos[rel]
                )
                for rel, _, _ in trabajos
            }
            rotos = 0
            for rel, fut in futuros.items():
                try:
                    salidas[rel] = fut.result()
                except BrokenProcessPool:
                    salidas[rel] = None
                    rotos += 1
                except Exception:  # un worker caido no tumba la corrida
                    salidas[rel] = None
        # Si ningun worker llego a devolver nada y el pool se rompio, los procesos no pudieron arrancar
        # (p. ej. el script sin la guarda __main__): es un fallo de arranque, no del documento.
        sin_arranque = rotos == len(trabajos)

    reconvertidos = 0
    for rel, clave, md in trabajos:
        out = salidas.get(rel)
        if out is None:
            if sin_arranque:
                nuevo[clave] = {"sha256": "", "estado": "rechazado", "avisos": ["arranque_fallido"], "md": None}
            else:
                nuevo[clave] = {"sha256": "", "estado": "no_soportado", "avisos": ["conversion_fallida"], "md": None}
            continue
        entrada, markdown, igual = out
        if igual:
            nuevo[clave] = previos[clave]
            continue
        reconvertidos += 1
        entrada["md"] = None
        if markdown is not None:
            if _escribir_md(destino_r, origen_r, md, markdown):
                entrada["md"] = md
            else:
                entrada["estado"], entrada["avisos"] = "no_soportado", [*entrada["avisos"], "escritura_fallida"]
        nuevo[clave] = entrada

    # Borra solo .md que el manifiesto previo dice haber escrito y que ya no corresponden a ninguno vigente.
    vigentes = {e["md"] for e in nuevo.values() if e["md"]}
    for e in previos.values():
        md = e.get("md") if isinstance(e, dict) else None
        if isinstance(md, str) and md not in vigentes:
            p = _dentro(destino_r, origen_r, md)
            if p is not None and p.suffix == ".md" and p.is_file():
                p.unlink()

    manifiesto: Manifiesto = {"version": __version__, "archivos": nuevo}
    _escribir_atomico(
        destino_r / "manifiesto.json",
        json.dumps(manifiesto, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
    )
    _log.info(
        "carpeta archivos=%d reconvertidos=%d enlaces=%d",
        len(nuevo), reconvertidos, len(enlaces),
    )
    return manifiesto
