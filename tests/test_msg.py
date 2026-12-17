import struct
from datetime import datetime, timezone
from email.message import EmailMessage

import pytest
from ole_sintetico import crear_ole

from docintake import Limites, convertir

_EPOCA = datetime(1601, 1, 1, tzinfo=timezone.utc)


def lzfu_mela(rtf: bytes) -> bytes:
    """RTF en la forma sin comprimir (`MELA`) con su cabecera de 16 bytes."""
    return struct.pack("<II4sI", len(rtf) + 12, len(rtf), b"MELA", 0) + rtf


def _filetime(dt: datetime) -> bytes:
    return struct.pack("<Q", int((dt - _EPOCA).total_seconds()) * 10_000_000)


def _unicode(texto: str) -> bytes:
    return texto.encode("utf-16-le") + b"\x00\x00"


def _entradas_msg(
    asunto, *, cuerpo=None, html=None, rtf=None, adjuntos=(), incrustado=None,
    clase="IPM.Note", remitente=None, para=None, fecha=None, cabecera=32, codepage=None,
    cuerpo_ansi=None,
):  # fmt: skip
    """Entradas (ruta relativa -> bytes) de un mensaje; sirve de raiz y de mensaje incrustado."""
    e: dict[str, bytes] = {}
    props: list[tuple[int, int, bytes]] = []  # (id, tipo, valor de 8 bytes)

    def cadena(id_, texto):
        e[f"__substg1.0_{id_:04X}001F"] = _unicode(texto)
        props.append((id_, 0x1F, struct.pack("<I", len(texto) * 2 + 2) + b"\x00" * 4))

    cadena(0x001A, clase)
    cadena(0x0037, asunto)
    if remitente:
        cadena(0x0C1A, remitente)
    if para:
        cadena(0x0E04, para)
    if cuerpo is not None:
        cadena(0x1000, cuerpo)
    if cuerpo_ansi is not None:
        e["__substg1.0_1000001E"] = cuerpo_ansi
    if html is not None:
        e["__substg1.0_10130102"] = html.encode("utf-8")
    if rtf is not None:
        e["__substg1.0_10090102"] = rtf
    if codepage is not None:
        props.append((0x3FFD, 3, struct.pack("<I", codepage) + b"\x00" * 4))
    if fecha is not None:
        props.append((0x0039, 0x40, _filetime(fecha)))
    cuerpo_props = b"".join(struct.pack("<II", (i << 16) | t, 6) + v for i, t, v in props)
    e["__properties_version1.0"] = b"\x00" * cabecera + cuerpo_props
    for n, (nombre, datos) in enumerate(adjuntos):
        base = f"__attach_version1.0_#{n:08X}"
        e[f"{base}/__substg1.0_3701" + "0102"] = datos
        e[f"{base}/__substg1.0_3707001F"] = _unicode(nombre)
        e[f"{base}/__properties_version1.0"] = b"\x00" * 8
    if incrustado is not None:
        base = f"__attach_version1.0_#{len(adjuntos):08X}"
        for ruta, datos in _entradas_msg(cabecera=24, **incrustado).items():
            e[f"{base}/__substg1.0_3701000D/{ruta}"] = datos
        e[f"{base}/__substg1.0_3707001F"] = _unicode("interno.msg")
        e[f"{base}/__properties_version1.0"] = b"\x00" * 8
    return e


def _msg(asunto, **kw) -> bytes:
    return crear_ole(_entradas_msg(asunto, **kw))


def test_msg_encabezados_y_cuerpo():
    r = convertir(_msg("Cotización", cuerpo="Adjunto oferta"), "c.msg")
    assert r.estado == "ok" and r.procedencia.tipo == "msg"
    assert "**Asunto:** Cotización" in r.markdown and "Adjunto oferta" in r.markdown
    assert r.bloques[0].ref == "seccion:cuerpo"
    assert "extension_no_coincide" not in r.avisos


