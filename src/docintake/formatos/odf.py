"""OpenDocument (odt, ods, odp): lee `content.xml` con defusedxml (sin entidades ni DTD externos).

odt: un tramo `seccion:<n>` por titulo de nivel 1 o 2; ods: un tramo `hoja:<nombre>` por hoja;
odp: un tramo `seccion:<n>` por diapositiva. Las filas y columnas repetidas (`number-rows-repeated`,
`number-columns-repeated`) vacias se guardan como cuenta pendiente y solo se materializan si despues
viene contenido, con los mismos topes que xlsx: un documento que declara un millon de filas vacias
no cuesta memoria. Corre en el hijo aislado; nunca registra texto del documento.
"""

from __future__ import annotations

import functools
import io
import lzma
import re
import uuid
import zipfile
import zlib
from collections.abc import Iterator
from urllib.parse import unquote
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from docintake.formatos import imagen, incrustadas
from docintake.formatos.tablas import tabla_markdown
from docintake.formatos.xlsx import MAX_COLUMNAS
from docintake.metadatos import de_odf
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Tramo
from docintake.zipguard import revisar_zip

_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
}
_HREF = "{http://www.w3.org/1999/xlink}href"
_MAX_ESPACIOS = 100
_IMAGEN = "[imagen]"


def _q(ns: str, nombre: str) -> str:
    return f"{{{_NS[ns]}}}{nombre}"


_P = _q("text", "p")
_H = _q("text", "h")
_LISTA = _q("text", "list")
_ITEM = _q("text", "list-item")
_NOTA = _q("text", "note")
_CUERPO_NOTA = _q("text", "note-body")
_S = _q("text", "s")
_TAB = _q("text", "tab")
_SALTO = _q("text", "line-break")
_TABLA = _q("table", "table")
_FILA = _q("table", "table-row")
_CELDA = _q("table", "table-cell")
_CELDA_CUBIERTA = _q("table", "covered-table-cell")
_IMG = _q("draw", "image")
_NOTAS_PRES = _q("presentation", "notes")
_CLASE = _q("presentation", "class")
_NIVEL = _q("text", "outline-level")
_FILAS_REP = _q("table", "number-rows-repeated")
_COLS_REP = _q("table", "number-columns-repeated")
_PAGINA = _q("draw", "page")
_OMITIR = frozenset(
    {
        _q("text", "tracked-changes"),
        _q("text", "changed-region"),
        _q("office", "annotation"),
        _q("office", "annotation-end"),
    }
)

# Presupuesto de todo el documento para lo que se materializa por repeticion (columnas y filas no
# vacias repetidas, filas vacias previas a contenido): unos 20 MiB de texto de celda. Los topes por
# hoja (filas_hoja x MAX_COLUMNAS) no bastan: una celda larga repetida sobre varias hojas
# multiplicaria un archivo diminuto. Agotado, se trunca con los avisos de filas/columnas.
_PRESUPUESTO = 20 * 2**20
_COSTO_CELDA = 3  # separador " | " de la tabla Markdown
_COSTO_FILA = 4  # "| " + " |" + salto de linea de cada fila


class _Estado:
    def __init__(self, con_ocr: bool = False) -> None:
        self.notas: list[str] = []
        self.restante = _PRESUPUESTO
        self.hrefs: list[str] = []
        self.con_ocr = con_ocr

    def imagen(self, el: Element) -> str:
        if not self.con_ocr:
            return _IMAGEN
        self.hrefs.append(el.get(_HREF, ""))
        # XML no admite NUL. El indice sigue al marcador al reordenar notas y titulos.
        return f"\0{len(self.hrefs) - 1}\0"


def _leer_imagen(z: zipfile.ZipFile, href: str) -> bytes:
    href = unquote(href)
    if not href or href.startswith("/") or "\\" in href or ":" in href or ".." in href.split("/"):
        return b""
    try:
        return z.read(href.removeprefix("./"))
    except Exception:  # noqa: BLE001 - entrada ausente o danada
        return b""


def _ocr(datos: bytes, contexto: Contexto, st: _Estado, bloques: list[str]):
    if not st.hrefs:
        return bloques, incrustadas.Lectura(), 0
    separador = f"\n{uuid.uuid4().hex}\n"
    marcador = "\0imagen\0"
    imagenes: list[bytes] = []
    # El zip ya paso revisar_zip. No volver a descomprimir entradas repetidas.
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        @functools.cache
        def leer(href: str) -> bytes:
            return _leer_imagen(z, href)

        def marcar(m: re.Match[str]) -> str:
            href = st.hrefs[int(m[1])]
            imagenes.append(leer(href) if len(imagenes) < contexto.limites.imagenes_ocr else b"")
            return marcador

        md = re.sub(r"\0([0-9]+)\0", marcar, separador.join(bloques))
    lectura = incrustadas.leer(imagenes, contexto)
    md = incrustadas.reemplazar(md, marcador, lectura.textos)
    finales = md.split(separador)
    return finales, lectura, len(imagenes)


