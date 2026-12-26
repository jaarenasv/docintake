"""Correos .eml con adjuntos, con la biblioteca estandar `email`.

Corre dentro del hijo aislado. Cada adjunto se convierte en el MISMO proceso llamando directo al
conversor de su tipo (detectado por contenido). Los conversores se buscan en la copia del
registro que `convertir` pasa en `contexto._registro` (con spawn el hijo no ve los registros
hechos en el padre); si se llama directo se usa el registro del modulo.

Refs: cuerpo `seccion:cuerpo`; adjunto `adjunto:<n>/<nombre saneado>` y sus refs internos
`adjunto:<n>/<nombre>#<ref interno>`. `n` es 1-based, en orden de aparicion DENTRO de cada
mensaje; en un correo adjunto la numeracion reinicia y las refs se encadenan:
`adjunto:1/fw.eml#adjunto:1/x.pdf#pagina:1`. El tope `adjuntos` cuenta todo el arbol. Los avisos
internos de un adjunto llevan el prefijo `adjunto:<n>:`.
"""

from __future__ import annotations

import email
import math
import os
import time
import email.policy
from email.message import Message

from docintake import registro
from docintake.deteccion import _detectar_con, detectar_tipo
from docintake.metadatos import fecha_iso
from docintake.registro import Conversion, registrar
from docintake.tipos import Limites, Tramo

_MAX_NOMBRE = 100
_ENCABEZADOS = (("De", "From"), ("Para", "To"), ("Fecha", "Date"), ("Asunto", "Subject"))


def _nombre_saneado(nombre: str | None, n: int) -> str:
    base = (nombre or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if c.isprintable()).strip()[:_MAX_NOMBRE].strip()
    return base or f"adjunto-{n}"


def _linea(valor: object) -> str:
    return " ".join(str(valor).split())


def _hojas(msg: Message):
    """Partes hoja en orden, entrando solo en multipart/* (un message/rfc822 es una hoja)."""
    if msg.is_multipart() and msg.get_content_maintype() == "multipart":
        for p in msg.get_payload():
            yield from _hojas(p)
    else:
        yield msg


def _es_cuerpo(parte: Message) -> bool:
    if parte.get_content_type() not in ("text/plain", "text/html"):
        return False
    return parte.get_filename() is None and parte.get_content_disposition() != "attachment"


def _texto(parte: Message) -> str:
    try:
        return parte.get_content()
    except (LookupError, UnicodeError):
        return (parte.get_payload(decode=True) or b"").decode("utf-8", "replace")


def _html_a_texto(
    html: str, registro_: dict, limites: Limites, ctx: dict, avisos: list[str]
) -> str:
    fn = registro_.get("html") or registro.obtener("html")
    contexto = registro.Contexto(limites, _fin=ctx["fin"], trabajo=ctx["trabajo"])
    salida = fn(('<meta charset="utf-8">' + html).encode("utf-8"), contexto)
    avisos.extend(a for a in salida.avisos if a.startswith("ocr_imagenes"))
    return "\n\n".join(t.texto.strip() for t in salida.tramos if t.texto.strip())


def _cuerpo(msg: Message, registro_: dict, limites: Limites, ctx: dict) -> tuple[str, list[str]]:
    partes = [p for p in _hojas(msg) if _es_cuerpo(p)]
    planos = [p for p in partes if p.get_content_type() == "text/plain" and _texto(p).strip()]
    if planos:
        return "\n\n".join(_texto(p).strip() for p in planos), []
    htmls = [p for p in partes if p.get_content_type() == "text/html"]
    if not htmls:
        return "", []
    textos: list[str] = []
    avisos: list[str] = []
    for p in htmls:
        try:
            textos.append(_html_a_texto(_texto(p), registro_, limites, ctx, avisos))
        except Exception:  # noqa: BLE001 - nunca se propaga texto del documento
            avisos.append("cuerpo_html_fallido")
    return "\n\n".join(t for t in textos if t), avisos


def _tipo_adjunto(datos: bytes, extension: str, ctx: dict) -> str:
    """Tipo del adjunto con las firmas y extensiones registradas en el padre (o las del modulo)."""
    tablas = ctx.get("deteccion")
    try:
        if isinstance(tablas, dict):
            return _detectar_con(datos, extension, tablas["firmas"], tablas["extensiones"])
        return detectar_tipo(datos, extension)
    except Exception:  # noqa: BLE001 - un adjunto raro es desconocido, nunca una excepcion
        return "desconocido"


def _convertir_adjunto(
    datos: bytes, forzar_eml: bool, limites: Limites, registro_: dict, ctx: dict, profundidad: int,
    extension: str = "",
) -> tuple[str, list[Tramo], list[str]]:
    """(estado, tramos, avisos) de un adjunto. Estado: ok|parcial|requiere_ocr|no_soportado|
    rechazado."""
    if len(datos) > limites.archivo_bytes:
        return "rechazado", [], []
    tipo = "eml" if forzar_eml else _tipo_adjunto(datos, extension, ctx)
    if tipo == "msg":
        from docintake.formatos import msg  # import tardio: msg usa este modulo

        salida_msg = msg.mensaje_desde_bytes(datos, limites, registro_, ctx, profundidad + 1)
        if salida_msg is not None:
            return salida_msg
        tipo = "ole"  # OLE con la cadena de un .msg pero sin serlo: un .doc, .xls...
    if tipo == "imagen" and registro_.get("imagen") is None:
        return "requiere_ocr", [], []
    if tipo == "eml":
        mensaje = email.message_from_bytes(datos, policy=email.policy.default)
        estado, tramos, avisos = _mensaje(mensaje, limites, registro_, ctx, profundidad + 1)
        return estado, tramos, avisos
    fn = registro_.get(tipo)
    if fn is None:
        return "no_soportado", [], []
    try:
        # Sin contrasena: la del consumidor es del documento principal, no de sus adjuntos.
        contexto_hijo = registro.Contexto(
            limites=limites,
            extension=extension,
            contrasena=None,
            trabajo=ctx["trabajo"],
            _fin=ctx["fin"],
            _registro=registro_,
        )
        salida = fn(datos, contexto_hijo)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001
        return "no_soportado", [], ["conversion_fallida"]
    estado, tramos, avisos = salida.estado, salida.tramos, salida.avisos
    if estado in ("ok", "parcial") and not any(t.texto.strip() for t in tramos):
        return "no_soportado", [], [*avisos, "sin_texto"]
    return estado, tramos, avisos


