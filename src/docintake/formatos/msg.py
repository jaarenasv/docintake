"""Correos `.msg` de Outlook (contenedor OLE) con `olefile`.

Corre dentro del hijo aislado y el archivo es de un tercero: todo se acota. El RTF comprimido se
descomprime con un tope (`lzfu`), los mensajes incrustados cuentan contra el tope `anidacion`, los
adjuntos contra `adjuntos`, y lo que se lee de los streams no pasa de `archivo_bytes` en total. Un
`.msg` confirmado que no se puede leer sale `no_soportado` con `msg_ilegible`; nada se propaga.

Refs y avisos como en `.eml` (ver `formatos.eml`): cuerpo `seccion:cuerpo`, adjunto
`adjunto:<n>/<nombre>` y `adjunto:<n>/<nombre>#<ref interno>`.
"""

from __future__ import annotations

import io
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import olefile

from docintake import registro
from docintake.deteccion import detectar_tipo
from docintake.formatos import eml, legado
from docintake.formatos.lzfu import descomprimir
from docintake.formatos.rtf import rtf_a_texto
from docintake.registro import Contexto, Conversion, registrar
from docintake.tipos import Limites, Tramo

_PREFIJO = "__substg1.0_"
_PROPIEDADES = "__properties_version1.0"
_ADJUNTO = "__attach_version1.0_#"
_INCRUSTADO = "__substg1.0_3701000D"
_CABECERA_RAIZ, _CABECERA_INCRUSTADO = 32, 24
_EPOCA = datetime(1601, 1, 1, tzinfo=timezone.utc)
_MAX_PROPIEDADES = 2**20


class _Ilegible(Exception):
    """El mensaje no se pudo leer."""


class _Tope(Exception):
    """Se agoto el presupuesto de bytes leidos."""


def _codec(codepage: int | None) -> str:
    if codepage == 65001:
        return "utf-8"
    if codepage:
        nombre = f"cp{codepage}"
        try:
            "".encode(nombre)
            return nombre
        except LookupError:
            pass
    return "cp1252"


