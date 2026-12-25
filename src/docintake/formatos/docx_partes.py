"""Partes auxiliares de WordprocessingML."""

import io
import posixpath
import re
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring, tostring

from docintake.tipos import Tramo

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_ID = _W + "id"
_DOC = "word/document.xml"
_TOPE = 5 * 2**20
_REFS = {_W + tipo + "Reference": tipo for tipo in ("footnote", "endnote")}


def _leer(z, ruta, tope):
    try:
        with z.open(ruta) as f:
            datos = f.read(tope + 1)
        if len(datos) <= tope:
            return datos, fromstring(datos, forbid_dtd=True)
    except Exception:
        pass
    return None, None


def _texto(raiz):
    return "\n".join(
        "".join(t.text or "" for t in p.iter(_W + "t")) for p in raiz.iter(_W + "p")
    ).strip()


def encabezados_y_pies(z, zip_bytes) -> tuple[str, str]:
    _, rels = _leer(z, "word/_rels/document.xml.rels", zip_bytes)
    margenes = {"header": {}, "footer": {}}
    if rels is not None:
        for rel in rels:
            ruta = posixpath.normpath(posixpath.join("word", rel.get("Target", ""))).lstrip("/")
            m = re.fullmatch(r"word/(header|footer)[^/]*\.xml", ruta)
            if m and rel.get("TargetMode") != "External":
                _, raiz = _leer(z, ruta, _TOPE)
                if raiz is not None and (texto := _texto(raiz)):
                    margenes[m[1]][texto] = None
    return "\n\n".join(margenes["header"]), "\n\n".join(margenes["footer"])


def _romano(n: int) -> str:
    partes = []
    for valor, simbolo in (
        (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
        (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    ):
        veces, n = divmod(n, valor)
        partes.append(simbolo * veces)
    return "".join(partes)


def _numerar(auxiliares, doc):
    textos = {}
    for tipo in _REFS.values():
        raiz = auxiliares.get(f"word/{tipo}s.xml")
        if raiz is not None:
            for nota in raiz.findall(_W + tipo):
                if nota.get(_W + "type") not in ("separator", "continuationSeparator"):
                    textos[tipo, nota.get(_ID)] = _texto(nota)
    numeros = {}
    listas = {"footnote": [], "endnote": []}
    for nodo in doc.iter():
        if nodo.tag in _REFS:
            clave = _REFS[nodo.tag], nodo.get(_ID)
            nodo.tag = _W + "t"
            nodo.attrib.clear()
            if texto := textos.get(clave):
                if clave not in numeros:
                    salida = listas[clave[0]]
                    n = len(salida) + 1
                    numeros[clave] = str(n) if clave[0] == "footnote" else _romano(n)
                    salida.append(f"{numeros[clave]}. {texto}")
                nodo.text = f"[{numeros[clave]}]"
    return listas["footnote"] + listas["endnote"]


def comentarios(raiz, doc, con_autor: bool) -> list[str]:
    if raiz is None or doc is None:
        return []
    orden = {}
    inicio, pasajes, partes = {}, {}, []
    for nodo in doc.iter():
        clave = nodo.get(_ID)
        if nodo.tag == _W + "commentRangeStart":
            orden.setdefault(clave, len(orden))
            inicio[clave] = len(partes)
        elif nodo.tag == _W + "commentRangeEnd" and clave in inicio:
            pasajes[clave] = "".join(partes[inicio.pop(clave) :]).strip()
        elif nodo.tag == _W + "t":
            partes.append(nodo.text or "")
        elif nodo.tag == _W + "p":
            partes.append("\n")
    salida = []
    elementos = raiz.findall(_W + "comment")
    elementos.sort(key=lambda c: orden.get(c.get(_ID), len(orden)))
    for comentario in elementos:
        pasaje = pasajes.get(comentario.get(_ID), "")
        autor = comentario.get(_W + "author") if con_autor else None
        etiquetas = []
        if pasaje:
            etiquetas.append(f"«{pasaje}»")
        if autor:
            etiquetas.append(f"({autor})")
        prefijo = " ".join(etiquetas) + ": " if etiquetas else ""
        salida.append(" ".join(f"- {prefijo}{_texto(comentario)}".splitlines()))
    return salida


def tiene_cambios(doc) -> bool:
    return doc is not None and any(n.tag in (_W + "ins", _W + "del") for n in doc.iter())


def secciones(md: str) -> list[Tramo]:
    partes = []
    inicio = 0
    cierre = None
    for linea in re.finditer(r"(?m)^.*$", md):
        texto = linea.group().rstrip("\r")
        if cierre:
            if cierre.fullmatch(texto):
                cierre = None
        elif marca := re.match(r" {0,3}(`{3,}|~{3,})", texto):
            cerca = marca[1]
            cierre = re.compile(rf" {{0,3}}{cerca}{cerca[0]}*[ \t]*")
        elif re.match(r"#{1,2}[ \t]", texto):
            partes.append(md[inicio : linea.start()])
            inicio = linea.start()
    partes.append(md[inicio:])
    textos = [p.strip() for p in partes if p.strip()] or [""]
    return [Tramo(f"seccion:{i}", texto) for i, texto in enumerate(textos, 1)]


def preparar(z, zip_bytes, con_autor):
    # revisar_zip ya acoto la suma de todas las partes descomprimidas.
    datos_doc, doc = _leer(z, _DOC, zip_bytes)
    if doc is None:
        raise ValueError("docx_ilegible")
    _, relaciones = _leer(z, "word/_rels/document.xml.rels", _TOPE)
    medios = 0
    if relaciones is not None:
        ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        referencias = {v for nodo in doc.iter() for k, v in nodo.items() if k.startswith(ns)}
        medios = len({
            r.get("Target") for r in relaciones
            if r.get("Type", "").endswith("/image") and r.get("Id") in referencias
            and r.get("TargetMode") != "External"
        })
    auxiliares = {}
    omitida = False
    rutas = dict.fromkeys(z.namelist())
    for ruta in ("word/comments.xml", "word/footnotes.xml", "word/endnotes.xml"):
        if ruta in rutas:
            _, raiz = _leer(z, ruta, _TOPE)
            auxiliares[ruta] = raiz
            if raiz is None:
                omitida = True
    lista = comentarios(auxiliares.get("word/comments.xml"), doc, con_autor)
    cambios = tiene_cambios(doc)
    notas = []
    if any(n.tag in _REFS for n in doc.iter()):
        notas = _numerar(auxiliares, doc)
        datos_doc = tostring(doc, encoding="utf-8")

    # Mammoth agrega su propia lista de notas y lee comentarios aunque no los muestre.
    destino = io.BytesIO()
    with ZipFile(destino, "w") as nuevo:
        for ruta in rutas:
            if ruta in auxiliares:
                continue
            if ruta == _DOC:
                datos = datos_doc
            elif re.fullmatch(r"word/(header|footer)[^/]*\.xml", ruta):
                datos, raiz = _leer(z, ruta, _TOPE)
                if raiz is None:
                    omitida = True
                    continue
            else:
                datos = z.read(ruta)
            nuevo.writestr(ruta, datos)
    return destino.getvalue(), notas, lista, cambios, omitida, medios