def _mensaje(
    msg: Message, limites: Limites, registro_: dict, ctx: dict, profundidad: int
) -> tuple[str, list[Tramo], list[str]]:
    cabecera = [f"**{es}:** {_linea(msg[en])}" for es, en in _ENCABEZADOS if msg[en] is not None]
    cuerpo, avisos = _cuerpo(msg, registro_, limites, ctx)
    texto = "\n".join(cabecera) + ("\n\n" + cuerpo if cuerpo else "")
    tramos = [Tramo("seccion:cuerpo", texto)]
    parcial = any(not a.startswith("ocr_imagenes:") for a in avisos)
    n = 0
    for parte in _hojas(msg):
        if _es_cuerpo(parte):
            continue
        n += 1
        if parte.get_content_type() == "message/rfc822":
            interno = parte.get_payload()
            contenido = interno[0].as_bytes() if interno else b""
            es_eml = True
        else:
            contenido = parte.get_payload(decode=True) or b""
            es_eml = False
        if ((es_eml or detectar_tipo(contenido) in ("eml", "msg"))
                and profundidad + 1 > limites.anidacion):
            ctx["anidacion"] = True
            parcial = True
            continue
        if ctx["vistos"] >= limites.adjuntos:
            ctx["omitidos"] += 1
            parcial = True
            continue
        ctx["vistos"] += 1
        nombre = _nombre_saneado(parte.get_filename(), n)
        ref = f"adjunto:{n}/{nombre}"
        # Texto plano adjunto: su texto va en el propio bloque del adjunto (sin conversor).
        es_texto = not es_eml and parte.get_content_type() == "text/plain"
        if es_texto:
            estado, internos, av_internos = (
                ("rechazado", [], []) if len(contenido) > limites.archivo_bytes
                else ("ok", [], [])
            )  # fmt: skip
        else:
            estado, internos, av_internos = _convertir_adjunto(
                contenido, es_eml, limites, registro_, ctx, profundidad,
                os.path.splitext(parte.get_filename() or "")[1].lower(),
            )
        if es_texto and estado == "ok":
            tramos.append(Tramo(ref, f"Adjunto {n}: {nombre}\n\n{_texto(parte).strip()}"))
        else:
            tramos.append(Tramo(ref, f"Adjunto {n}: {nombre}"))
        tramos.extend(Tramo(f"{ref}#{t.ref}", t.texto) for t in internos)
        avisos.extend(f"adjunto:{n}:{a}" for a in av_internos)
        if estado != "ok":
            parcial = True
            avisos.append(f"adjunto_{estado}:{n}")
    return ("parcial" if parcial else "ok"), tramos, avisos


def _nuevo_ctx(contexto: registro.Contexto) -> dict:
    """Estado compartido por todo el arbol de un correo (contadores, plazo, carpeta de trabajo)."""
    return {"vistos": 0, "omitidos": 0, "anidacion": False,
            "fin": (contexto._fin if contexto._fin != math.inf
                    else time.monotonic() + contexto.limites.segundos),
            "trabajo": contexto.trabajo,
            "deteccion": contexto._extra.get("deteccion")}  # fmt: skip


def _metadatos_eml(msg: Message) -> dict[str, str]:
    """Metadatos crudos de un .eml: Subject, Date, From. Nunca lanza."""
    crudos: dict[str, str] = {}
    try:
        asunto = msg["Subject"]
        if asunto is not None:
            crudos["titulo"] = str(asunto)
        fecha = msg["Date"]
        if fecha is not None:
            iso = fecha_iso(str(fecha))
            if iso is not None:
                crudos["creado"] = iso
        remitente = msg["From"]
        if remitente is not None:
            crudos["remitente"] = str(remitente)
    except Exception:  # noqa: BLE001 - los metadatos de correo nunca lanzan
        return {}
    return crudos


def convertir_eml(datos: bytes, contexto: registro.Contexto) -> Conversion:
    registro_ = contexto._registro or dict(registro._CONVERSORES)
    ctx = _nuevo_ctx(contexto)
    msg = email.message_from_bytes(datos, policy=email.policy.default)
    crudos = _metadatos_eml(msg)
    estado, tramos, avisos = _mensaje(msg, contexto.limites, registro_, ctx, 1)
    if ctx["omitidos"]:
        avisos.append(f"adjuntos_omitidos:{ctx['omitidos']}")
    if ctx["anidacion"]:
        avisos.append("anidacion")
    return Conversion(
        estado=estado, tramos=tramos, avisos=avisos, paginas=None, hojas=None, metadatos=crudos)


registrar("eml", convertir_eml)
