"""docintake: documentos a Markdown con procedencia."""

__version__ = "0.1.0"

from docintake import formatos  # noqa: F401  (los formatos se registran al importarse)
from docintake.carpeta import Manifiesto, convertir_carpeta
from docintake.dato import como_dato
from docintake.deteccion import detectar_tipo
from docintake.doctor import Componente, Diagnostico, diagnosticar_ocr
from docintake.nucleo import convertir
from docintake.ocr import ocr_disponible
from docintake.render import RenderFallido, renderizar_paginas
from docintake.tipos import Bloque, Estado, Limites, Procedencia, Resultado, Tramo


__all__ = [
    "Bloque",
    "Componente",
    "Diagnostico",
    "Estado",
    "Limites",
    "Manifiesto",
    "Procedencia",
    "RenderFallido",
    "Resultado",
    "Tramo",
    "__version__",
    "como_dato",
    "convertir",
    "convertir_carpeta",
    "detectar_tipo",
    "diagnosticar_ocr",
    "ocr_disponible",
    "renderizar_paginas",
]
