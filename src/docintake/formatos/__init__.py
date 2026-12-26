"""Conversores por formato. Cada modulo se registra al importarse (ver `registro.registrar`).

Las Tasks 3-8 agregan aqui sus importaciones (pdf, ooxml, xlsx, pptx, eml, html/csv). Con el
contexto `spawn` el hijo importa el modulo del conversor al deserializarlo, asi que no depende
de que el registro del padre exista en el hijo.
"""

from docintake.formatos import (  # noqa: E402,F401
    eml,
    imagen,
    legado,
    lzfu,
    markitdown_,
    msg,
    odf,
    pdf,
    pptx,
    rtf,
    texto,
    xlsx,
)
