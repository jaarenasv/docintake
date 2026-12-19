"""docintake: documentos a Markdown con procedencia."""

__version__ = "0.3.1"

from docintake import formatos, registro  # noqa: F401  (los formatos se registran al importarse)
from docintake.carpeta import Manifiesto, convertir_carpeta, convertir_comprimido
from docintake.dato import como_dato
from docintake.deteccion import detectar_tipo
from docintake.doctor import Componente, Diagnostico, diagnosticar, diagnosticar_ocr
from docintake.nucleo import convertir
from docintake.ocr import ocr_disponible
from docintake.render import RenderFallido, renderizar_paginas
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Bloque, Estado, Limites, Procedencia, Resultado, Tramo
from docintake.trozos import Trozo, trocear


registro._INTERNOS = frozenset(registro._CONVERSORES)  # los formatos ya se registraron


__all__ = [
    "Bloque",
    "Componente",
    "Contexto",
    "Conversion",
    "Diagnostico",
    "Estado",
    "Limites",
    "Manifiesto",
    "Procedencia",
    "RenderFallido",
    "Resultado",
    "Tramo",
    "Trozo",
    "__version__",
    "como_dato",
    "convertir",
    "convertir_carpeta",
    "convertir_comprimido",
    "detectar_tipo",
    "diagnosticar",
    "diagnosticar_ocr",
    "ocr_disponible",
    "registrar",
    "renderizar_paginas",
    "trocear",
]
