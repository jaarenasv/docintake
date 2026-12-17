"""PDF pagina por pagina con pdfplumber: texto, tablas en Markdown y paginas sin texto.

Pagina sin texto: menos de 20 caracteres alfanumericos Y (al menos una imagen O al menos 5
objetos vectoriales: planos o texto en trazos). Entra en `paginas_sin_texto` y el documento sale
`parcial` (o `requiere_ocr` si todas lo son). Una pagina realmente en blanco no avisa. La version
siguiente analizara estas paginas con IA a partir de su render (no implementado).

OCR (spec 8): las paginas sin texto QUE TIENEN IMAGEN y estan dentro del tope pasan por
OCRmyPDF + Tesseract (`ocr.py`). Con >= 20 caracteres alfanumericos tras el OCR cuentan como texto
(aviso `ocr:[n,...]`); con menos siguen sin texto. Las solo vectoriales nunca van a OCR. Sin los
binarios: aviso `ocr_no_disponible`. Si vence el tiempo: `rechazado` con aviso `tiempo`.

Escaneo con texto: una pagina cuyas imagenes cubren >= 50 % de su area (un escaneo con un
sello de firma encima) tambien va a OCR aunque traiga texto; el OCR sustituye al texto extraido
solo si lee MAS alfanumericos (un bloque por pagina, aviso `ocr:[n]`). Si el OCR no esta o falla,
esa pagina consta en `paginas_sin_texto` (documento `parcial`) y se conserva el texto extraido.
Una excepcion al leer una pagina la deja en `paginas_sin_texto` sin perder el resto.

Corre dentro del hijo aislado. Nunca registra ni devuelve la contrasena ni texto del documento.
"""

from __future__ import annotations

import io
import time
from collections import Counter

from docintake.formatos import titulos_pdf

from docintake.metadatos import de_pdf
from docintake.ocr import ocr_pdf
from docintake.registro import Contexto, Conversion, registrar
from docintake.formatos.tablas import tabla_markdown as _tabla_markdown
from docintake.tipos import Tramo

_MIN_ALNUM = 20  # menos que esto, con imagen o dibujo en la pagina, cuenta como sin texto
# Objetos vectoriales (lineas, rectangulos, curvas) desde los que una pagina sin texto se
# considera dibujo (planos, texto convertido a trazos). Solo se evalua en paginas que ya
# estan bajo _MIN_ALNUM, asi que un borde o un subrayado suelto (pocos objetos) no cuentan.
_MIN_VECTORES = 5
_COBERTURA_IMAGEN = 0.5  # imagenes que cubren al menos esta fraccion de la pagina = escaneo
_MARGEN_OCR = 2.0  # segundos que se dejan al padre antes de su tope para devolver el resultado


def _contrasena_mala(exc: BaseException) -> bool:
    from pdfminer.pdfdocument import PDFPasswordIncorrect

    visto: BaseException | None = exc
    while visto is not None:
        if isinstance(visto, PDFPasswordIncorrect):
            return True
        if any(isinstance(a, PDFPasswordIncorrect) for a in visto.args):
            return True
        visto = visto.__cause__ or visto.__context__
    return False


def _dentro(obj: dict, cajas: list[tuple[float, float, float, float]]) -> bool:
    cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
    return any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in cajas)


def _cobertura(pagina) -> float:
    """Fraccion del area de la pagina cubierta por imagenes (suma recortada a la pagina)."""
    area = float(pagina.width) * float(pagina.height)
    if area <= 0:
        return 0.0
    suma = 0.0
    for im in pagina.images:
        ancho = min(im["x1"], pagina.width) - max(im["x0"], 0)
        alto = min(im["bottom"], pagina.height) - max(im["top"], 0)
        if ancho > 0 and alto > 0:
            suma += ancho * alto
    return min(suma / area, 1.0)


def _distancia(texto, marcado, inicio):
    # Mantener la separacion tambien al cambiar de pagina.
    for antes, despues in zip(texto.split("\n"), marcado.split("\n"), strict=True):
        inicio = 2 if antes != despues else max(0, inicio - 1)
    return inicio