class _Lector:
    """Propiedades de un mensaje: la raiz del contenedor o un mensaje incrustado."""

    def __init__(self, ole, base: list[str], limites: Limites, ctx: dict, cabecera: int) -> None:
        self.ole, self.base, self.limites, self.ctx = ole, base, limites, ctx
        self.cabecera = cabecera
        self._fijas: dict[int, bytes] | None = None

    def leer(self, ruta: list[str]) -> bytes | None:
        """Bytes del stream, None si no existe o no se puede leer; `_Tope` si pasa del presupuesto."""
        try:
            if not self.ole.exists(ruta) or self.ole.get_type(ruta) != olefile.STGTY_STREAM:
                return None
            tam = self.ole.get_size(ruta)
            if tam > self.limites.archivo_bytes - self.ctx.get("leido", 0):
                raise _Tope
            datos = self.ole.openstream(ruta).read(tam)
        except (_Tope, MemoryError):
            raise
        except Exception:  # noqa: BLE001 - un stream roto es un stream ausente
            return None
        self.ctx["leido"] = self.ctx.get("leido", 0) + len(datos)
        return datos

    def crudo(self, id_: int, tipos: tuple[str, ...]) -> tuple[str, bytes] | None:
        for tipo in tipos:
            datos = self.leer([*self.base, f"{_PREFIJO}{id_:04X}{tipo}"])
            if datos is not None:
                return tipo, datos
        return None

    def fijas(self) -> dict[int, bytes]:
        """Valores de 8 bytes de las propiedades fijas que se usan (0x0039 y 0x3FFD)."""
        if self._fijas is None:
            self._fijas = {}
            try:
                datos = self.leer([*self.base, _PROPIEDADES]) or b""
            except _Tope:
                datos = b""
            datos = memoryview(datos)[self.cabecera : self.cabecera + _MAX_PROPIEDADES]
            for i in range(0, len(datos) - 15, 16):
                etiqueta = int.from_bytes(datos[i : i + 4], "little")
                if etiqueta in (0x00390040, 0x3FFD0003):
                    self._fijas[etiqueta >> 16] = bytes(datos[i + 8 : i + 16])
                    if len(self._fijas) == 2:
                        break
        return self._fijas

    def codec(self) -> str:
        v = self.fijas().get(0x3FFD)
        return _codec(int.from_bytes(v[:4], "little") if v else None)

    def texto(self, id_: int) -> str | None:
        r = self.crudo(id_, ("001F", "001E", "0102"))
        if r is None:
            return None
        tipo, datos = r
        if tipo == "001F":
            return datos.decode("utf-16-le", "replace").rstrip("\x00")
        return datos.decode(self.codec(), "replace").rstrip("\x00")

    def fecha(self) -> str | None:
        v = self.fijas().get(0x0039)
        if v is None:
            return None
        try:
            ft = int.from_bytes(v, "little")
            return format_datetime(_EPOCA + timedelta(microseconds=ft // 10))
        except (OverflowError, ValueError):
            return None


def _html_a_texto(html: str, registro_: dict, limites: Limites) -> str:
    fn = registro_.get("html") or registro.obtener("html")
    tramos = fn(('<meta charset="utf-8">' + html).encode("utf-8"), registro.Contexto(limites)).tramos
    return "\n\n".join(t.texto.strip() for t in tramos if t.texto.strip())


def _cuerpo(lector: _Lector, registro_: dict, limites: Limites) -> tuple[str, list[str], bool]:
    """(texto, avisos, hubo_cuerpo_declarado)."""
    avisos: list[str] = []
    plano = lector.texto(0x1000)
    if plano is not None and plano.strip():
        return plano.strip(), avisos, True
    declarado = plano is not None
    html = lector.texto(0x1013)
    if html is not None and html.strip():
        declarado = True
        try:
            texto = _html_a_texto(html, registro_, limites)
        except Exception:  # noqa: BLE001 - nunca se propaga texto del documento
            texto = ""
            avisos.append("cuerpo_html_fallido")
        if texto:
            return texto, avisos, True
    r = lector.crudo(0x1009, ("0102",))
    if r is not None and r[1]:
        declarado = True
        try:
            rtf = descomprimir(r[1], maximo=limites.archivo_bytes)
            texto = rtf_a_texto(rtf.decode("latin-1"), lector.codec()).strip()
        except ValueError:
            texto = ""
        if texto:
            return texto, avisos, True
    return "", avisos, declarado


def _linea_de(lector: _Lector) -> list[str]:
    remitente = lector.texto(0x0C1A)
    direccion = lector.texto(0x5D01)
    de = remitente or direccion
    if remitente and direccion and direccion.lower() not in remitente.lower():
        de = f"{remitente} <{direccion}>"
    datos = (("De", de), ("Para", lector.texto(0x0E04)), ("Fecha", lector.fecha()),
             ("Asunto", lector.texto(0x0037)))  # fmt: skip
    return [f"**{es}:** {eml._linea(v)}" for es, v in datos if v]


def _mensaje(
    ole, base: list[str], cabecera: int, limites: Limites, registro_: dict, ctx: dict,
    profundidad: int,
) -> tuple[str, list[Tramo], list[str]]:  # fmt: skip
    lector = _Lector(ole, base, limites, ctx, cabecera)
    clase = lector.texto(0x001A)
    cifrado = bool(clase) and clase.upper().startswith("IPM.NOTE.SMIME")
    encabezado = _linea_de(lector)
    adjuntos = sorted(
        p[-1] for p in ole.listdir(streams=False, storages=True)
        if len(p) == len(base) + 1 and p[: len(base)] == base and p[-1].startswith(_ADJUNTO)
    )  # fmt: skip
    avisos: list[str] = []
    parcial = False
    cuerpo, declarado = "", False
    if cifrado:
        avisos.append("cifrado")
        parcial = True
    else:
        try:
            cuerpo, avisos_cuerpo, declarado = _cuerpo(lector, registro_, limites)
        except _Tope:
            cuerpo, avisos_cuerpo, declarado = "", [], True
        avisos.extend(avisos_cuerpo)
        parcial = bool(avisos_cuerpo)
        if declarado and not cuerpo:
            avisos.append("cuerpo_no_extraido")
            parcial = True
    if not (encabezado or clase or declarado or adjuntos):
        raise _Ilegible
    texto = "\n".join(encabezado) + ("\n\n" + cuerpo if cuerpo else "")
    tramos = [Tramo("seccion:cuerpo", texto)]
    if cifrado:
        return "parcial", tramos, avisos
    n = 0
    for nombre_att in adjuntos:
        n += 1
        ruta = [*base, nombre_att]
        sub = _Lector(ole, ruta, limites, ctx, 8)
        incrustado = [*ruta, _INCRUSTADO]
        es_msg = False
        contenido: bytes | None = None
        try:
            es_msg = bool(ole.exists(incrustado)) and ole.get_type(incrustado) == olefile.STGTY_STORAGE
        except Exception:  # noqa: BLE001
            es_msg = False
        agotado = False
        if not es_msg:
            try:
                r = sub.crudo(0x3701, ("0102",))
                contenido = r[1] if r else None
            except _Tope:
                agotado = True
        anidado = es_msg or (contenido is not None and detectar_tipo(contenido) in ("eml", "msg"))
        if anidado and profundidad + 1 > limites.anidacion:
            ctx["anidacion"] = True
            parcial = True
            continue
        if ctx["vistos"] >= limites.adjuntos:
            ctx["omitidos"] += 1
            parcial = True
            continue
        ctx["vistos"] += 1
        try:
            nombre_bruto = sub.texto(0x3707) or sub.texto(0x3704)
        except _Tope:
            nombre_bruto = None
        nombre = eml._nombre_saneado(nombre_bruto, n)
        ref = f"adjunto:{n}/{nombre}"
        if es_msg:
            estado, internos, av_internos = _incrustado(
                ole, incrustado, limites, registro_, ctx, profundidad + 1
            )
        elif agotado:
            estado, internos, av_internos = "rechazado", [], []
        elif contenido is None:
            estado, internos, av_internos = "no_soportado", [], []
        else:
            estado, internos, av_internos = eml._convertir_adjunto(
                contenido, False, limites, registro_, ctx, profundidad,
                os.path.splitext(nombre_bruto or "")[1].lower(),
            )  # fmt: skip
        tramos.append(Tramo(ref, f"Adjunto {n}: {nombre}"))
        tramos.extend(Tramo(f"{ref}#{t.ref}", t.texto) for t in internos)
        avisos.extend(f"adjunto:{n}:{a}" for a in av_internos)
        if estado != "ok":
            parcial = True
            avisos.append(f"adjunto_{estado}:{n}")
    return ("parcial" if parcial else "ok"), tramos, avisos


def _incrustado(ole, ruta, limites, registro_, ctx, profundidad):
    """Mensaje incrustado (`3701000D`). Un objeto OLE que no es un mensaje no se lee."""
    if not ole.exists([*ruta, _PROPIEDADES]):
        return "no_soportado", [], []
    try:
        return _mensaje(ole, ruta, _CABECERA_INCRUSTADO, limites, registro_, ctx, profundidad)
    except _Ilegible:
        return "no_soportado", [], ["msg_ilegible"]
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001
        return "no_soportado", [], ["msg_ilegible"]


def _abrir(datos: bytes):
    try:
        return olefile.OleFileIO(io.BytesIO(datos))
    except Exception:  # noqa: BLE001 - contenedor roto o no OLE
        return None


def mensaje_desde_bytes(
    datos: bytes, limites: Limites, registro_: dict, ctx: dict, profundidad: int
) -> tuple[str, list[Tramo], list[str]] | None:
    """Un `.msg` dentro de otro correo (como adjunto binario). None si el contenedor no es un `.msg`
    (sin `__properties_version1.0`): quien llama lo trata como OLE normal."""
    ole = _abrir(datos)
    if ole is None:
        return "no_soportado", [], ["msg_ilegible"]
    try:
        if not ole.exists(_PROPIEDADES):
            return None
        return _mensaje(ole, [], _CABECERA_RAIZ, limites, registro_, ctx, profundidad)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - _Ilegible y cualquier falla de lectura
        return "no_soportado", [], ["msg_ilegible"]
    finally:
        ole.close()


def convertir_msg(datos: bytes, contexto: Contexto) -> Conversion:
    ilegible = Conversion(estado="no_soportado", tramos=[], avisos=["msg_ilegible"],
                          paginas=None, hojas=None)  # fmt: skip
    registro_ = contexto._registro or registro._CONVERSORES
    convertir_ole = registro_.get("ole", legado.convertir_ole)
    ole = _abrir(datos)
    if ole is None:  # contenedor roto: solo un `.msg` declarado se da por ilegible
        return ilegible if contexto.extension == ".msg" else convertir_ole(datos, contexto)
    try:
        es_correo = ole.exists(_PROPIEDADES)
    except Exception:  # noqa: BLE001
        es_correo = True
    if not es_correo:
        ole.close()
        # OLE con la cadena pero sin ser un correo (un .doc, .xls...): camino ole normal, fuera
        # del try de abajo para que una falla de ole no se disfrace de `msg_ilegible`.
        return convertir_ole(datos, contexto)
    try:
        try:
            limites_meta = replace(
                contexto.limites, archivo_bytes=min(contexto.limites.archivo_bytes, 1 << 20)
            )
            lector_meta = _Lector(ole, [], limites_meta, {}, _CABECERA_RAIZ)
            crudos: dict[str, str] = {}
            asunto = lector_meta.texto(0x0037)
            if asunto:
                crudos["titulo"] = asunto
            fecha = lector_meta.fecha()
            if fecha:
                crudos["creado"] = fecha
            remitente = lector_meta.texto(0x5D01) or lector_meta.texto(0x0C1A)
            if remitente:
                crudos["remitente"] = remitente
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001 - los metadatos son opcionales
            crudos = {}
        ctx = eml._nuevo_ctx(contexto)
        estado, tramos, avisos = _mensaje(
            ole, [], _CABECERA_RAIZ, contexto.limites, registro_, ctx, 1
        )
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - _Ilegible y cualquier falla de lectura
        return ilegible
    finally:
        ole.close()
    if ctx["omitidos"]:
        avisos.append(f"adjuntos_omitidos:{ctx['omitidos']}")
    if ctx["anidacion"]:
        avisos.append("anidacion")
    return Conversion(estado=estado, tramos=tramos, avisos=avisos, paginas=None, hojas=None, metadatos=crudos)


registrar("msg", convertir_msg)
