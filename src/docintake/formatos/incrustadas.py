"""OCR opcional de imagenes incrustadas, conservando su posicion en el documento."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from docintake import ocr
from docintake.formatos import imagen
from docintake.formatos.tablas import _celda
from docintake.registro import Contexto
from docintake.tipos import Estado


@dataclass
class Lectura:
    textos: dict[int, str] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)
    incompleto: bool = False


def _vector(datos: bytes) -> bool:
    return (
        datos[40:44] == b" EMF"
        or datos.startswith((b"\xd7\xcd\xc6\x9a", b"\x01\x00\x09\x00", b"\x02\x00\x09\x00"))
        or b"<svg" in datos[:4096].lower().replace(b"\0", b"")
    )


def leer(imagenes: list[bytes], contexto: Contexto) -> Lectura:
    fin = min(contexto._fin, time.monotonic() + contexto.limites.segundos) - imagen._MARGEN_OCR
    lectura = Lectura()
    tope = min(len(imagenes), contexto.limites.imagenes_ocr)
    for inicio in range(0, tope, 10):
        paginas = []
        indices = []
        for i in range(inicio, min(inicio + 10, tope)):
            if time.monotonic() >= fin:
                lectura.incompleto = True
                return lectura
            datos = imagenes[i]
            if not datos or _vector(datos):
                continue
            _, pdf, _ = imagen._a_pdf(datos, contexto.limites, primera=True)
            if pdf is not None:
                paginas.append(pdf)
                indices.append(i + 1)
        if not paginas:
            continue
        try:
            restante = fin - time.monotonic()
            disponible = ocr._disponible_en(restante) if restante > 0 else None
            if not disponible:
                if disponible is None or time.monotonic() >= fin:
                    lectura.incompleto = True
                else:
                    lectura.avisos.append("ocr_no_disponible")
                break
            lote = imagen._unir_paginas(paginas)
            restante = fin - time.monotonic()
            if restante <= 0:
                lectura.incompleto = True
                break
            resultado = ocr.ocr_pdf(
                lote, range(1, len(paginas) + 1), segundos=restante, trabajo=contexto.trabajo
            )
        except Exception:  # noqa: BLE001 - el OCR opcional no debe perder el cuerpo
            resultado = "tiempo" if time.monotonic() >= fin else "ocr_fallido"
        if resultado == "tiempo":
            lectura.incompleto = True
            break
        if isinstance(resultado, str):
            if resultado not in lectura.avisos:
                lectura.avisos.append(resultado)
            continue
        for pagina, indice in enumerate(indices, 1):
            texto = resultado.get(pagina, "").strip()
            if sum(c.isalnum() for c in texto) >= imagen._MIN_ALNUM:
                lectura.textos[indice] = texto
    return lectura


def reemplazar(md: str, marcador: str, textos: dict[int, str]) -> str:
    partes = md.split(marcador)
    salida = [partes[0]]
    en_tabla = False
    for n, parte in enumerate(partes[1:], 1):
        anterior = partes[n - 1]
        if n == 1 or "\n" in anterior:
            en_tabla = anterior.rpartition("\n")[2].startswith("|")
        if n in textos and en_tabla:
            salida.append(f"[imagen {n}] {_celda(textos[n])}")
        elif n in textos:
            texto = "\n> ".join(textos[n].splitlines())
            if anterior and not anterior.endswith("\n"):
                salida.append("\n\n")
            elif not anterior and n > 1 and n - 1 not in textos:
                salida.append("\n\n")
            salida.append(f"> [imagen {n}] {texto}")
            if not parte.startswith("\n") and (parte or n < len(partes) - 1):
                salida.append("\n\n")
        else:
            salida.append("[imagen]")
        salida.append(parte)
    return "".join(salida)


def avisos_y_estado(lectura: Lectura, total: int, md: str) -> tuple[Estado, list[str]]:
    avisos = lectura.avisos.copy()
    if lectura.textos:
        avisos.append("ocr_imagenes:[" + ",".join(map(str, sorted(lectura.textos))) + "]")
    faltan = total - len(lectura.textos)
    if faltan:
        avisos.append(f"imagenes_no_extraidas:{faltan}")
    if lectura.incompleto:
        avisos.append("ocr_imagenes_incompleto")
    if total and not lectura.textos and not md.replace("[imagen]", "").strip():
        return "requiere_ocr", avisos
    return ("parcial" if faltan or lectura.incompleto else "ok"), avisos