def _medir(cuerpo, texto, frecuencias, avisos):
    try:
        return titulos_pdf.medir(cuerpo, texto, frecuencias)
    except Exception:  # noqa: BLE001 - conservar el texto aunque fallen las fuentes
        if "titulos_no_disponibles" not in avisos:
            avisos.append("titulos_no_disponibles")
        return []


def _cuerpo(pagina, cajas):
    return pagina.filter(lambda o: not _dentro(o, cajas)) if cajas else pagina


def _pagina(pagina):
    """(Markdown de la pagina, sin_texto, hay_tabla_dudosa, con_imagen, escaneo): `escaneo` =
    imagenes que cubren >= la mitad de la pagina, aunque traiga texto (un sello)."""
    tablas = pagina.find_tables()
    cajas = [t.bbox for t in tablas]
    cuerpo = _cuerpo(pagina, cajas)
    texto = (cuerpo.extract_text() or "").strip()
    partes = [texto] if texto else []
    dudosa = False
    for t in tablas:
        filas = t.extract()
        if filas and any(any(c and str(c).strip() for c in f) for f in filas):
            md, d = _tabla_markdown(filas)
            dudosa = dudosa or d
            partes.append(md)
    alnum = sum(c.isalnum() for p in partes for c in p)
    sin_texto = alnum < _MIN_ALNUM and (
        len(pagina.images) > 0
        or len(pagina.lines) + len(pagina.rects) + len(pagina.curves) >= _MIN_VECTORES
    )
    escaneo = len(pagina.images) > 0 and _cobertura(pagina) >= _COBERTURA_IMAGEN
    return "\n\n".join(partes), sin_texto, dudosa, len(pagina.images) > 0, escaneo, texto, cajas, cuerpo


