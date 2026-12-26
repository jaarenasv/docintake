"""PPTX con python-pptx: un tramo `seccion:<n>` por diapositiva.

Titulo primero, luego el resto de las formas en el orden de la diapositiva (grupos de forma
recorridos de forma recursiva), tablas en Markdown y las notas bajo `Notas:`. No sigue enlaces
ni relaciones externas: python-pptx solo lee el paquete local y nunca las descarga.
Las imagenes incrustadas se marcan con un marcador unico y se leen por OCR mediante
`docintake.formatos.incrustadas`; `reemplazar` sustituye cada marcador por su cita o por
`[imagen]` cuando no se pudo leer. Corre en el hijo aislado; nunca registra texto del documento.
"""

from __future__ import annotations

import io
import uuid

from docintake.formatos import incrustadas
from docintake.formatos.tablas import tabla_markdown
from docintake.metadatos import de_ooxml
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo
from docintake.zipguard import revisar_zip


def _formas(formas):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for f in formas:
        if f.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _formas(f.shapes)
        else:
            yield f


def _es_imagen(forma) -> bool:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    return forma.shape_type in (MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.LINKED_PICTURE) or (
        forma.is_placeholder and forma.__class__.__name__ == "PlaceholderPicture"
    )


def _texto(forma) -> str:
    if not forma.has_text_frame:
        return ""
    return "\n".join(p.text.strip() for p in forma.text_frame.paragraphs if p.text.strip())


def _num(v: object) -> str:
    if v is None:
        return ""
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def _grafico(chart) -> str:
    """Datos del grafico como tabla Markdown (con su titulo); lanza si no se pueden leer."""
    titulo = ""
    if chart.has_title and chart.chart_title.has_text_frame:
        titulo = chart.chart_title.text_frame.text.strip()
    plots = list(chart.plots)
    categorias = [str(c) for c in plots[0].categories]
    series = [(str(s.name), list(s.values)) for p in plots for s in p.series]
    if not series:
        raise ValueError("grafico sin series")
    filas: list[list[str | None]] = [["", *(n for n, _ in series)]]
    for i, cat in enumerate(categorias):
        filas.append([cat, *(_num(v[i]) if i < len(v) else "" for _, v in series)])
    tabla = tabla_markdown(filas)[0]
    return f"{titulo}\n\n{tabla}" if titulo else tabla


def _diapositiva(
    slide, marcador: str, imagenes: list[bytes], tope: int
) -> tuple[str, bool, dict[int, int]]:
    """Markdown, graficos perdidos y superficie por indice global de imagen."""
    from pptx.shapes.graphfrm import GraphicFrame

    titulo = slide.shapes.title
    formas = list(_formas(slide.shapes))
    if titulo is not None:
        formas.sort(key=lambda f: f.shape_id != titulo.shape_id)  # estable: titulo primero
    partes: list[str] = []
    no_extraido = False
    superficies = {}
    for f in formas:
        if _es_imagen(f):
            try:
                blob = f.image.blob if len(imagenes) < tope else b""
            except Exception:  # noqa: BLE001 - imagen rota o externa
                blob = b""
            imagenes.append(blob)
            superficies[len(imagenes)] = max(f.width or 0, 0) * max(f.height or 0, 0)
            partes.append(marcador)
        if f.has_table:
            filas = [[c.text for c in fila.cells] for fila in f.table.rows]
            if any(any(c.strip() for c in fila) for fila in filas):
                partes.append(tabla_markdown(filas)[0])
        elif f.has_chart:
            try:
                partes.append(_grafico(f.chart))
            except Exception:  # noqa: BLE001
                no_extraido = True
        elif isinstance(f, GraphicFrame):  # SmartArt, objeto OLE u otro marco grafico
            no_extraido = True
        elif (t := _texto(f)):
            partes.append(t)
    if slide.has_notes_slide:
        marco = slide.notes_slide.notes_text_frame
        notas = (marco.text or "").strip() if marco is not None else ""
        if notas:
            partes.append("Notas:\n" + notas)
    return "\n\n".join(partes), no_extraido, superficies


def convertir_pptx(datos: bytes, contexto: Contexto) -> Conversion:
    aviso = revisar_zip(datos, contexto.limites.zip_bytes)
    if aviso is not None:
        estado = "rechazado" if aviso == "zip_grande" else "no_soportado"
        return Conversion(estado=estado, tramos=[], avisos=[aviso], paginas=None, hojas=None)
    from pptx import Presentation
    import zipfile

    prs = Presentation(io.BytesIO(datos))
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        crudos = de_ooxml(z)

    marcador = f"\0imagen:{uuid.uuid4().hex}\0"
    imagenes: list[bytes] = []
    slides = [
        _diapositiva(slide, marcador, imagenes, contexto.limites.imagenes_ocr)
        for slide in prs.slides
    ]
    total = len(slides)
    area = float(prs.slide_width or 0) * float(prs.slide_height or 0)
    lectura = incrustadas.leer(imagenes, contexto)
    # Una sola sustitucion conserva la numeracion entre diapositivas.
    separador = f"\n{uuid.uuid4().hex}\n"
    md = incrustadas.reemplazar(separador.join(d[0] for d in slides), marcador, lectura.textos)
    _, avisos_ocr = incrustadas.avisos_y_estado(lectura, len(imagenes), md)
    tramos = []
    sin_texto = []
    no_extraido = []
    for n, ((original, perdido, superficies), texto) in enumerate(
            zip(slides, md.split(separador)), 1):
        tiene_texto = bool(original.replace(marcador, "").strip())
        cubierta = sum(a for i, a in superficies.items() if i not in lectura.textos)
        if perdido or (tiene_texto and area > 0 and cubierta >= area / 2):
            no_extraido.append(n)
        if tiene_texto or any(i in lectura.textos for i in superficies):
            tramos.append(Tramo(f"seccion:{n}", texto))
        elif superficies:
            sin_texto.append(n)
    avisos = []
    if sin_texto:
        avisos.append("diapositivas_sin_texto:[" + ",".join(map(str, sin_texto)) + "]")
    if no_extraido:
        avisos.append("contenido_no_extraido:[" + ",".join(map(str, no_extraido)) + "]")
    # Las imagenes decorativas sin leer no degradan la presentacion.
    estado = "parcial" if avisos or lectura.incompleto else "ok"
    if not tramos and not no_extraido and not lectura.incompleto:
        estado = "requiere_ocr"
    avisos.extend(avisos_ocr)
    return Conversion(
        estado=estado, tramos=tramos, avisos=avisos, paginas=total, hojas=None, metadatos=crudos
    )


registrar("pptx", convertir_pptx)