def test_msg_de_para_y_fecha():
    r = convertir(
        _msg("s", cuerpo="x", remitente="Ana", para="Bob",
             fecha=datetime(2026, 10, 30, 10, 0, tzinfo=timezone.utc)),
        "c.msg",
    )  # fmt: skip
    assert "**De:** Ana" in r.markdown and "**Para:** Bob" in r.markdown
    assert "**Fecha:** Fri, 30 Oct 2026 10:00:00 +0000" in r.markdown


def test_msg_cuerpo_html_y_rtf():
    assert "Hola" in convertir(_msg("s", html="<p>Hola</p>"), "c.msg").markdown
    assert "Hola" in convertir(_msg("s", rtf=lzfu_mela(rb"{\rtf1 Hola}")), "c.msg").markdown


def test_msg_rtf_comprimido_de_verdad():
    comprimido = bytes.fromhex(
        "2d0000002b0000004c5a4675f1c5c7a7" "03000a00726370673132354232"
        "0af32068656c0900206277" "05b06c647d0a800fa0"
    )
    assert "hello world" in convertir(_msg("s", rtf=comprimido), "c.msg").markdown


def test_msg_cuerpo_ansi_con_codepage():
    r = convertir(_msg("s", cuerpo_ansi="canción".encode("cp1252"), codepage=1252), "c.msg")
    assert "canción" in r.markdown


def test_msg_rtf_roto_es_parcial():
    r = convertir(_msg("s", rtf=b"basura"), "c.msg")
    assert r.estado == "parcial" and "cuerpo_no_extraido" in r.avisos


def test_msg_rtf_declara_tamano_enorme_no_revienta():
    rtf = struct.pack("<II4sI", 0, 0xFFFFFFFF, b"LZFu", 0) + bytes([0xFF]) + b"\x00\x0f" * 8
    r = convertir(_msg("s", rtf=rtf * 1), "c.msg")
    assert r.estado in ("parcial", "ok")


def test_msg_adjuntos_como_eml():
    r = convertir(_msg("s", cuerpo="x", adjuntos=[("a.csv", b"a,b\n1,2\n")]), "c.msg")
    assert any(b.ref == "adjunto:1/a.csv" for b in r.bloques)
    assert any(b.ref.startswith("adjunto:1/a.csv#") for b in r.bloques)


def test_msg_tope_de_adjuntos():
    adj = [(f"a{i}.csv", b"a,b\n1,2\n") for i in range(5)]
    r = convertir(_msg("s", cuerpo="x", adjuntos=adj), "c.msg", limites=Limites(adjuntos=2))
    assert r.estado == "parcial" and "adjuntos_omitidos:3" in r.avisos


def test_msg_incrustado_se_convierte():
    interno = dict(asunto="interno", cuerpo="hola desde dentro")
    r = convertir(_msg("s", cuerpo="x", incrustado=interno), "c.msg")
    assert r.estado == "ok"
    assert any(b.ref == "adjunto:1/interno.msg#seccion:cuerpo" for b in r.bloques)
    assert "hola desde dentro" in r.markdown


def test_msg_incrustado_cuenta_anidacion():
    interno = dict(asunto="interno", cuerpo="hola")
    r = convertir(_msg("s", cuerpo="x", incrustado=interno), "c.msg", limites=Limites(anidacion=1))
    assert "anidacion" in r.avisos


def test_msg_cifrado_solo_encabezados():
    r = convertir(_msg("s", cuerpo="secreto", clase="IPM.Note.SMIME"), "c.msg")
    assert r.estado == "parcial" and "cifrado" in r.avisos and "secreto" not in r.markdown


