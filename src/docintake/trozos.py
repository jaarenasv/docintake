"""Analisis del Markdown de docintake y su corte en trozos con procedencia."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from docintake.tipos import Resultado

MARCA = re.compile(r"^\ufeff?<!-- docintake: (.*?) -->\r?$\n?", re.MULTILINE)

_SEP_TABLA = re.compile(r"\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*\r?$")
_CODIGO_ABRE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")
_TITULO = re.compile(r" {0,3}#{1,6}[ \t]")
# un cierre opcional, SIN espacio dentro de la clase
_CIERRE = r"[\"')\u201d\u2019\u00bb\]]?"
_SENTENCIA = re.compile(r"[.!?…]" + _CIERRE + r"\s")


@dataclass(frozen=True)
class Trozo:
    """Tramo `inicio:fin` del Markdown de origen (con marcadores). `texto` es ese tramo sin
    marcadores y, si parte una tabla, con su encabezado delante; `refs`, los bloques que toca."""
    indice: int
    texto: str
    refs: tuple[str, ...]
    inicio: int
    fin: int


@dataclass(frozen=True)
class _Tabla:
    inicio: int
    fin: int
    encabezado: str
    filas: tuple[int, ...]
    fines: tuple[int, ...]  # fin de cada fila, sin el salto


def _ref_original(marcador: str) -> str:
    """Devuelve la ref original del marcador: pagina=1 -> pagina:1."""
    return re.sub(r"(^|#)(pagina|seccion|hoja|diapositiva|adjunto)=", r"\1\2:", marcador)


class _Documento:
    """Analiza el Markdown en bloques, tablas y puntos de corte."""

    def __init__(self, md: str, maximo: int, refs: tuple[str, ...] | None = None) -> None:
        self.md, self.maximo = md, maximo
        halladas = list(MARCA.finditer(md))
        self.marcas = [(m.start(), m.end()) for m in halladas]
        self._ini = [a for a, _ in self.marcas]
        self._antes = [0]  # caracteres de marcadores antes del marcador i
        for a, b in self.marcas:
            self._antes.append(self._antes[-1] + b - a)
        self._armar_bloques(halladas, refs)
        self._recorrer_lineas()

    def _ocultos(self, p: int) -> int:  # caracteres de marcadores en md[:p]
        i = bisect_right(self._ini, p) - 1
        return 0 if i < 0 else self._antes[i] + min(p, self.marcas[i][1]) - self._ini[i]

    def largo(self, a: int, b: int) -> int:
        return b - a - (self._ocultos(b) - self._ocultos(a))

    def alcance(self, a: int, n: int) -> int:
        return a + bisect_right(range(a, len(self.md) + 1), n, key=lambda b: self.largo(a, b)) - 1

    # ------------------------------------------------------------------ analisis

    def _armar_bloques(self, halladas: list[re.Match[str]], refs: tuple[str, ...] | None) -> None:
        bloques: list[tuple[str | None, int, int]] = []
        n = len(self.md)
        propias = refs if refs is not None and len(refs) == len(self.marcas) else None
        if not self.marcas:
            if n:
                bloques.append((None, 0, n))
        else:
            primera = self.marcas[0][0]
            if primera > 0:
                bloques.append((None, 0, primera))
            for idx, (a, b) in enumerate(self.marcas):
                fin = self.marcas[idx + 1][0] if idx + 1 < len(self.marcas) else n
                ref = propias[idx] if propias else _ref_original(halladas[idx].group(1))
                bloques.append((ref, b, fin))
        self.bloques = bloques
        self.tablas: list[_Tabla] = []

    def _recorrer_lineas(self) -> None:
        md = self.md
        lineas: list[tuple[int, int, str]] = []
        pos = 0
        for texto in md.split("\n"):
            lineas.append((pos, pos + len(texto), texto))
            pos += len(texto) + 1

        inicios_marcas = {a for a, _ in self.marcas}
        cortes: list[list[int]] = [[], [], [], [], []]
        # clase 0: inicios de marcadores distintos de 0
        for a in self._ini:
            if a != 0:
                cortes[0].append(a)

        codigo = 0
        cerca = ""
        previa = "inicio"
        idx = 0
        num = len(lineas)
        while idx < num:
            ini, _fin, texto = lineas[idx]

            if ini in inicios_marcas:
                codigo = 0
                previa = "inicio"
                idx += 1
                continue

            if texto.strip() == "":
                previa = "blanca"
                idx += 1
                continue

            if codigo > 0:
                limpio = texto.strip()
                if len(limpio) >= codigo and limpio == cerca[0] * len(limpio):
                    codigo = 0
            else:
                abre = _CODIGO_ABRE.match(texto)
                cerca = (abre.group(1) or abre.group(2)) if abre else ""
                codigo = len(cerca)

            sig = lineas[idx + 1][2] if idx + 1 < num else ""
            if texto.startswith("|") and codigo == 0 and _SEP_TABLA.match(sig):
                sig_fin = lineas[idx + 1][1]
                tabla_inicio = ini
                tabla_fin = sig_fin
                filas: list[tuple[int, int, str]] = []
                j = idx + 2
                while j < num:
                    f_ini, f_fin, f_texto = lineas[j]
                    if f_ini in inicios_marcas:
                        break
                    if f_texto.startswith("|"):
                        filas.append((f_ini, f_fin, f_texto))
                        tabla_fin = f_fin
                        j += 1
                    else:
                        break
                encabezado = f"{texto}\n{lineas[idx + 1][2]}\n"
                t = _Tabla(
                    tabla_inicio,
                    tabla_fin,
                    encabezado,
                    tuple(f[0] for f in filas),
                    tuple(f[1] for f in filas),
                )
                self.tablas.append(t)
                if ini > 0:
                    if previa == "blanca":
                        cortes[2].append(ini)
                    elif previa == "texto":
                        cortes[3].append(ini)
                if t.fin - t.inicio > self.maximo:
                    cortes[2].extend(f[0] for f in filas[1:])
                    for f_ini, _f_fin, f_texto in filas:
                        if len(f_texto) > self.maximo:
                            _espacios(f_ini, f_texto, cortes)
                previa = "texto"
                idx = j
                continue

            if ini > 0:
                if previa == "blanca":
                    cortes[2].append(ini)
                elif previa == "texto":
                    cortes[3].append(ini)
            if codigo == 0 and ini > 0 and _TITULO.match(texto):
                cortes[1].append(ini)
            for m in _SENTENCIA.finditer(texto):
                cortes[3].append(ini + m.end())
            _espacios(ini, texto, cortes)
            previa = "texto"
            idx += 1

        self.cortes = tuple(sorted(set(lista)) for lista in cortes)


def _espacios(ini: int, texto: str, cortes: list[list[int]]) -> None:
    for m in re.finditer(r"\s+", texto):
        if m.end() < len(texto) and m.start() > 0:
            cortes[4].append(ini + m.end())


def _blanco(c: str) -> bool:
    return c.isspace() or c == "\ufeff"                  # un BOM tampoco es texto


def _avanzar(md: str, a: int, doc: _Documento) -> int:
    """Avanza `a` sobre blancos y marcadores; si cae dentro de un marcador, va a su fin."""
    n = len(md)
    marcas = doc.marcas
    inicios = doc._ini
    while a < n:
        i = bisect_right(inicios, a) - 1
        if i >= 0 and marcas[i][0] <= a < marcas[i][1]:
            a = marcas[i][1]
            continue
        if _blanco(md[a]):
            a += 1
            continue
        break
    return a


def _tabla_en(tablas: list[_Tabla], inicios: list[int], p: int) -> _Tabla | None:
    i = bisect_right(inicios, p) - 1
    if i >= 0:
        t = tablas[i]
        if t.inicio <= p < t.fin:
            return t
    return None


def _es_inicio_fila(t: _Tabla, a: int) -> bool:
    i = bisect_left(t.filas, a)
    return i < len(t.filas) and t.filas[i] == a


def _largo_fila(t: _Tabla, i: int) -> int:
    return t.fines[i] - t.filas[i]


def _tabla_que_cabe(
    tablas: list[_Tabla], inicios: list[int], a: int, limite: int, maxc: int
) -> _Tabla | None:
    t = _tabla_en(tablas, inicios, limite)
    return t if t and a < t.inicio < limite and t.fin - t.inicio <= maxc else None


def _ultimo_punto(cortes: tuple[list[int], ...], mitad: int, limite: int) -> int | None:
    for clase in cortes:
        i = bisect_right(clase, limite) - 1
        if i >= 0 and clase[i] > mitad:
            return clase[i]
    return None


def _inicio_de_fila(
    md: str, tablas: list[_Tabla], inicios: list[int], a: int, limite: int, maxc: int
) -> int | None:
    """Donde cortar para no partir una fila que cabe entera en un trozo."""
    t = _tabla_en(tablas, inicios, limite)
    if t is None or not t.filas:
        return None
    i = bisect_right(t.filas, limite) - 1
    if i >= 1:
        return t.filas[i] if a < t.filas[i] and _largo_fila(t, i) <= maxc else None
    if a < t.inicio and t.fines[0] - t.inicio <= maxc:     # la primera fila va con su encabezado
        return t.inicio
    if i == 0 and a < t.filas[0] and _largo_fila(t, 0) <= maxc:
        return t.filas[0]
    return None


def _es_inicio_tabla_o_fila(tablas: list[_Tabla], inicios: list[int], b: int) -> bool:
    t = _tabla_en(tablas, inicios, b)
    return t is not None and (b == t.inicio or _es_inicio_fila(t, b))


def _recortar(md: str, a: int, b: int, doc: _Documento) -> tuple[int, int]:
    """Quita blancos y marcadores de ambos extremos de [a, b)."""
    marcas = doc.marcas
    inicios = doc._ini
    ini = a
    while ini < b:
        i = bisect_right(inicios, ini) - 1
        if i >= 0 and marcas[i][0] <= ini < marcas[i][1]:
            ini = marcas[i][1]
            continue
        if _blanco(md[ini]):
            ini += 1
            continue
        break
    fin = b
    while fin > ini:
        p = fin - 1
        i = bisect_right(inicios, p) - 1
        if i >= 0 and marcas[i][0] <= p < marcas[i][1]:
            fin = marcas[i][0]
            continue
        if _blanco(md[p]):
            fin -= 1
            continue
        break
    return ini, fin


def _texto_sin_marcas(md: str, ini: int, fin: int, doc: _Documento) -> str:
    partes: list[str] = []
    p = ini
    for i in range(bisect_left(doc._ini, ini), bisect_left(doc._ini, fin)):
        partes.append(md[p:doc.marcas[i][0]])
        p = doc.marcas[i][1]
    partes.append(md[p:fin])
    return "".join(partes)


def _refs_en(doc: _Documento, ini: int, fin: int) -> tuple[str, ...]:
    refs: dict[str, None] = {}
    i = max(bisect_right(doc.bloques, ini, key=lambda b: b[1]) - 1, 0)
    while i < len(doc.bloques) and doc.bloques[i][1] < fin:
        ref, b_ini, b_fin = doc.bloques[i]
        if ref is not None and doc.md[max(ini, b_ini):min(fin, b_fin)].strip():
            refs[ref] = None
        i += 1
    return tuple(refs)


def _siguiente_inicio_palabra(md: str, s: int, b: int) -> int | None:
    return next((p for p in range(s, b + 1) if md[p - 1].isspace() and not md[p].isspace()), None)


def trocear(
    fuente: Resultado | str, *, max_caracteres: int = 2000, solape: int = 200
) -> tuple[Trozo, ...]:
    """Corta el Markdown en trozos de a lo sumo `max_caracteres`, con sus refs."""
    if not isinstance(fuente, (Resultado, str)):
        raise TypeError("fuente debe ser Resultado o str")
    if isinstance(max_caracteres, bool) or not isinstance(max_caracteres, int):
        raise ValueError("max_caracteres debe ser un entero")
    if max_caracteres < 1:
        raise ValueError("max_caracteres debe ser al menos 1")
    if isinstance(solape, bool) or not isinstance(solape, int):
        raise ValueError("solape debe ser un entero")
    if solape < 0:
        raise ValueError("solape no puede ser negativo")
    if solape > max_caracteres // 2:
        raise ValueError("solape no puede superar max_caracteres // 2")

    if isinstance(fuente, Resultado):
        md = fuente.markdown
        refs = tuple(b.ref for b in fuente.bloques)
    else:
        md = fuente
        refs = None

    doc = _Documento(md, max_caracteres, refs)
    n = len(md)
    if n == 0:
        return ()

    tablas = doc.tablas
    inicios_tablas = [t.inicio for t in tablas]
    util = _recortar(md, 0, n, doc)[1]
    trozos: list[Trozo] = []
    a = 0
    while True:
        a = _avanzar(md, a, doc)
        if a >= n:
            break

        prefijo = ""
        t = _tabla_en(tablas, inicios_tablas, a)
        if (
            t is not None
            and _es_inicio_fila(t, a)
            and t.fin - t.inicio > max_caracteres
            and len(t.encabezado) <= max_caracteres // 2
            and len(t.encabezado) + _largo_fila(t, bisect_left(t.filas, a)) <= max_caracteres
        ):
            prefijo = t.encabezado

        limite = doc.alcance(a, max_caracteres - len(prefijo))
        if limite >= util:  # el resto cabe
            b = n
        elif t := _tabla_que_cabe(tablas, inicios_tablas, a, limite, max_caracteres):
            b = t.inicio
        else:
            b = (
                _ultimo_punto(doc.cortes, a + (limite - a) // 2, limite)
                or _inicio_de_fila(md, tablas, inicios_tablas, a, limite, max_caracteres)
                or limite
            )

        ini, fin = _recortar(md, a, b, doc)
        nuevo = ini < fin and (not trozos or fin > trozos[-1].fin)
        if nuevo:
            texto = prefijo + _texto_sin_marcas(md, ini, fin, doc)
            trozos.append(Trozo(len(trozos), texto, _refs_en(doc, ini, fin), ini, fin))
        if b == n:
            break

        if not nuevo or solape == 0 or _es_inicio_tabla_o_fila(tablas, inicios_tablas, b):
            a = b
            continue
        s = b - solape
        s = _siguiente_inicio_palabra(md, max(s, 1), b) or s
        t = _tabla_en(tablas, inicios_tablas, s)
        if t is not None:
            s = t.fin
        a = min(max(s, ini + 1), b)

    return tuple(trozos)