def _entero(valor: str | None, defecto: int = 1) -> int:
    try:
        n = int(valor) if valor is not None else defecto
    except ValueError:
        return defecto
    return n if n > 0 else defecto


def _texto(el: Element, st: _Estado) -> str:
    """Texto de un parrafo: respeta espacios, tabuladores y saltos; la nota al pie deja `[n]`."""
    partes = [el.text or ""]
    for hijo in el:
        if hijo.tag in _OMITIR:
            pass
        elif hijo.tag == _S:
            partes.append(" " * min(_entero(hijo.get(_q("text", "c"))), _MAX_ESPACIOS))
        elif hijo.tag == _TAB:
            partes.append(" ")
        elif hijo.tag == _SALTO:
            partes.append("\n")
        elif hijo.tag == _IMG:
            partes.append(st.imagen(hijo))
        elif hijo.tag == _NOTA:
            st.notas.append("")
            indice = len(st.notas)
            cuerpo = hijo.find(_CUERPO_NOTA)
            texto = " ".join(_parrafos(cuerpo, st)) if cuerpo is not None else ""
            st.notas[indice - 1] = texto
            partes.append(f"[{indice}]")
        else:
            partes.append(_texto(hijo, st))
        partes.append(hijo.tail or "")
    return "".join(partes)


def _parrafos(el: Element, st: _Estado) -> Iterator[str]:
    """Texto de cada parrafo o titulo bajo `el` (sin entrar en los parrafos)."""
    for hijo in el:
        if hijo.tag in _OMITIR:
            continue
        if hijo.tag in (_P, _H):
            t = _texto(hijo, st).strip()
            if t:
                yield t
        else:
            yield from _parrafos(hijo, st)


def _lista(el: Element, st: _Estado, nivel: int = 0) -> list[str]:
    lineas: list[str] = []
    sangria = "  " * nivel
    for item in el.findall(_ITEM):
        primero = True
        for hijo in item:
            if hijo.tag == _LISTA:
                lineas.extend(_lista(hijo, st, nivel + 1))
            elif hijo.tag in (_P, _H):
                t = _texto(hijo, st).strip()
                if t:
                    lineas.append(f"{sangria}- {t}" if primero else f"{sangria}  {t}")
                    primero = False
    return lineas


