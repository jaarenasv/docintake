"""Tipos del resultado de la conversion. Inmutables y serializables a JSON."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Literal

Estado = Literal["ok", "parcial", "requiere_ocr", "no_soportado", "rechazado"]

_ESTADOS = ("ok", "parcial", "requiere_ocr", "no_soportado", "rechazado")


@dataclass(frozen=True)
class Limites:
    """Topes de la conversion. Los valores por defecto son el maximo: solo se pueden bajar."""

    archivo_bytes: int = 50 * 2**20
    zip_bytes: int = 100 * 2**20
    pdf_paginas: int = 500
    filas_hoja: int = 20_000
    adjuntos: int = 20
    anidacion: int = 2
    segundos: int = 120
    # tamano del propio comprimido (.zip/.rar/.7z/.tar/.gz/.bz2/.tgz/.tbz2)
    comprimido_entrada_bytes: int = 500 * 2**20
    comprimido_bytes: int = 2 * 2**30  # total descomprimido
    comprimido_archivos: int = 5_000  # numero de entradas
    imagenes_ocr: int = 50

    def __post_init__(self) -> None:
        for campo in fields(self):
            valor = getattr(self, campo.name)
            maximo = campo.default
            if isinstance(valor, bool) or not isinstance(valor, int):
                raise ValueError(f"{campo.name} debe ser un entero")
            minimo = 0 if campo.name == "imagenes_ocr" else 1
            if valor < minimo:
                raise ValueError(f"{campo.name} debe ser al menos {minimo}")
            if valor > maximo:
                raise ValueError(f"{campo.name} no puede superar {maximo}")


@dataclass(frozen=True)
class Procedencia:
    nombre: str
    sha256: str
    tipo: str
    bytes: int
    paginas: int | None
    hojas: tuple[str, ...] | None
    version_docintake: str
    metadatos: dict[str, str] | None = field(default=None, hash=False)


@dataclass(frozen=True)
class Bloque:
    """Tramo del Markdown ubicado en el original. Offsets en caracteres del Markdown."""

    ref: str
    inicio: int
    fin: int


@dataclass(frozen=True)
class Tramo:
    """Lo que devuelven los conversores: texto y su referencia en el original."""

    ref: str
    texto: str


@dataclass(frozen=True)
class Resultado:
    estado: Estado
    markdown: str
    procedencia: Procedencia
    bloques: tuple[Bloque, ...]
    avisos: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        p = self.procedencia
        return {
            "estado": self.estado,
            "markdown": self.markdown,
            "procedencia": {
                "nombre": p.nombre,
                "sha256": p.sha256,
                "tipo": p.tipo,
                "bytes": p.bytes,
                "paginas": p.paginas,
                "hojas": list(p.hojas) if p.hojas is not None else None,
                "version_docintake": p.version_docintake,
                "metadatos": p.metadatos,
            },
            "bloques": [{"ref": b.ref, "inicio": b.inicio, "fin": b.fin} for b in self.bloques],
            "avisos": list(self.avisos),
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Resultado:
        if d["estado"] not in _ESTADOS:
            raise ValueError("estado desconocido")
        p = d["procedencia"]
        hojas = p["hojas"]
        return cls(
            estado=d["estado"],
            markdown=d["markdown"],
            procedencia=Procedencia(
                nombre=p["nombre"],
                sha256=p["sha256"],
                tipo=p["tipo"],
                bytes=p["bytes"],
                paginas=p["paginas"],
                hojas=tuple(hojas) if hojas is not None else None,
                version_docintake=p["version_docintake"],
                metadatos=p.get("metadatos"),
            ),
            bloques=tuple(Bloque(b["ref"], b["inicio"], b["fin"]) for b in d["bloques"]),
            avisos=tuple(d["avisos"]),
        )
