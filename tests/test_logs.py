import logging

import conversores_prueba as cp
from docintake import convertir, registro


def test_logs_sin_contenido(caplog, monkeypatch):
    monkeypatch.setitem(registro._CONVERSORES, "csv", cp.texto_como_tramo)
    nombre = "cotizacion-cliente-largo.csv"
    with caplog.at_level(logging.DEBUG, logger="docintake"):
        r = convertir(b"a,b\nSECRETO-XYZ,2\n", nombre)
    assert r.estado == "ok"
    assert caplog.records
    for rec in caplog.records:
        assert rec.name == "docintake"
    texto = caplog.text
    assert "SECRETO-XYZ" not in texto
    assert nombre not in texto
    assert r.procedencia.sha256[:12] in texto


def test_nombre_con_salto_no_forja_linea(caplog, monkeypatch):
    monkeypatch.setitem(registro._CONVERSORES, "csv", cp.texto_como_tramo)
    with caplog.at_level(logging.DEBUG, logger="docintake"):
        convertir(b"a,b\n1,2\n", "ab\nERROR falso.csv")
    for rec in caplog.records:
        assert "\n" not in rec.getMessage() and "\r" not in rec.getMessage()


def test_log_de_avisos_sin_sufijo_con_nombre_de_hoja(caplog):
    import io

    import openpyxl

    from docintake import Limites

    wb = openpyxl.Workbook()
    wb.active.title = "SECRETO-HOJA"
    for i in range(30):
        wb.active.append([i])
    buf = io.BytesIO()
    wb.save(buf)
    with caplog.at_level(logging.DEBUG, logger="docintake"):
        r = convertir(buf.getvalue(), "a.xlsx", limites=Limites(filas_hoja=5))
    assert "filas_truncadas:SECRETO-HOJA" in r.avisos
    assert "filas_truncadas" in caplog.text
    assert "SECRETO-HOJA" not in caplog.text
