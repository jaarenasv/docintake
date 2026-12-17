from docintake import convertir


def test_txt_sale_tal_cual():
    r = convertir("línea uno\nlínea dos\n".encode(), "notas.txt")
    assert r.estado == "ok" and r.procedencia.tipo == "texto" and "línea dos" in r.markdown


def test_md_sigue_siendo_markdown():
    r = convertir(b"# Titulo\n\n- a\n", "leeme.md")
    assert r.procedencia.tipo == "texto" and "# Titulo" in r.markdown and "```" not in r.markdown


def test_json_en_bloque_de_codigo():
    r = convertir(b"[1,2,3]\n[4,5,6]\n", "datos.json")  # parece CSV: la extension manda
    assert r.procedencia.tipo == "json" and "```json\n[1,2,3]" in r.markdown


def test_json_sin_extension_por_primer_caracter():
    assert convertir(b'  {"a": 1}', "x").procedencia.tipo == "json"


def test_xml_por_cabecera():
    r = convertir(b'<?xml version="1.0"?><a>1</a>', "x")
    assert r.procedencia.tipo == "xml" and "```xml" in r.markdown


def test_cerco_mas_largo_que_el_contenido():
    r = convertir(b'{"md": "```"}', "a.json")
    assert "````json" in r.markdown


def test_otra_extension_de_texto_no_se_convierte():
    assert convertir(b"clave: valor\n", "conf.yaml").estado == "no_soportado"


def test_texto_cp1252():
    assert "año" in convertir("año".encode("cp1252"), "a.txt").markdown


def test_texto_vacio_es_no_soportado_sin_texto():
    r = convertir(b"  \n\n", "vacio.txt")
    assert r.estado == "no_soportado" and "sin_texto" in r.avisos