def _celdas(
    fila: Element, st: _Estado
) -> tuple[list[str], bool, bool]:
    """(celdas, columnas_truncadas, sin_presupuesto). Las vacias repetidas son una cuenta pendiente.
    `columnas_truncadas` solo es True por el maximo de columnas por fila (MAX_COLUMNAS); cuando se
    agota el presupuesto se devuelve `sin_presupuesto=True` y el llamador corta por filas."""
    celdas: list[str] = []
    pend = 0
    trunc = False
    sin_presupuesto = False
    for c in fila:
        if c.tag not in (_CELDA, _CELDA_CUBIERTA):
            continue
        rep = _entero(c.get(_COLS_REP))
        texto = " ".join(_parrafos(c, st))
        if not texto:
            for atributo in ("value", "date-value", "time-value", "string-value", "boolean-value"):
                valor = c.get(_q("office", atributo))
                if valor:
                    texto = valor
                    break
        if not texto:
            pend += rep
            continue
        if len(celdas) + pend >= MAX_COLUMNAS:
            trunc = True
            break
        costo = len(texto) + _COSTO_CELDA
        if st.restante < pend * _COSTO_CELDA + costo:  # el relleno tambien se cobra
            sin_presupuesto = True
            break
        st.restante -= pend * _COSTO_CELDA
        celdas.extend([""] * pend)
        pend = 0
        espacio = MAX_COLUMNAS - len(celdas)
        n = min(rep, espacio, max(st.restante // costo, 0))
        if rep > espacio:
            trunc = True
        if n < min(rep, espacio):
            sin_presupuesto = True
        st.restante -= n * costo
        celdas.extend([texto] * n)
        if n < rep:
            break
    return celdas, trunc, sin_presupuesto


def _filas_xml(tabla: Element) -> Iterator[Element]:
    for hijo in tabla:
        if hijo.tag == _FILA:
            yield hijo
        elif hijo.tag != _TABLA and hijo.tag.startswith("{" + _NS["table"] + "}table-"):
            yield from _filas_xml(hijo)  # table-header-rows, table-row-group, table-rows


def _tabla_filas(tabla: Element, st: _Estado, tope: int) -> tuple[list[list[str]], bool, bool]:
    """(filas, filas_truncadas, columnas_truncadas). Encabezado + `tope` filas de datos. Las filas
    vacias repetidas se acumulan como cuenta y solo se materializan si despues viene contenido."""
    maximo = tope + 1
    inicio = st.restante
    filas: list[list[str]] = []
    pend = 0
    f_trunc = c_trunc = False
    for fila in _filas_xml(tabla):
        if st.restante <= 0:  # presupuesto agotado: no se lee mas contenido
            f_trunc = True
            break
        rep = _entero(fila.get(_FILAS_REP))
        celdas, ct, sin_presupuesto = _celdas(fila, st)
        c_trunc = c_trunc or ct
        if sin_presupuesto:
            f_trunc = True
            break
        if not celdas:
            pend += rep
            continue
        if len(filas) + pend >= maximo:
            f_trunc = True
            break
        if st.restante < pend * _COSTO_CELDA * len(celdas):
            f_trunc = True
            break
        st.restante -= pend * _COSTO_CELDA * len(celdas)
        filas.extend([] for _ in range(pend))
        pend = 0
        # La primera copia de la fila ya se pago al leer sus celdas; las repetidas se pagan aqui.
        costo = max(sum(len(c) + _COSTO_CELDA for c in celdas), 1)
        n = min(rep, maximo - len(filas), 1 + max(st.restante // costo, 0))
        f_trunc = f_trunc or rep > n
        st.restante -= (n - 1) * costo + _COSTO_FILA * n
        filas.extend(celdas for _ in range(n))
        if n < rep:
            break
    filas, recortada = _ajustar_al_render(filas, st, inicio)
    return filas, f_trunc or recortada, c_trunc


def _ajustar_al_render(
    filas: list[list[str]], st: _Estado, inicio: int
) -> tuple[list[list[str]], bool]:
    """`tabla_markdown` rellena cada fila hasta el ancho maximo: se cobra lo que de verdad se
    renderiza (filas x ancho x _COSTO_CELDA + texto + _COSTO_FILA) contra el presupuesto que tenia
    la tabla al empezar, y se recortan las filas finales que no caben. Deja `st.restante` exacto.
    Cada "|" escapado en una celda cuenta 1 mas, y se cobra la fila separadora "| --- | ... |"
    (6 x ancho + 2 con su salto de linea) una sola vez por tabla (solo si hay filas)."""
    ancho = max((len(f) for f in filas), default=0)
    gasto = 6 * ancho + 2 if ancho > 0 else 0  # fila separadora (una sola vez por tabla)
    for i, f in enumerate(filas):
        costo = sum(len(c) + c.count("|") for c in f) + ancho * _COSTO_CELDA + _COSTO_FILA
        if gasto + costo > inicio:
            st.restante = 0
            return filas[:i], True
        gasto += costo
    st.restante = inicio - gasto
    return filas, False


def _md_tabla(filas: list[list[str]]) -> str | None:
    if not any(any(f) for f in filas):
        return None
    return tabla_markdown(list(filas))[0]  # type: ignore[arg-type]


def _recorrer(
    el: Element, st: _Estado, salida: list[tuple[str, str, int]], tope: int, avisos: set[str]
) -> None:
    """Agrega a `salida` bloques (tipo, markdown, nivel de titulo) de los hijos de `el` en orden."""
    for hijo in el:
        tag = hijo.tag
        if tag in _OMITIR:
            continue
        if tag == _H:
            t = _texto(hijo, st).strip()
            if t:
                nivel = min(max(_entero(hijo.get(_NIVEL)), 1), 6)
                salida.append(("h", "#" * nivel + " " + t, nivel))
        elif tag == _P:
            t = _texto(hijo, st).strip()
            if t:
                salida.append(("p", t, 0))
        elif tag == _LISTA:
            lineas = _lista(hijo, st)
            if lineas:
                salida.append(("l", "\n".join(lineas), 0))
        elif tag == _TABLA:
            filas, ft, ct = _tabla_filas(hijo, st, tope)
            if ft:
                avisos.add("filas_truncadas:tabla")
            if ct:
                avisos.add("columnas_truncadas:tabla")
            md = _md_tabla(filas)
            if md:
                salida.append(("t", md, 0))
        elif tag == _IMG:
            salida.append(("p", st.imagen(hijo), 0))
        else:
            _recorrer(hijo, st, salida, tope, avisos)


def _raiz(datos: bytes, contexto: Contexto) -> Element | Conversion:
    aviso = revisar_zip(datos, contexto.limites.zip_bytes)
    if aviso is not None:
        estado = "rechazado" if aviso == "zip_grande" else "no_soportado"
        return Conversion(estado=estado, tramos=[], avisos=[aviso], paginas=None, hojas=None)
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            try:
                crudo = z.read("content.xml")
            except KeyError:
                return Conversion(
                    estado="no_soportado",
                    tramos=[],
                    avisos=["sin_content_xml"],
                    paginas=None,
                    hojas=None,
                )
        return fromstring(crudo)
    except (
        ParseError,
        DefusedXmlException,
        ValueError,
        zipfile.BadZipFile,
        OSError,
        RuntimeError,
        EOFError,
        zlib.error,
        lzma.LZMAError,
        NotImplementedError,
    ):
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["xml_invalido"], paginas=None, hojas=None
        )


def _cuerpo(raiz: Element, nombre: str) -> Element | None:
    return raiz.find(f"{_q('office', 'body')}/{_q('office', nombre)}")


def _protegido(fn):
    """Un documento hostil (anidamiento de 100 000 niveles) no puede escapar como excepcion."""

    @functools.wraps(fn)
    def envuelto(datos: bytes, contexto: Contexto) -> Conversion:
        try:
            return fn(datos, contexto)
        except RecursionError:
            return Conversion(
                estado="no_soportado", tramos=[], avisos=["xml_invalido"], paginas=None, hojas=None
            )

    return envuelto


def _vacio(avisos: list[str]) -> Conversion:
    return Conversion(estado="no_soportado", tramos=[], avisos=avisos, paginas=None, hojas=None)


@_protegido
def convertir_odt(datos: bytes, contexto: Contexto) -> Conversion:
    raiz = _raiz(datos, contexto)
    if isinstance(raiz, Conversion):
        return raiz
    cuerpo = _cuerpo(raiz, "text")
    if cuerpo is None:
        return _vacio(["xml_invalido"])
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            crudos = de_odf(z)
    except Exception:  # noqa: BLE001 - los metadatos nunca rompen la conversion
        crudos = {}
    st = _Estado(con_ocr=True)
    items: list[tuple[str, str, int]] = []
    avisos: set[str] = set()
    _recorrer(cuerpo, st, items, contexto.limites.filas_hoja, avisos)
    bloques: list[list[str]] = []
    actual: list[str] = []
    for tipo, md, nivel in items:
        if tipo == "h" and nivel <= 2 and actual:
            bloques.append(actual)
            actual = []
        actual.append(md)
    if actual:
        bloques.append(actual)
    comentarios = []
    for comentario in cuerpo.iter(_q("office", "annotation")):
        texto = " ".join(_parrafos(comentario, st)).strip()
        if texto:
            autor = ""
            if contexto._extra.get("metadatos") == "completos":
                autor = comentario.findtext("{http://purl.org/dc/elements/1.1/}creator", "").strip()
            comentarios.append(f"- {texto}" + (f" ({autor})" if autor else ""))
    notas = [f"[{i}] {t}" for i, t in enumerate(st.notas, start=1) if t]
    if notas:
        if not bloques:
            bloques.append([])
        bloques[-1].append("Notas:\n" + "\n".join(notas))
    if comentarios:
        if not bloques:
            bloques.append([])
        bloques[-1].append("Comentarios:\n" + "\n".join(comentarios))
    textos, lectura, total = _ocr(datos, contexto, st, ["\n\n".join(b) for b in bloques])
    tramos = [Tramo(f"seccion:{i}", t) for i, t in enumerate(textos, 1)]
    md = "\n".join(textos)
    estado, extras = incrustadas.avisos_y_estado(lectura, total, md)
    lista = sorted(avisos) + extras
    # En ODT un titulo breve por si solo tampoco basta como cuerpo legible.
    if (total and not lectura.textos
            and sum(c.isalnum() for c in md.replace(_IMAGEN, "")) < imagen._MIN_ALNUM):
        return Conversion(
            estado="requiere_ocr", tramos=[], avisos=lista, paginas=None, hojas=None,
            metadatos=crudos
        )
    if not tramos:
        return _vacio(["sin_texto"] + sorted(avisos))
    return Conversion(
        estado="parcial" if avisos else estado, tramos=tramos, avisos=lista, paginas=None,
        hojas=None, metadatos=crudos
    )


@_protegido
def convertir_ods(datos: bytes, contexto: Contexto) -> Conversion:
    raiz = _raiz(datos, contexto)
    if isinstance(raiz, Conversion):
        return raiz
    cuerpo = _cuerpo(raiz, "spreadsheet")
    if cuerpo is None:
        return _vacio(["xml_invalido"])
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            crudos = de_odf(z)
    except Exception:  # noqa: BLE001 - los metadatos nunca rompen la conversion
        crudos = {}
    st = _Estado()
    tramos: list[Tramo] = []
    avisos: list[str] = []
    nombres: list[str] = []
    for tabla in cuerpo.findall(_TABLA):
        nombre = tabla.get(_q("table", "name")) or f"hoja{len(nombres) + 1}"
        nombres.append(nombre)
        filas, ft, ct = _tabla_filas(tabla, st, contexto.limites.filas_hoja)
        if ft:
            avisos.append(f"filas_truncadas:{nombre}")
        if ct:
            avisos.append(f"columnas_truncadas:{nombre}")
        md = _md_tabla(filas)
        if md:
            tramos.append(Tramo(f"hoja:{nombre}", md))
    return Conversion(
        estado="parcial" if avisos else "ok",
        tramos=tramos,
        avisos=avisos,
        paginas=None,
        hojas=tuple(nombres),
        metadatos=crudos,
    )


def _pagina(pagina: Element, st: _Estado, tope: int, avisos: set[str]) -> tuple[str, int]:
    """(Markdown de la diapositiva, imagenes). Marcos de titulo primero; notas al final."""
    titulo: list[tuple[str, str, int]] = []
    resto: list[tuple[str, str, int]] = []
    notas: list[str] = []
    antes = len(st.hrefs)
    primera_nota = len(st.notas)
    for hijo in pagina:
        if hijo.tag == _NOTAS_PRES:
            notas.extend(_parrafos(hijo, st))
        else:
            destino = titulo if hijo.get(_CLASE) == "title" else resto
            _recorrer(_envolver(hijo), st, destino, tope, avisos)
    notas.extend(
        f"[{i}] {t}" for i, t in enumerate(st.notas[primera_nota:], start=primera_nota + 1) if t
    )
    partes = [m for _, md, _ in titulo + resto if (m := md.strip())]
    if notas:
        partes.append("Notas:\n" + "\n".join(notas))
    return "\n\n".join(partes), len(st.hrefs) - antes


def _envolver(hijo: Element) -> Element:
    envoltorio = Element("x")
    envoltorio.append(hijo)
    return envoltorio


@_protegido
def convertir_odp(datos: bytes, contexto: Contexto) -> Conversion:
    raiz = _raiz(datos, contexto)
    if isinstance(raiz, Conversion):
        return raiz
    cuerpo = _cuerpo(raiz, "presentation")
    if cuerpo is None:
        return _vacio(["xml_invalido"])
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            crudos = de_odf(z)
    except Exception:  # noqa: BLE001 - los metadatos nunca rompen la conversion
        crudos = {}
    st = _Estado(con_ocr=True)
    avisos: set[str] = set()
    tramos: list[Tramo] = []
    sin_texto: list[int] = []
    paginas = cuerpo.findall(_PAGINA)
    bloques = [_pagina(p, st, contexto.limites.filas_hoja, avisos) for p in paginas]
    textos, lectura, total = _ocr(datos, contexto, st, [md for md, _ in bloques])
    # Como en PPTX, los logos sin leer no degradan diapositivas con texto.
    extras = []
    if contexto.limites.imagenes_ocr:
        _, extras = incrustadas.avisos_y_estado(lectura, total, "\n".join(textos))
    for n, (md, (_, imagenes)) in enumerate(zip(textos, bloques), 1):
        if imagenes and not md.replace(_IMAGEN, "").strip():
            sin_texto.append(n)
        elif md:
            tramos.append(Tramo(f"seccion:{n}", md))
    lista = sorted(avisos) + extras
    if sin_texto:
        lista.append("diapositivas_sin_texto:[" + ",".join(map(str, sin_texto)) + "]")
    if not tramos and sin_texto:
        return Conversion(
            estado="requiere_ocr", tramos=[], avisos=lista, paginas=len(paginas), hojas=None,
            metadatos=crudos
        )
    return Conversion(
        estado="parcial" if avisos or sin_texto or lectura.incompleto else "ok",
        tramos=tramos,
        avisos=lista,
        paginas=len(paginas),
        hojas=None,
        metadatos=crudos,
    )


registrar("odt", convertir_odt)
registrar("ods", convertir_ods)
registrar("odp", convertir_odp)
