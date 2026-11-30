"""Fixtures sinteticas de PDF (fpdf2): ningun documento real."""

import io


def _png_pequeno() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


VECTOR = "\0vector"  # marca de pagina: solo dibujo vectorial, sin texto ni imagen


def _dibujo_vectorial(pdf) -> None:
    """Un 'plano' sin texto: rejilla de lineas, rectangulos y un poligono."""
    for k in range(10):
        pdf.line(20 + k * 15, 30, 20 + k * 15, 150)
        pdf.line(20, 30 + k * 12, 155, 30 + k * 12)
    pdf.rect(40, 50, 60, 40)
    pdf.polygon([(110, 60), (140, 60), (125, 100)])
    pdf.ellipse(50, 110, 40, 25)


def _pdf_base(paginas: list[str | None], tabla_en: int | None = None):
    """Arma el FPDF: texto por pagina, `None` = solo una imagen, tabla en la pagina `tabla_en`
    (indice desde 0)."""
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    png = _png_pequeno()
    for i, texto in enumerate(paginas):
        pdf.add_page()
        if texto == VECTOR:
            _dibujo_vectorial(pdf)
            continue
        if texto is None:
            pdf.image(io.BytesIO(png), x=20, y=20, w=60)
            continue
        pdf.set_font("Helvetica", size=12)
        if texto:
            pdf.cell(text=texto)
        if tabla_en == i:
            pdf.ln(20)
            with pdf.table() as tabla:
                for fila in (("Item", "Cantidad"), ("Cemento", "10"), ("Fierro", "25")):
                    f = tabla.row()
                    for celda in fila:
                        f.cell(celda)
    return pdf


def pdf_sintetico(paginas: list[str | None], tabla_en: int | None = None) -> bytes:
    """PDF de prueba. `None` = pagina que solo tiene una imagen PNG generada en memoria."""
    return bytes(_pdf_base(paginas, tabla_en).output())


def pdf_con_vectores(paginas: list[str | None]) -> bytes:
    """Como `pdf_sintetico`, pero acepta `VECTOR` (pagina solo con dibujo vectorial) y `""`
    (pagina realmente en blanco)."""
    return bytes(_pdf_base(paginas).output())


def pdf_restringido(texto: str = "contenido restringido") -> bytes:
    """Solo contrasena de propietario: se abre sin clave pero marca permisos."""
    from fpdf.enums import AccessPermission, EncryptionMethod

    pdf = _pdf_base([texto])
    pdf.set_encryption(
        owner_password="propietario-xyz",
        permissions=AccessPermission.PRINT_LOW_RES,
        encryption_method=EncryptionMethod.AES_128,
    )
    return bytes(pdf.output())


def pdf_con_clave(texto: str = "contenido cifrado", clave: str = "clave-secreta-123") -> bytes:
    """Contrasena de apertura: no se abre sin `clave`."""
    from fpdf.enums import AccessPermission, EncryptionMethod

    pdf = _pdf_base([texto])
    pdf.set_encryption(
        owner_password="propietario-xyz",
        user_password=clave,
        permissions=AccessPermission.PRINT_LOW_RES,
        encryption_method=EncryptionMethod.AES_128,
    )
    return bytes(pdf.output())



def _fuente_ocr():
    from PIL import ImageFont

    # Una fuente TrueType real en cada sistema: con la de respaldo de Pillow, Tesseract no detecta la
    # orientacion de una pagina girada (fallaba en macOS).
    for ruta in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ):
        try:
            return ImageFont.truetype(ruta, 48)
        except OSError:
            continue
    return ImageFont.load_default(size=48)


def _png_de_texto(texto: str) -> bytes:
    """Texto negro sobre blanco, grande y limpio: Tesseract lo lee bien."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1600, 400), "white")
    dib = ImageDraw.Draw(img)
    fuente = _fuente_ocr()
    y = 60
    for linea in texto.split("\n"):
        dib.text((60, y), linea, fill="black", font=fuente)
        y += 90
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def pdf_escaneado(textos: list[str], clave: str | None = None) -> bytes:
    """PDF de solo imagenes: cada texto se renderiza a PNG; sin capa de texto. `""` = pagina
    blanca escaneada. Con `clave`, contrasena de apertura (AES-128)."""
    from fpdf import FPDF

    pdf = FPDF()
    for texto in textos:
        pdf.add_page()
        pdf.image(io.BytesIO(_png_de_texto(texto)), x=5, y=20, w=200)
    if clave is not None:
        from fpdf.enums import AccessPermission, EncryptionMethod

        pdf.set_encryption(
            owner_password="propietario-xyz",
            user_password=clave,
            permissions=AccessPermission.PRINT_LOW_RES,
            encryption_method=EncryptionMethod.AES_128,
        )
    return bytes(pdf.output())


def pdf_pagina_escaneada_con_sello(texto: str, sello: str = "Firmado digitalmente por Fulano de Tal") -> bytes:
    """Una pagina cuya imagen cubre toda la hoja (escaneo) y que ademas trae una linea de texto
    real encima (sello de firma): el texto extraido es corto pero la pagina es una imagen."""
    from fpdf import FPDF
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1240, 1754), "white")  # A4 a 150 dpi
    dib = ImageDraw.Draw(img)
    fuente = _fuente_ocr()
    y = 300
    for linea in texto.split("\n"):
        dib.text((80, y), linea, fill="black", font=fuente)
        y += 90
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pdf = FPDF()
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.image(io.BytesIO(buf.getvalue()), x=0, y=0, w=210, h=297)
    pdf.set_font("Helvetica", size=10)
    pdf.set_xy(10, 280)
    pdf.cell(text=sello)
    return bytes(pdf.output())