def convertir_pdf(datos: bytes, contexto: Contexto) -> Conversion:
    import pdfplumber

    inicio = time.monotonic()

    clave = contexto.contrasena or ""
    # Primero sin contrasena: un PDF solo restringido abre asi aunque el consumidor pase una.
    pdf = None
    restringido = False
    usada = ""  # contrasena con la que abrio (solo para descifrar la copia del OCR)
    for intento in ("", clave) if clave else ("",):
        try:
            pdf = pdfplumber.open(io.BytesIO(datos), password=intento)
            restringido = intento == ""
            usada = intento
            break
        except Exception as exc:  # noqa: BLE001
            if not _contrasena_mala(exc):
                raise
    if pdf is None:
        return Conversion(estado="no_soportado", tramos=[], avisos=["requiere_contrasena"], paginas=None, hojas=None)
    with pdf:
        crudos = de_pdf(pdf)
        avisos: list[str] = []
        if restringido and getattr(pdf.doc, "encryption", None) is not None:
            avisos.append("pdf_restringido")  # cifrado, pero abre sin contrasena
        cifrado = getattr(pdf.doc, "encryption", None) is not None
        total = len(pdf.pages)
        tramos: list[Tramo] = []
        candidatas: list[int] = []  # sin texto y con imagen: van a OCR
        sin_texto: list[int] = []
        escaneos: dict[int, int] = {}  # pagina con texto pero mayormente imagen -> alnum extraidos
        aproximadas = False
        procesadas = min(total, contexto.limites.pdf_paginas)
        indice = titulos_pdf.de_marcadores(pdf)
        frecuencias = Counter()
        medidas = {}
        cuerpos = {}
        inicio_titulo = 0
        hay_titulos = False
        for n in range(1, procesadas + 1):
            try:
                md, vacia, dudosa, con_imagen, escaneo, texto, cajas, cuerpo = _pagina(pdf.pages[n - 1])
                if texto:
                    cuerpos[n] = texto, cajas
                    if indice:
                        marcado = titulos_pdf.marcar(texto, indice.get(n, []), inicio=inicio_titulo)
                        hay_titulos |= marcado != texto
                        inicio_titulo = _distancia(texto, marcado, inicio_titulo)
                        md = marcado + md[len(texto):]
                    else:
                        medidas[n] = _medir(cuerpo, texto, frecuencias, avisos)
            except Exception:  # noqa: BLE001 - una pagina rota no pierde el documento
                sin_texto.append(n)
                continue
            finally:
                pdf.pages[n - 1].close()
            aproximadas = aproximadas or dudosa
            if vacia:
                sin_texto.append(n)
                if con_imagen:
                    candidatas.append(n)
            elif escaneo:
                candidatas.append(n)
                escaneos[n] = sum(c.isalnum() for c in md)
            if md:
                tramos.append(Tramo(f"pagina:{n}", md))
        if not hay_titulos:
            # Si ningun titulo coincide, recuperar solo el cuerpo sin repetir find_tables.
            if indice:
                for n, (texto, cajas) in cuerpos.items():
                    pagina = pdf.pages[n - 1]
                    try:
                        medidas[n] = _medir(_cuerpo(pagina, cajas), texto, frecuencias, avisos)
                    finally:
                        pagina.close()
            base = titulos_pdf.mediana(frecuencias)
            inicio_titulo = 0
            for i, tramo in enumerate(tramos):
                n = int(tramo.ref.split(":")[1])
                if lineas := medidas.get(n):
                    texto = cuerpos[n][0]
                    marcado = "\n".join(titulos_pdf.por_tamano(lineas, base, inicio=inicio_titulo))
                    inicio_titulo = _distancia(texto, marcado, inicio_titulo)
                    tramos[i] = Tramo(tramo.ref, marcado + tramo.texto[len(texto):])
    leidas: list[int] = []
    if candidatas:
        # `fin`: plazo absoluto (reloj monotonico, compartido entre procesos en Linux) que pone
        # `convertir`; un correo lo reparte entre sus adjuntos. Se respeta el menor de los dos.
        fin = min(contexto._fin, inicio + contexto.limites.segundos)
        restante = fin - time.monotonic() - _MARGEN_OCR
        resultado = ocr_pdf(
            datos, candidatas, segundos=restante,
            contrasena=usada if cifrado else None, trabajo=contexto.trabajo,
        )  # fmt: skip
        if isinstance(resultado, str):
            if resultado == "tiempo":
                return Conversion(estado="rechazado", tramos=[], avisos=[*avisos, "tiempo"], paginas=total, hojas=None, metadatos=crudos)
            avisos.append(resultado)  # ocr_no_disponible | ocr_fallido
            sin_texto.extend(n for n in escaneos if n not in sin_texto)  # no se pudo leer
            sin_texto.sort()
        else:
            for n, texto in resultado.items():
                alnum = sum(c.isalnum() for c in texto)
                if n in escaneos:  # con texto propio: el OCR solo lo reemplaza si lee mas
                    mejor = alnum > escaneos[n]
                else:
                    mejor = alnum >= _MIN_ALNUM
                if mejor:
                    leidas.append(n)
                    tramos[:] = [t for t in tramos if t.ref != f"pagina:{n}"]  # un bloque por pagina
                    tramos.append(Tramo(f"pagina:{n}", texto))
            tramos.sort(key=lambda t: int(t.ref.split(":")[1]))
            sin_texto = [n for n in sin_texto if n not in leidas]
            if leidas:
                avisos.append("ocr:[" + ",".join(map(str, leidas)) + "]")
    if sin_texto:
        avisos.append("paginas_sin_texto:[" + ",".join(map(str, sin_texto)) + "]")
    if total > procesadas:
        avisos.append(f"paginas_truncadas:{total}")
    if aproximadas:
        avisos.append("tablas_aproximadas")
    if procesadas and len(sin_texto) == procesadas:
        return Conversion(estado="requiere_ocr", tramos=[], avisos=avisos, paginas=total, hojas=None, metadatos=crudos)
    parcial = bool(sin_texto) or total > procesadas
    return Conversion(estado="parcial" if parcial else "ok", tramos=tramos, avisos=avisos, paginas=total, hojas=None, metadatos=crudos)


registrar("pdf", convertir_pdf)