def test_ole_con_la_cadena_pero_sin_msg_cae_a_ole(monkeypatch):  # Review Focus 4
    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")  # sin abrir el LibreOffice real de la maquina
    datos = crear_ole({"WordDocument": "__substg1.0_".encode("utf-16-le") + b"\x00" * 600})
    r = convertir(datos, "a.doc")
    assert r.procedencia.tipo == "msg" and "msg_ilegible" not in r.avisos
    assert "extension_no_coincide" not in r.avisos
    assert r.estado == "no_soportado" and r.avisos[-1] == "requiere_libreoffice"


def test_msg_ilegible():
    r = convertir(crear_ole({"__properties_version1.0": b"\x00" * 8}), "c.msg")
    assert r.estado == "no_soportado" and "msg_ilegible" in r.avisos


def test_msg_ilegible_si_el_contenedor_esta_roto():
    datos = bytearray(_msg("s", cuerpo="x"))
    datos[76:80] = struct.pack("<I", 0x7FFFFF)  # la unica FAT queda fuera del archivo
    r = convertir(bytes(datos), "c.msg")
    assert r.estado == "no_soportado" and "msg_ilegible" in r.avisos


def test_msg_con_extension_ole_no_da_aviso_de_extension():
    r = convertir(crear_ole({"x": b"a"}), "c.msg")
    assert r.procedencia.tipo == "ole" and "extension_no_coincide" not in r.avisos


def test_msg_adjunto_a_un_eml():
    m = EmailMessage()
    m["Subject"] = "reenvio"
    m.set_content("ver adjunto")
    m.add_attachment(_msg("original", cuerpo="texto original"), maintype="application",
                     subtype="octet-stream", filename="o.msg")  # fmt: skip
    r = convertir(m.as_bytes(), "c.eml")
    assert any(b.ref == "adjunto:1/o.msg#seccion:cuerpo" for b in r.bloques)
    assert "texto original" in r.markdown


def test_msg_adjunto_msg_respeta_la_anidacion():
    m = EmailMessage()
    m["Subject"] = "reenvio"
    m.set_content("ver adjunto")
    m.add_attachment(_msg("original", cuerpo="texto original"), maintype="application",
                     subtype="octet-stream", filename="o.msg")  # fmt: skip
    r = convertir(m.as_bytes(), "c.eml", limites=Limites(anidacion=1))
    assert "anidacion" in r.avisos and "texto original" not in r.markdown


@pytest.mark.parametrize("n", [0, 1, 7])
def test_msg_nunca_lanza_con_propiedades_truncadas(n):
    e = _entradas_msg("s", cuerpo="x")
    e["__properties_version1.0"] = b"\x00" * n
    r = convertir(crear_ole(e), "c.msg")
    assert r.estado in ("no_soportado", "ok", "parcial")


def test_caida_a_ole_no_se_disfraza_de_msg_ilegible(monkeypatch):
    """Si el conversor ole falla con un OLE que solo trae la cadena, la excepcion sigue su camino
    (el nucleo la vuelve una falla generica); no se convierte en `msg_ilegible`."""
    from docintake.formatos import msg
    from docintake.registro import Contexto

    def falla(datos, contexto):
        raise RuntimeError("falla de ole")

    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    datos = crear_ole({"WordDocument": "__substg1.0_".encode("utf-16-le") + b"\x00" * 600})
    with pytest.raises(RuntimeError, match="falla de ole"):
        msg.convertir_msg(datos, Contexto(Limites(), extension=".doc", _registro={"ole": falla}))


@pytest.mark.parametrize("roto", [True, False])
def test_msg_respeta_ole(monkeypatch, roto):
    from docintake.formatos import msg
    from docintake.registro import Contexto, Conversion

    monkeypatch.setenv("DOCINTAKE_SOFFICE", "")
    esperado = Conversion("ok", [])
    ctx = Contexto(Limites(), extension=".doc", _registro={"ole": lambda d, c: esperado})
    datos = crear_ole({"WordDocument": "__substg1.0_".encode("utf-16-le")})
    assert msg.convertir_msg(datos[:20] if roto else datos, ctx) is esperado
