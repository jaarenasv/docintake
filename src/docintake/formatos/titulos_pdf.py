"""Titulos del cuerpo del PDF por indice o por tamano de letra."""

from collections import Counter, defaultdict, deque
from itertools import islice

# En el pliego de 11 pt medimos 14/11 = 1.273 y 20/11 = 1.818; rotulos del plano = 1.
UMBRAL_H2 = 1.25
UMBRAL_H1 = 1.6
MAX_LARGO_TITULO = 120


def _destino(doc, destino, paginas):
    from pdfminer.pdftypes import PDFObjRef
    from pdfminer.psparser import PSLiteral

    vistos = set()
    for _ in range(32):
        if isinstance(destino, list):
            return paginas[destino[0].objid]
        if isinstance(destino, PDFObjRef):
            clave = destino.objid
            if clave in vistos:
                break
            vistos.add(clave)
            destino = destino.resolve()
        elif isinstance(destino, dict):
            destino = destino["D"]
        else:
            if isinstance(destino, PSLiteral):
                destino = destino.name
            if not isinstance(destino, (str, bytes)) or destino in vistos:
                break
            vistos.add(destino)
            destino = doc.get_dest(destino)
    raise ValueError("destino invalido")


def de_marcadores(pdf) -> dict[int, list[tuple[int, str]]]:
    from pdfminer.pdftypes import PDFObjRef

    resultado = {}
    try:
        indice = pdf.doc.get_outlines()
        paginas = {}
        for n, pagina in enumerate(pdf.pages, 1):
            objeto = pagina.page_obj
            paginas[getattr(objeto, "objid", None) or objeto.pageid] = n
        for nivel, titulo, destino, accion, _ in islice(indice, 1000):
            if destino is None:
                if isinstance(accion, PDFObjRef):
                    accion = accion.resolve()
                    if isinstance(accion, PDFObjRef):
                        return {}
                if getattr(accion.get("S"), "name", None) != "GoTo":
                    continue
                destino = accion["D"]
            n = _destino(pdf.doc, destino, paginas)
            if titulo.strip():
                resultado.setdefault(n, []).append((min(3, max(1, nivel)), titulo))
    except Exception:  # noqa: BLE001 - incluye ausencia de indice, ciclos y destinos rotos
        return {}
    return resultado


def _normalizar(texto):
    return " ".join(texto.split())


def marcar(texto: str, titulos: list[tuple[int, str]], *, inicio: int = 0) -> str:
    pendientes = {_normalizar(t): nivel for nivel, t in reversed(titulos)}
    lineas = texto.split("\n")
    for i, linea in enumerate(lineas):
        nivel = pendientes.pop(_normalizar(linea), None)
        if nivel and i >= inicio:
            lineas[i] = "#" * nivel + " " + linea
            inicio = i + 3
    return "\n".join(lineas)


def por_tamano(lineas: list[tuple[str, float]], mediana: float, *, inicio: int = 0) -> list[str]:
    salida = []
    for i, (texto, puntos) in enumerate(lineas):
        limpio = texto.strip()
        if (
            i >= inicio and mediana > 0 and puntos >= UMBRAL_H2 * mediana
            and 0 < len(limpio) <= MAX_LARGO_TITULO and not limpio.endswith(".")
        ):
            texto = ("# " if puntos >= UMBRAL_H1 * mediana else "## ") + texto
            inicio = i + 3
        salida.append(texto)
    return salida


def medir(cuerpo, texto, frecuencias):
    """Empareja en orden sin volver a buscar desde el principio en cada linea."""
    if not texto or not cuerpo.chars:
        return []
    posiciones = defaultdict(deque)
    lineas = texto.split("\n")
    for i, linea in enumerate(lineas):
        posiciones[_normalizar(linea)].append(i)
    puntos = [0.0] * len(lineas)
    anterior = -1
    for linea in cuerpo.extract_text_lines():
        cola = posiciones[_normalizar(linea["text"])]
        while cola and cola[0] <= anterior:
            cola.popleft()
        if cola and linea["chars"]:
            anterior = cola.popleft()
            cuenta = Counter(round(c["size"], 4) for c in linea["chars"])
            puntos[anterior] = cuenta.most_common(1)[0][0]
    frecuencias.update(round(c["size"], 4) for c in cuerpo.chars)
    return list(zip(lineas, puntos, strict=True))


def mediana(frecuencias):
    total = sum(frecuencias.values())
    acumulado = 0
    centrales = []
    for puntos, cantidad in sorted(frecuencias.items()):
        acumulado += cantidad
        for indice in ((total - 1) // 2, total // 2):
            if acumulado - cantidad <= indice < acumulado:
                centrales.append(puntos)
    return sum(centrales) / 2
