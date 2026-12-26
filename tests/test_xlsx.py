import datetime
import io
import zipfile

import openpyxl

from docintake import Limites, convertir


def _libro(*hojas) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nombre, filas in hojas:
        ws = wb.create_sheet(nombre)
        for f in filas:
            ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_varias_hojas():
    datos = _libro(
        ("Precios", [["Item", "Valor"], ["Cemento", 100], ["Fierro", 250]]),
        ("Resumen", [["Total"], [350]]),
    )
    r = convertir(datos, "a.xlsx")
    assert r.estado == "ok", r.avisos
    assert r.procedencia.hojas == ("Precios", "Resumen")
    assert [b.ref for b in r.bloques] == ["hoja:Precios", "hoja:Resumen"]
    assert "| Item | Valor |" in r.markdown and "| Cemento | 100 |" in r.markdown
    assert "| 350 |" in r.markdown


def test_xlsx_tope_filas():
    datos = _libro(("Precios", [["N", "V"]] + [[i, i * 2] for i in range(1, 30)]))
    r = convertir(datos, "a.xlsx", limites=Limites(filas_hoja=10))
    assert r.estado == "parcial"
    assert "filas_truncadas:Precios" in r.avisos
    filas = [ln for ln in r.markdown.splitlines() if ln.startswith("| ") and "---" not in ln]
    assert len(filas) == 1 + 10  # encabezado + 10 filas de datos
    assert "| 10 | 20 |" in r.markdown and "| 11 | 22 |" not in r.markdown


def test_xlsx_en_el_tope_exacto_no_trunca():
    datos = _libro(("P", [["N"]] + [[i] for i in range(10)]))
    r = convertir(datos, "a.xlsx", limites=Limites(filas_hoja=10))
    assert r.estado == "ok" and not r.avisos


def test_xlsx_formula_sin_valor():
    datos = _libro(("Precios", [["A", "B"], [1, 2], ["=A2+B2", 5]]))
    r = convertir(datos, "a.xlsx")
    assert "formulas_sin_valor:Precios" in r.avisos
    assert r.estado == "parcial"  # falta contenido: ok garantiza el documento completo
    assert "=A2+B2" not in r.markdown


def test_xlsx_formula_con_valor_cacheado_es_ok():
    # Un libro guardado por Excel trae <v> junto a <f>; se simula editando el XML.
    base = _libro(("Precios", [["A"], ["=1+1"]]))
    ent, sal = io.BytesIO(base), io.BytesIO()
    with zipfile.ZipFile(ent) as zi, zipfile.ZipFile(sal, "w") as zo:
        for i in zi.infolist():
            b = zi.read(i.filename)
            if i.filename == "xl/worksheets/sheet1.xml":
                b = b.replace(b"<f>1+1</f><v></v>", b"<f>1+1</f><v>2</v>").replace(
                    b"<f>1+1</f><v />", b"<f>1+1</f><v>2</v>"
                )
                assert b"<v>2</v>" in b
            zo.writestr(i, b)
    r = convertir(sal.getvalue(), "a.xlsx")
    assert r.estado == "ok", r.avisos
    assert "| 2 |" in r.markdown


def test_xlsx_fechas_iso():
    datos = _libro(
        ("F", [["Fecha", "Hora"],
               [datetime.date(2026, 10, 30), datetime.datetime(2026, 1, 2, 13, 5, 0)],
               [datetime.datetime(2026, 3, 4), None]])
    )
    r = convertir(datos, "a.xlsx")
    assert "| 2026-10-30 | 2026-01-02 13:05:00 |" in r.markdown
    assert "| 2026-03-04 |  |" in r.markdown


def test_xlsx_celdas_combinadas_valor_en_primera():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "M"
    ws.append(["A", "B", "C"])
    ws["A2"] = "titulo"
    ws.merge_cells("A2:C2")
    buf = io.BytesIO()
    wb.save(buf)
    r = convertir(buf.getvalue(), "a.xlsx")
    assert r.estado == "ok"
    assert "| titulo |  |  |" in r.markdown


def test_xlsx_escapa_barras_y_saltos():
    datos = _libro(("S", [["a|b", "c"], ["x\ny", "z"]]))
    r = convertir(datos, "a.xlsx")
    assert "| a\\|b | c |" in r.markdown and "| x y | z |" in r.markdown


