"""Herramientas puras del servidor MCP: rutas permitidas, conversion envuelta y resumen."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from docintake import convertir, convertir_carpeta, convertir_comprimido
from docintake._saneado import visible
from docintake.dato import como_dato
from docintake.doctor import diagnosticar
from docintake.tipos import Resultado

MAX_RESPUESTA = 200_000
MAX_PROBLEMAS = 100

# Mensajes de error de carpeta.py (en espanol) -> ingles, para que el agente MCP los lea en ingles.
# Se aplica solo a convertir_carpeta y convertir_comprimido (rutas de carpeta/comprimido).
_EN_INGLES = {
    "origen debe ser un directorio existente": "source must be an existing folder",
    "origen y destino no pueden solaparse": "source and destination must not overlap",
    "origen debe ser un archivo comprimido existente": "source must be an existing archive file",
    "origen supera comprimido_entrada_bytes": "source exceeds the archive input size limit",
    "origen no es un comprimido zip, rar, 7z, tar, gz o bz2": (
        "source is not a zip, rar, 7z, tar, gz or bz2 archive"
    ),
}


def _visible_ingles(mensaje: str) -> str:
    """Traduce los mensajes conocidos de carpeta.py; todo pasa por visible."""
    return visible(_EN_INGLES.get(mensaje, mensaje))


class RutaNoPermitida(ValueError):
    """Una ruta no esta permitida por las carpetas de lectura/escritura configuradas."""


@dataclass(frozen=True)
class Carpetas:
    leer: tuple[Path, ...]
    escribir: tuple[Path, ...]

    @classmethod
    def crear(cls, leer: Sequence[Path], escribir: Sequence[Path]) -> Carpetas:
        if not leer:
            raise ValueError("at least one --leer folder is required")
        leer_r = tuple(p.resolve() for p in leer)
        escribir_r = tuple(p.resolve() for p in escribir)
        for p in leer_r:
            if not p.is_dir():
                raise ValueError(visible(f"--leer folder does not exist: {p}"))
        for p in escribir_r:
            if not p.is_dir():
                raise ValueError(visible(f"--escribir folder does not exist: {p}"))
        for e in escribir_r:
            for base in leer_r:
                if e == base or e.is_relative_to(base) or base.is_relative_to(e):
                    raise ValueError(visible(f"--escribir and --leer folders overlap: {e}, {base}"))
        return cls(leer=leer_r, escribir=escribir_r)

    def para_leer(self, ruta: str) -> Path:
        p = Path(ruta)
        if not p.is_absolute():
            raise RutaNoPermitida(visible(f"path must be absolute: {ruta}"))
        p = p.resolve()
        if not any(p == base or p.is_relative_to(base) for base in self.leer):
            raise RutaNoPermitida(visible(f"path is outside the --leer folders: {ruta}"))
        return p

    def para_escribir(self, ruta: str) -> Path:
        if not self.escribir:
            raise RutaNoPermitida("no --escribir folder was given")
        p = Path(ruta)
        if not p.is_absolute():
            raise RutaNoPermitida(visible(f"path must be absolute: {ruta}"))
        p = p.resolve(strict=False)
        if not any(p == e or p.is_relative_to(e) for e in self.escribir):
            raise RutaNoPermitida(visible(f"path is outside the --escribir folders: {ruta}"))
        return p


def _truncado(resultado: Resultado) -> Resultado:
    """Recorta el Markdown que pasa del tope y lo anota en los avisos."""
    if len(resultado.markdown) <= MAX_RESPUESTA:
        return resultado
    return replace(resultado, markdown=resultado.markdown[:MAX_RESPUESTA],
                   avisos=(*resultado.avisos, "respuesta_truncada"))


def convertir_ruta(carpetas: Carpetas, ruta: str) -> dict:
    """Convierte un archivo y devuelve {"documento", "estado", "avisos"}."""
    p = carpetas.para_leer(ruta)
    if not p.is_file():
        raise RutaNoPermitida(visible(f"not a file: {ruta}"))
    resultado = _truncado(convertir(p, nombre=p.name))
    return {
        "documento": como_dato(resultado),
        "estado": resultado.estado,
        "avisos": [visible(a) for a in resultado.avisos],
    }


def _resumen(manifiesto: dict, destino: Path) -> dict:
    """Resumen de un manifiesto: destino, manifiesto, total, estados, problemas y omitidos."""
    archivos = manifiesto.get("archivos", {})
    total = len(archivos)
    estados: dict[str, int] = {}
    problemas: list[dict] = []
    for rel, entrada in archivos.items():
        estado = entrada.get("estado", "desconocido")
        estados[estado] = estados.get(estado, 0) + 1
        if estado != "ok":
            problemas.append({
                "ruta": visible(rel),
                "estado": visible(estado),
                "avisos": [visible(a) for a in entrada.get("avisos", [])],
            })
    problemas.sort(key=lambda p: p["ruta"])
    omitidos = max(0, len(problemas) - MAX_PROBLEMAS)
    problemas = problemas[:MAX_PROBLEMAS]
    return {
        "destino": visible(str(destino)),
        "manifiesto": visible(str(destino / "manifiesto.json")),
        "total": total,
        "estados": estados,
        "problemas": problemas,
        "problemas_omitidos": omitidos,
    }


def convertir_carpeta_ruta(
    carpetas: Carpetas,
    origen: str,
    destino: str,
    progreso: Callable[[int, int], None] | None = None,
) -> dict:
    """Convierte una carpeta y devuelve el resumen del manifiesto."""
    o = carpetas.para_leer(origen)
    d = carpetas.para_escribir(destino)
    try:
        manifiesto = convertir_carpeta(o, d, progreso=progreso)
    except ValueError as e:
        raise ValueError(_visible_ingles(str(e))) from e
    return _resumen(manifiesto, d)


def convertir_comprimido_ruta(
    carpetas: Carpetas,
    origen: str,
    destino: str,
    progreso: Callable[[int, int], None] | None = None,
) -> dict:
    """Convierte un comprimido y devuelve el resumen del manifiesto."""
    o = carpetas.para_leer(origen)
    d = carpetas.para_escribir(destino)
    try:
        manifiesto = convertir_comprimido(o, d, progreso=progreso)
    except ValueError as e:
        raise ValueError(_visible_ingles(str(e))) from e
    return _resumen(manifiesto, d)


def doctor_json() -> dict:
    """Diagnostico del OCR, LibreOffice y 7-Zip como JSON."""
    return diagnosticar().to_json()
