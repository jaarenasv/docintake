"""`convertir`: valida, aplica topes, despacha al conversor en un hijo y arma el Resultado."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from docintake import registro
from docintake._temporales import olvidar, registrar
from docintake.aislamiento import MEMORIA_POR_DEFECTO, Falla, ejecutar_aislado, verificar_guarda
from docintake.deteccion import COMPRIMIDOS, detectar_tipo, es_comprimido_por_firma
from docintake.metadatos import aplicar, Modo, validar_modo
from docintake.zipguard import revisar_zip
from docintake.tipos import Bloque, Estado, Limites, Procedencia, Resultado, Tramo

_log = logging.getLogger("docintake")

_EXTENSIONES = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx", ".eml": "eml",
    ".html": "html", ".htm": "html", ".csv": "csv", ".rtf": "rtf",
    ".odt": "odt", ".ods": "ods", ".odp": "odp",
    ".txt": "texto", ".md": "texto", ".log": "texto", ".json": "json", ".xml": "xml",
    ".png": "imagen", ".jpg": "imagen", ".jpeg": "imagen", ".tif": "imagen", ".tiff": "imagen",
    ".doc": "ole", ".xls": "ole", ".ppt": "ole", ".msg": "msg",
    ".zip": "zip", ".rar": "rar", ".7z": "7z", ".tar": "tar",
    ".gz": "gz", ".tgz": "gz", ".bz2": "bz2", ".tbz2": "bz2",
}  # fmt: skip

_FALLAS = {
    "tiempo": ("rechazado", "tiempo"),
    "arranque": ("rechazado", "arranque_fallido"),
    "hijo_caido": ("rechazado", "hijo_caido"),
    "memoria": ("rechazado", "memoria"),
    "error": ("no_soportado", "conversion_fallida"),
}


_MARCA_FALSA = re.compile(r"<!--(\s*)docintake", re.IGNORECASE)


def _ref_seguro(ref: str) -> str:
    """Una ref no puede cerrar el comentario ni partir la linea del marcador."""
    ref = "".join("_" if (c in "<>" or not c.isprintable()) else c for c in ref)
    return ref.replace("--", "-_")


def _tope_entrada(cabecera: bytes, limites: Limites) -> int:
    """Un comprimido tiene su propio tope de entrada; el resto, el de archivo."""
    if es_comprimido_por_firma(cabecera):
        return limites.comprimido_entrada_bytes
    return limites.archivo_bytes


def _nombre_log(nombre: str) -> str:
    return "".join(c if c.isprintable() else "_" for c in nombre[:8])


def armar_markdown(tramos: list[Tramo]) -> tuple[str, tuple[Bloque, ...]]:
    partes: list[str] = []
    bloques: list[Bloque] = []
    pos = 0
    for t in tramos:
        marca = f"<!-- docintake: {_ref_seguro(t.ref).replace(':', '=')} -->\n"
        texto = _MARCA_FALSA.sub(r"&lt;!--\1docintake", t.texto)
        partes.append(marca)
        pos += len(marca)
        bloques.append(Bloque(t.ref, pos, pos + len(texto)))
        partes.append(texto + "\n\n")
        pos += len(texto) + 2
    return "".join(partes), tuple(bloques)


def convertir(
    datos: bytes | Path,
    nombre: str,
    *,
    limites: Limites | None = None,
    contrasena: str | None = None,
    metadatos: Modo = "basicos",
) -> Resultado:
    """Convierte un documento a Markdown con procedencia.

    Los problemas del documento salen como `estado`; solo el mal uso de argumentos lanza excepcion.

    Cada conversion corre en un proceso hijo iniciado con `spawn` en todos los sistemas, que vuelve
    a importar el script principal: el script que llama necesita la guarda
    `if __name__ == "__main__":`. Sin ella, el hijo lanza RuntimeError con ese mensaje
    (sale por stderr) al reimportar el script y cada archivo sale
    `rechazado` + `arranque_fallido` en el acto."""
    verificar_guarda()
    if not isinstance(nombre, str):
        raise TypeError("nombre debe ser str")
    if not isinstance(datos, bytes | Path):
        raise TypeError("datos debe ser bytes o Path")
    if contrasena is not None and not isinstance(contrasena, str):
        raise TypeError("contrasena debe ser str")
    validar_modo(metadatos)
    limites = limites or Limites()
    inicio = time.monotonic()

    if isinstance(datos, Path):
        tamano = datos.stat().st_size
        with datos.open("rb") as f:
            cabecera = f.read(512)  # solo la firma: decide el tope sin leer el archivo
        if tamano > _tope_entrada(cabecera, limites):
            grande = _geotiff_grande(datos, cabecera, nombre, tamano, inicio, limites, metadatos)
            if grande is not None:
                return grande
            # Sin leerlo: ni hash ni contenido; el sha-256 queda vacio.
            return _final(nombre, "", "desconocido", tamano, inicio,
                          "rechazado", ["archivo_grande"], metadatos=metadatos)  # fmt: skip
        contenido = datos.read_bytes()
    else:
        contenido = datos
    sha = hashlib.sha256(contenido).hexdigest()
    if len(contenido) > _tope_entrada(contenido[:512], limites):
        return _final(nombre, sha, "desconocido", len(contenido), inicio,
                      "rechazado", ["archivo_grande"], metadatos=metadatos)  # fmt: skip

    ext = os.path.splitext(nombre)[1].lower()
    tipo = detectar_tipo(contenido, ext)
    if tipo not in COMPRIMIDOS and len(contenido) > limites.archivo_bytes:
        # El tope mayor de la firma PK solo vale para un zip de verdad, no para un .docx.
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "rechazado", ["archivo_grande"], metadatos=metadatos)  # fmt: skip
    avisos: list[str] = []
    esperado = _EXTENSIONES.get(ext) or registro._EXTENSIONES_REGISTRADAS.get(ext)
    compatibles = {esperado, tipo} in ({"msg", "ole"}, {"texto", "csv"})
    if esperado is not None and esperado != tipo and not compatibles:
        avisos.append("extension_no_coincide")

    if tipo == "7z" and nombre.lower().endswith(".7z.001"):
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "no_soportado", [*avisos, "comprimido_por_volumenes"], metadatos=metadatos)
    if tipo in COMPRIMIDOS:
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "no_soportado", [*avisos, "es_comprimido"], metadatos=metadatos)  # fmt: skip
    if tipo == "zip_volumenes":
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "no_soportado", [*avisos, "comprimido_por_volumenes"], metadatos=metadatos)

    if (
        tipo == "desconocido"
        and contenido.startswith(b"PK\x03\x04")
        and revisar_zip(contenido, limites.zip_bytes) == "zip_corrupto"
    ):
        # Zip que de verdad no se puede abrir (truncado o corrupto).
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "no_soportado", [*avisos, "zip_corrupto"], metadatos=metadatos)  # fmt: skip
    fn = registro.obtener(tipo)
    if fn is None:  # ole, desconocido o sin conversor todavia
        sin_conversor = "requiere_ocr" if tipo == "imagen" else "no_soportado"
        return _final(nombre, sha, tipo, len(contenido), inicio, sin_conversor, avisos,
                      metadatos=metadatos)

    # directorio de trabajo privado (0700) del padre; el hijo escribe ahi sus copias y el
    # padre lo borra aunque el hijo muera a SIGKILL. La contrasena viaja solo por los argumentos.
    try:
        trabajo = tempfile.mkdtemp(prefix="docintake-")
    except OSError:  # disco lleno o sin permisos
        return _final(nombre, sha, tipo, len(contenido), inicio,
                      "rechazado", [*avisos, "sin_espacio_temporal"],
                      metadatos=metadatos)  # fmt: skip
    registrar(trabajo)
    try:
        contexto = registro.Contexto(
            limites=limites,
            extension=ext,
            contrasena=contrasena,
            trabajo=Path(trabajo),
            _fin=inicio + limites.segundos,
            _registro=dict(registro._CONVERSORES),
            # Los adjuntos (eml) se detectan en el hijo, donde no estan las firmas ni extensiones
            # registradas en el padre: viajan con el contexto.
            _extra={
                "deteccion": {"firmas": dict(registro._FIRMAS),
                              "extensiones": dict(registro._EXTENSIONES_REGISTRADAS)},
                "metadatos": metadatos,
            },
        )
        salida = ejecutar_aislado(
            fn, contenido, contexto,
            segundos=limites.segundos, memoria_bytes=MEMORIA_POR_DEFECTO,
        )  # fmt: skip
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
        olvidar(trabajo)
    if isinstance(salida, Falla):
        estado, codigo = _FALLAS.get(salida.codigo, ("no_soportado", "conversion_fallida"))
        return _final(nombre, sha, tipo, len(contenido), inicio, estado, [*avisos, codigo],
                      metadatos=metadatos)
    avisos.extend(salida.avisos)
    markdown, bloques = armar_markdown(salida.tramos)
    if salida.estado in ("ok", "parcial") and not any(t.texto.strip() for t in salida.tramos):
        return _final(nombre, sha, tipo, len(contenido), inicio, "no_soportado",
                      [*avisos, "sin_texto"], salida.paginas, salida.hojas,
                      metadatos=metadatos, metadatos_crudos=salida.metadatos)  # fmt: skip
    return _final(nombre, sha, tipo, len(contenido), inicio, salida.estado, avisos,
                  salida.paginas, salida.hojas, markdown, bloques,
                  metadatos=metadatos, metadatos_crudos=salida.metadatos)  # fmt: skip


def _geotiff_grande(
    ruta: Path, cabecera: bytes, nombre: str, tamano: int, inicio: float, limites: Limites,
    metadatos: Modo,
) -> Resultado | None:  # fmt: skip
    """Metadatos de un GeoTIFF que supera el tope, sin cargar el archivo; None si no lo es."""
    if not cabecera.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return None
    from docintake.formatos import geotiff

    contexto = registro.Contexto(limites=limites, _fin=inicio + limites.segundos)
    salida = ejecutar_aislado(
        geotiff.convertir_ruta, str(ruta.resolve()), contexto,
        segundos=limites.segundos, memoria_bytes=MEMORIA_POR_DEFECTO,
    )  # fmt: skip
    if salida is None or isinstance(salida, Falla):
        return None
    with ruta.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    markdown, bloques = armar_markdown(salida.tramos)
    return _final(nombre, sha, "imagen", tamano, inicio, salida.estado, salida.avisos,
                  markdown=markdown, bloques=bloques, metadatos=metadatos)


def _final(
    nombre: str, sha: str, tipo: str, tamano: int, inicio: float, estado: Estado,
    avisos: list[str], paginas: int | None = None, hojas: tuple[str, ...] | None = None,
    markdown: str = "", bloques: tuple[Bloque, ...] = (), metadatos: Modo = "basicos",
    metadatos_crudos: dict | None = None,
) -> Resultado:  # fmt: skip
    from docintake import __version__

    if estado not in ("ok", "parcial"):
        markdown, bloques = "", ()  # sin entregas a medias (spec 4.1 y 4.3)
    _log.info(
        "convertido sha=%s nombre=%s tipo=%s bytes=%d estado=%s duracion_s=%.2f avisos=%s",
        sha[:12], _nombre_log(nombre), tipo, tamano, estado, time.monotonic() - inicio,
        ",".join(a.split(":", 1)[0] for a in avisos),
    )
    return Resultado(
        estado=estado,
        markdown=markdown,
        procedencia=Procedencia(nombre, sha, tipo, tamano, paginas, hojas, __version__,
                                aplicar(metadatos_crudos, metadatos)),
        bloques=bloques,
        avisos=tuple(avisos),
    )