def test_xlsx_nombre_de_hoja_raro():
    # Excel prohibe ':' en nombres de hoja; '-->' si es valido y no debe cerrar el marcador.
    datos = _libro(("a-->b", [["x"], [1]]))
    r = convertir(datos, "a.xlsx")
    assert r.procedencia.hojas == ("a-->b",)
    assert r.bloques[0].ref == "hoja:a-->b"
    assert r.markdown.split("\n", 1)[0].count("-->") == 1


def test_xlsx_vacio_no_sale_ok():
    r = convertir(_libro(("Vacia", [])), "a.xlsx")
    assert r.estado == "no_soportado" and r.markdown == ""
    assert "sin_texto" in r.avisos


def test_xlsx_hoja_vacia_junto_a_otra_con_datos():
    r = convertir(_libro(("Vacia", []), ("D", [["x"], [1]])), "a.xlsx")
    assert r.estado == "ok"
    assert r.procedencia.hojas == ("Vacia", "D")
    assert [b.ref for b in r.bloques] == ["hoja:D"]


def test_xlsx_zip_grande_rechazado():
    datos = _libro(("P", [["x"], [1]]))
    r = convertir(datos, "a.xlsx", limites=Limites(zip_bytes=500))
    assert r.estado == "rechazado" and "zip_grande" in r.avisos


def test_xlsx_truncado_no_soportado():
    datos = _libro(("P", [["x"], [1]]))
    r = convertir(datos[: len(datos) // 2], "a.xlsx")
    assert r.estado in ("no_soportado", "rechazado")


def test_xlsx_fila_vacia_tras_el_tope_no_oculta_truncamiento():
    filas = [["N"]] + [[i] for i in range(10)] + [[None], ["PERDIDO"]]
    r = convertir(_libro(("P", filas)), "a.xlsx", limites=Limites(filas_hoja=10))
    assert r.estado == "parcial" and "filas_truncadas:P" in r.avisos
    assert "PERDIDO" not in r.markdown


def test_xlsx_formula_sin_valor_tras_el_tope_cuenta_como_contenido():
    filas = [["N"]] + [[i] for i in range(10)] + [[None], ["=1+1"]]
    r = convertir(_libro(("P", filas)), "a.xlsx", limites=Limites(filas_hoja=10))
    assert "filas_truncadas:P" in r.avisos


def _con_dimension(datos: bytes, nueva: str) -> bytes:
    import re

    ent, sal = io.BytesIO(datos), io.BytesIO()
    with zipfile.ZipFile(ent) as zi, zipfile.ZipFile(sal, "w") as zo:
        for i in zi.infolist():
            b = zi.read(i.filename)
            if i.filename == "xl/worksheets/sheet1.xml":
                b, n = re.subn(rb'<dimension ref="[^"]*"', f'<dimension ref="{nueva}"'.encode(), b)
                assert n == 1
            zo.writestr(i, b)
    return sal.getvalue()


def test_xlsx_dimension_declarada_menor_no_pierde_contenido():
    datos = _con_dimension(_libro(("P", [["a", "b"]] + [[i, i] for i in range(4)])), "A1:A2")
    r = convertir(datos, "a.xlsx")
    assert r.estado == "ok", r.avisos
    assert "| 3 | 3 |" in r.markdown and "| b |" in r.markdown


def test_xlsx_dimension_declarada_enorme_no_rechaza():
    datos = _con_dimension(_libro(("P", [["a"], [1]])), "A1:XFD1048576")
    r = convertir(datos, "a.xlsx")
    assert r.estado == "ok", r.avisos
    assert "| 1 |" in r.markdown


def test_xlsx_tope_de_columnas():
    datos = _libro(("P", [list(range(1001)), list(range(1001))]))
    r = convertir(datos, "a.xlsx")
    assert r.estado == "parcial" and "columnas_truncadas:P" in r.avisos
    assert "| 999 |" in r.markdown and "1000 " not in r.markdown


def test_chartsheet_se_omite_con_aviso():
    import io

    import openpyxl
    from docintake import convertir
    from openpyxl.chart import BarChart, Reference

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Datos"
    for fila in (("Item", "Cant"), ("Cemento", 10), ("Fierro", 25)):
        ws.append(fila)
    graf = BarChart()
    graf.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    cs = wb.create_chartsheet("Grafico")
    cs.add_chart(graf)
    buf = io.BytesIO()
    wb.save(buf)
    r = convertir(buf.getvalue(), "a.xlsx")
    assert r.estado == "parcial", r.avisos
    assert "contenido_no_extraido:Grafico" in r.avisos
    assert "Cemento" in r.markdown
    assert [b.ref for b in r.bloques] == ["hoja:Datos"]
