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


def _leer(z, ruta):
    try:
        with z.open(ruta) as f:
            datos = f.read(_TOPE + 1)
        if len(datos) <= _TOPE:
            return datos, fromstring(datos, forbid_dtd=True)
    except Exception:
        pass
    return None, None


def _texto(raiz):
    return "\n".join(
        "".join(t.text or "" for t in p.iter(_W + "t")) for p in raiz.iter(_W + "p")
    ).strip()


def encabezados_y_pies(z) -> tuple[str, str]:
    _, rels = _leer(z, "word/_rels/document.xml.rels")
    margenes = {"header": {}, "footer": {}}
    if rels is not None:
        for rel in rels:
            ruta = posixpath.normpath(posixpath.join("word", rel.get("Target", ""))).lstrip("/")
            m = re.fullmatch(r"word/(header|footer)[^/]*\.xml", ruta)
            if m and rel.get("TargetMode") != "External":
                _, raiz = _leer(z, ruta)
                if raiz is not None and (texto := _texto(raiz)):
                    margenes[m[1]][texto] = None
    return "\n\n".join(margenes["header"]), "\n\n".join(margenes["footer"])


def _numerar(z, doc):
    textos = {}
    for tipo in _REFS.values():
        _, raiz = _leer(z, f"word/{tipo}s.xml")
        if raiz is not None:
            for nota in raiz.findall(_W + tipo):
                if nota.get(_W + "type") not in ("separator", "continuationSeparator"):
                    textos[tipo, nota.get(_ID)] = _texto(nota)
    numeros = {}
    salida = []
    for nodo in doc.iter():
        if nodo.tag in _REFS:
            clave = _REFS[nodo.tag], nodo.get(_ID)
            nodo.tag = _W + "t"
            nodo.attrib.clear()
            if texto := textos.get(clave):
                if clave not in numeros:
                    numeros[clave] = len(salida) + 1
                    salida.append(f"{numeros[clave]}. {texto}")
                nodo.text = f"[{numeros[clave]}]"
    return salida


def notas(z) -> list[str]:
    _, doc = _leer(z, _DOC)
    return _numerar(z, doc) if doc is not None else []


def comentarios(z, con_autor: bool) -> list[str]:
    _, raiz = _leer(z, "word/comments.xml")
    if raiz is None:
        return []
    _, doc = _leer(z, _DOC)
    if doc is None:
        return []
    inicio, pasajes, partes = {}, {}, []
    for nodo in doc.iter():
        clave = nodo.get(_ID)
        if nodo.tag == _W + "commentRangeStart":
            inicio[clave] = len(partes)
        elif nodo.tag == _W + "commentRangeEnd" and clave in inicio:
            pasajes[clave] = "".join(partes[inicio.pop(clave) :]).strip()
        elif nodo.tag == _W + "t":
            partes.append(nodo.text or "")
        elif nodo.tag == _W + "p":
            partes.append("\n")
    salida = []
    for comentario in raiz.findall(_W + "comment"):
        pasaje = pasajes.get(comentario.get(_ID), "")
        autor = comentario.get(_W + "author") if con_autor else None
        firma = f" ({autor})" if autor else ""
        salida.append(f"- «{pasaje}»{firma}: {_texto(comentario)}")
    return salida


def tiene_cambios(z) -> bool:
    _, doc = _leer(z, _DOC)
    return doc is not None and any(n.tag in (_W + "ins", _W + "del") for n in doc.iter())


def secciones(md: str) -> list[Tramo]:
    partes = re.split(r"(?m)(?=^#{1,2}[ \t])", md)
    textos = [p.strip() for p in partes if p.strip()] or [""]
    return [Tramo(f"seccion:{i}", texto) for i, texto in enumerate(textos, 1)]


def preparar(z):
    # Mammoth agrega su propia lista de notas y lee comentarios aun si no los muestra.
    destino = io.BytesIO()
    lista = []
    omitida = False
    with ZipFile(destino, "w") as nuevo:
        for ruta in dict.fromkeys(z.namelist()):
            # de_ooxml ya procesa los metadatos con su propio tope y estado.
            if ruta.startswith("docProps/"):
                continue
            if ruta.endswith((".xml", ".rels")):
                datos, raiz = _leer(z, ruta)
                if raiz is None:
                    omitida = True
                    continue
                if ruta in ("word/comments.xml", "word/footnotes.xml", "word/endnotes.xml"):
                    continue
                if ruta == _DOC and any(n.tag in _REFS for n in raiz.iter()):
                    lista = _numerar(z, raiz)
                    datos = tostring(raiz, encoding="utf-8")
            else:
                try:
                    with z.open(ruta) as f:
                        datos = f.read(_TOPE + 1)
                except Exception:
                    omitida = True
                    continue
                if len(datos) > _TOPE:
                    omitida = True
                    continue
            nuevo.writestr(ruta, datos)
    return destino.getvalue(), lista, omitida
