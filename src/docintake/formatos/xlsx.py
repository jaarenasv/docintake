"""XLSX con openpyxl en `read_only`: una tabla Markdown por hoja, con tope de filas.

Dos pasadas en paralelo: `data_only=True` da los valores guardados y `data_only=False` dice que
celdas tienen formula. Una formula sin valor guardado (libro nunca abierto en Excel) se avisa y
la celda queda vacia. En `read_only` no hay `merged_cells`: en OOXML el valor de una celda
combinada solo vive en la primera celda y las demas llegan vacias, que es lo que se emite.
Corre en el hijo aislado; nunca registra texto del documento.
"""

from __future__ import annotations

import datetime
import io
from itertools import zip_longest

from docintake.metadatos import de_ooxml
from docintake.formatos.tablas import tabla_markdown
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo
from docintake.zipguard import revisar_zip


def _valor(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        # Fecha con hora conserva la hora; a medianoche exacta es solo fecha (AAAA-MM-DD).
        if v.time() == datetime.time(0):
            return v.date().isoformat()
        return v.isoformat(sep=" ")
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, datetime.time):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


MAX_COLUMNAS = 1000  # por fila; el resto se descarta con aviso `columnas_truncadas`


def _hoja(ws_val, ws_form, tope: int) -> tuple[list[list[str]], bool, bool, bool]:
    """(filas, filas_truncadas, formula_sin_valor, columnas_truncadas). Pasado el tope sigue
    leyendo sin guardar hasta la primera fila con contenido (una fila vacia no oculta perdida)."""
    # No se confia en <dimension> del XML: puede mentir hacia abajo (perder filas) o hacia arriba.
    ws_val.reset_dimensions()
    ws_form.reset_dimensions()
    filas: list[list[str]] = []
    sin_valor = False
    cols_trunc = False
    pares = zip_longest(ws_val.iter_rows(), ws_form.iter_rows(), fillvalue=())
    for n, (fv, ff) in enumerate(pares):
        fila = []
        contenido = False
        for cv, cf in zip_longest(fv, ff, fillvalue=None):
            valor = cv.value if cv is not None else None
            formula = valor is None and cf is not None and cf.data_type == "f"
            if len(fila) >= MAX_COLUMNAS:
                cols_trunc = cols_trunc or valor not in (None, "") or formula
                continue
            sin_valor = sin_valor or (formula and n < tope + 1)
            contenido = contenido or valor not in (None, "") or formula
            fila.append(_valor(valor))
        if n >= tope + 1:  # encabezado + tope filas de datos
            if contenido:
                return filas, True, sin_valor, cols_trunc
            continue
        filas.append(fila)
    while filas and not any(filas[-1]):
        filas.pop()
    return filas, False, sin_valor, cols_trunc


def convertir_xlsx(datos: bytes, contexto: Contexto) -> Conversion:
    aviso = revisar_zip(datos, contexto.limites.zip_bytes)
    if aviso is not None:
        estado = "rechazado" if aviso == "zip_grande" else "no_soportado"
        return Conversion(estado=estado, tramos=[], avisos=[aviso], paginas=None, hojas=None)
    import openpyxl
    import zipfile

    wb_val = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    wb_form = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=False)
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            crudos = de_ooxml(z)
        tramos: list[Tramo] = []
        avisos: list[str] = []
        nombres = tuple(wb_val.sheetnames)
        for nombre in nombres:
            if not hasattr(wb_val[nombre], "iter_rows"):  # chartsheet u otra hoja sin celdas
                avisos.append(f"contenido_no_extraido:{nombre}")
                continue
            filas, truncada, sin_valor, cols = _hoja(
                wb_val[nombre], wb_form[nombre], contexto.limites.filas_hoja)
            if truncada:
                avisos.append(f"filas_truncadas:{nombre}")
            if cols:
                avisos.append(f"columnas_truncadas:{nombre}")
            if sin_valor:
                avisos.append(f"formulas_sin_valor:{nombre}")
            if any(any(c for c in f) for f in filas):
                tramos.append(Tramo(f"hoja:{nombre}", tabla_markdown(filas)[0]))
    finally:
        wb_val.close()
        wb_form.close()
    return Conversion(
        estado="parcial" if avisos else "ok", tramos=tramos, avisos=avisos, paginas=None,
        hojas=nombres, metadatos=crudos)


registrar("xlsx", convertir_xlsx)
