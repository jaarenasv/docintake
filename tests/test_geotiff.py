"""GeoTIFF: metadatos geograficos y del raster como Markdown."""

import hashlib
import json
import struct

import pytest

from docintake import Limites, convertir, convertir_carpeta
from docintake.deteccion import detectar_tipo
from ocr_falso import textos as _textos

_TIPOS = {"H": 3, "I": 4, "d": 12, "Q": 16}


def _tiff(ancho, alto, *, bits=8, formato=1, bandas=1, pixeles=None, etiquetas=(), big=False,
          orden="<"):
    """TIFF sin comprimir, de una tira. `etiquetas`: (numero, "H"|"I"|"d"|"a", valor)."""
    datos = pixeles if pixeles is not None else bytes(ancho * alto * bandas * bits // 8)
    fijas = [
        (256, "I", [ancho]), (257, "I", [alto]), (258, "H", [bits] * bandas), (259, "H", [1]),
        (262, "H", [2 if bandas >= 3 else 1]), (273, "I", [0]), (277, "H", [bandas]),
        (278, "I", [alto]), (279, "I", [len(datos)]), (339, "H", [formato] * bandas),
    ]
    todas = sorted([*fijas, *etiquetas])
    cabeza, entrada, hueco = (16, 20, 8) if big else (8, 12, 4)
    ifd = cabeza
    extra = ifd + (8 if big else 2) + entrada * len(todas) + (8 if big else 4)
    codificadas, colas = [], b""
    for numero, tipo, valor in todas:
        if tipo == "a":
            crudo, cuenta, codigo = valor.encode() + b"\0", len(valor.encode()) + 1, 2
        else:
            crudo = struct.pack(f"{orden}{len(valor)}{tipo}", *valor)
            cuenta, codigo = len(valor), _TIPOS[tipo]
        codificadas.append([numero, codigo, cuenta, crudo])
    for e in codificadas:
        if len(e[3]) > hueco:
            pos = extra + len(colas)
            colas += e[3] + b"\0" * (len(e[3]) % 2)
            e[3] = struct.pack(orden + ("Q" if big else "I"), pos)
        e[3] = e[3].ljust(hueco, b"\0")
    inicio = extra + len(colas)
    for e in codificadas:
        if e[0] == 273:
            e[3] = struct.pack(orden + "I", inicio).ljust(hueco, b"\0")
    marca = b"II" if orden == "<" else b"MM"
    if big:
        s = marca + struct.pack(orden + "HHHQ", 43, 8, 0, ifd) + struct.pack(orden + "Q",
                                                                             len(todas))
    else:
        s = marca + struct.pack(orden + "HI", 42, ifd) + struct.pack(orden + "H", len(todas))
    for numero, codigo, cuenta, crudo in codificadas:
        s += struct.pack(orden + ("HHQ" if big else "HHI"), numero, codigo, cuenta) + crudo
    return s + bytes(8 if big else 4) + colas + datos


def _geo(claves, escala=(0.25, 0.25, 0.0), punto=(643366.0, 5587963.0), textos=None):
    cabecera = [1, 1, 0, len(claves)]
    for c in claves:
        cabecera += c
    e = [(33550, "d", list(escala)), (33922, "d", [0, 0, 0, punto[0], punto[1], 0]),
         (34735, "H", cabecera)]
    if textos:
        e.append((34737, "a", textos))
    return e


UTM = [(1024, 0, 1, 1), (1025, 0, 1, 1), (3072, 0, 1, 32718), (3076, 0, 1, 9001)]
WGS_PUNTO = [(1024, 0, 1, 2), (1025, 0, 1, 2), (2048, 0, 1, 4326), (2049, 34737, 7, 0)]


def _tabla(r):
    """{propiedad: valor} de las tablas de dos columnas del Markdown."""
    d = {}
    for linea in r.markdown.splitlines():
        if linea.startswith("| ") and linea.count(" | ") >= 1:
            k, v = linea.strip("| ").split(" | ", 1)
            d[k] = v
    return d


@pytest.fixture
def sin_ocr(tmp_path, monkeypatch):
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setenv("PATH", str(vacio))


def _dem(**kw):
    valores = [100.0, 200.5, -9999.0, 300.0, 400.0, 150.0]
    orden = kw.get("orden", "<")
    etiquetas = _geo(WGS_PUNTO, (0.5, 0.25, 0), (-72.0, -43.0), "WGS 84|") + [(42113, "a", "-9999")]
    return _tiff(3, 2, bits=32, formato=3, pixeles=struct.pack(orden + "6f", *valores),
                 etiquetas=etiquetas, **kw)


@pytest.mark.parametrize("kw", [{}, {"big": True}, {"orden": ">"}, {"big": True, "orden": ">"}])
def test_modelo_de_elevacion(sin_ocr, kw):
    datos = _dem(**kw)
    assert detectar_tipo(datos, ".tif") == "imagen"
    r = convertir(datos, "dem.tif")
    medible = kw != {"big": True, "orden": ">"}  # esa variante no la abre Pillow
    # Sin avisos de OCR: no es una imagen de 8 bits.
    assert r.estado == "ok", r.avisos
    assert r.avisos == (() if medible else ("raster_sin_estadisticas",))
    assert [b.ref for b in r.bloques] == ["geotiff"]
    t = _tabla(r)
    assert t["Tamaño"] == "3 × 2 píxeles"
    assert t["Bandas"] == "1"
    assert t["Tipo de dato"] == "float32"
    assert t["Compresión"] == "ninguna"
    assert t["Sistema de coordenadas"] == "EPSG:4326 (WGS 84)"
    assert t["Tamaño de píxel"] == "0.5 × 0.25"
    assert t["Valor sin datos"] == "-9999"
    # RasterPixelIsPoint: la coordenada es del centro del pixel; la extension va por los bordes.
    assert t["Oeste"] == "-72.25" and t["Este"] == "-70.75"
    assert t["Norte"] == "-42.875" and t["Sur"] == "-43.375"
    if not medible:
        assert "Mínimo" not in t
        return
    assert t["Mínimo"] == "100" and t["Máximo"] == "400"
    assert t["Promedio"] == "230.1"
    assert t["Píxeles sin datos"] == "16.7 %"


def test_ortofoto_sin_ocr_entrega_los_metadatos(sin_ocr):
    r = convertir(_tiff(40, 30, bandas=3, etiquetas=_geo(UTM)), "orto.tif")
    assert r.estado == "parcial" and r.avisos == ("ocr_no_disponible",)
    t = _tabla(r)
    assert t["Sistema de coordenadas"] == "EPSG:32718"
    assert t["Unidad"] == "metro"
    assert t["Oeste"] == "643366" and t["Este"] == "643376"
    assert t["Norte"] == "5587963" and t["Sur"] == "5587955.5"
    assert "Mínimo" not in t


def test_plano_georreferenciado_conserva_el_ocr(falsos, monkeypatch):
    _textos(monkeypatch, p1="texto leido por el ocr del plano historico")
    r = convertir(_tiff(40, 30, bandas=3, etiquetas=_geo(UTM)), "plano.tif")
    assert r.estado == "ok", r.avisos
    assert "ocr:[1]" in r.avisos
    assert [b.ref for b in r.bloques] == ["geotiff", "pagina:1"]
    assert "texto leido por el ocr del plano historico" in r.markdown


def test_ortofoto_sin_texto_es_ok(falsos, monkeypatch):
    _textos(monkeypatch)
    r = convertir(_tiff(40, 30, bandas=3, etiquetas=_geo(UTM)), "orto.tif")
    assert r.estado == "ok" and r.avisos == ("ocr_sin_resultado",)


def test_tiff_normal_no_cambia(sin_ocr):
    r = convertir(_tiff(40, 30, bandas=3), "foto.tif")
    assert r.estado == "requiere_ocr" and r.avisos == ("ocr_no_disponible",)


def test_metadatos_gdal(sin_ocr):
    xml = ('<GDALMetadata>\n <Item name="STATISTICS_MAXIMUM" sample="0">12.5</Item>\n'
           ' <Item name="nota">uno | dos</Item>\n</GDALMetadata>')
    e = _geo(UTM) + [(42112, "a", xml)]
    t = _tabla(convertir(_tiff(4, 4, bits=16, formato=2, etiquetas=e), "a.tif"))
    assert t["STATISTICS_MAXIMUM (banda 1)"] == "12.5"
    assert t["nota"] == r"uno \| dos"
    assert t["Tipo de dato"] == "int16"


@pytest.mark.parametrize("xml", ["<GDALMetadata><Item", '<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'])
def test_metadatos_gdal_malos_se_omiten(sin_ocr, xml):
    e = _geo(UTM) + [(42112, "a", xml)]
    r = convertir(_tiff(4, 4, bits=16, etiquetas=e), "a.tif")
    assert r.estado == "ok" and "EPSG:32718" in r.markdown


def test_sistema_definido_por_el_usuario(sin_ocr):
    claves = [(1024, 0, 1, 1), (1026, 34737, 11, 0), (3072, 0, 1, 32767), (3073, 34737, 11, 0)]
    r = convertir(_tiff(4, 4, bits=16, etiquetas=_geo(claves, textos="Local obra|")), "a.tif")
    assert _tabla(r)["Sistema de coordenadas"] == "Local obra"


def test_sistema_vertical(sin_ocr):
    r = convertir(_tiff(4, 4, bits=16, etiquetas=_geo([*UTM, (4096, 0, 1, 5773)])), "a.tif")
    assert _tabla(r)["Sistema vertical"] == "EPSG:5773"


def test_transformacion_girada(sin_ocr):
    # Matriz de 90 grados: x = 100 + fila, y = 200 + columna.
    m = [0, 1, 0, 100, 1, 0, 0, 200, 0, 0, 0, 0, 0, 0, 0, 1]
    e = [(34264, "d", m), (34735, "H", [1, 1, 0, 1, 3072, 0, 1, 32718])]
    t = _tabla(convertir(_tiff(10, 4, bits=16, etiquetas=e), "a.tif"))
    assert (t["Oeste"], t["Este"], t["Sur"], t["Norte"]) == ("100", "104", "200", "210")


def test_solo_puntos_de_control(sin_ocr):
    puntos = [0, 0, 0, 1, 2, 0, 3, 0, 0, 4, 2, 0, 0, 3, 0, 1, 5, 0]
    e = [(33922, "d", puntos), (34735, "H", [1, 1, 0, 1, 3072, 0, 1, 32718])]
    t = _tabla(convertir(_tiff(4, 4, bits=16, etiquetas=e), "a.tif"))
    assert t["Puntos de control"] == "3" and "Oeste" not in t


def test_directorio_de_claves_truncado_no_falla(sin_ocr):
    e = [(33550, "d", [1, 1, 0]), (33922, "d", [0, 0, 0, 5, 9, 0]),
         (34735, "H", [1, 1, 0, 50, 3072])]
    r = convertir(_tiff(4, 4, bits=16, etiquetas=e), "a.tif")
    assert r.estado == "ok", r.avisos
    t = _tabla(r)
    assert t["Sistema de coordenadas"] == "no declarado" and t["Oeste"] == "5"


def test_raster_que_no_se_puede_medir_avisa(sin_ocr):
    # Complejo de 64 bits: Pillow no lo decodifica; los metadatos salen igual.
    r = convertir(_tiff(2, 2, bits=64, formato=6, etiquetas=_geo(UTM)), "a.tif")
    assert r.estado == "ok" and r.avisos == ("raster_sin_estadisticas",)
    assert _tabla(r)["Tipo de dato"] == "complex64"


def test_todo_sin_datos(sin_ocr):
    e = _geo(UTM) + [(42113, "a", "nan")]
    datos = _tiff(2, 2, bits=32, formato=3, pixeles=struct.pack("<4f", *[float("nan")] * 4),
                  etiquetas=e)
    t = _tabla(convertir(datos, "a.tif"))
    assert t["Píxeles sin datos"] == "100 %" and "Mínimo" not in t


def test_archivo_mayor_que_el_tope_entrega_metadatos(sin_ocr, tmp_path):
    ruta = tmp_path / "grande.tif"
    # Las etiquetas ocupan mas que la cabecera que se lee para decidir el tope.
    xml = "<GDALMetadata>" + '<Item name="nota">largo</Item>' * 100 + "</GDALMetadata>"
    datos = _tiff(400, 300, bandas=3, etiquetas=_geo(UTM) + [(42112, "a", xml)])
    ruta.write_bytes(datos)
    r = convertir(ruta, "otro nombre.tif", limites=Limites(archivo_bytes=10_000))
    assert r.estado == "parcial", r.avisos
    assert r.procedencia.nombre == "otro nombre.tif"
    assert [b.ref for b in r.bloques] == ["geotiff"]
    assert r.markdown.startswith("<!-- docintake: geotiff -->\n| Propiedad | Valor |")
    assert _tabla(r)["nota"] == "largo"
    assert r.avisos == ("geotiff_solo_metadatos",)
    assert _tabla(r)["Sistema de coordenadas"] == "EPSG:32718"
    assert r.procedencia.sha256 == hashlib.sha256(datos).hexdigest()
    assert r.procedencia.tipo == "imagen" and r.procedencia.bytes == len(datos)


def test_tiff_normal_mayor_que_el_tope_sigue_rechazado(sin_ocr, tmp_path):
    ruta = tmp_path / "grande.tif"
    ruta.write_bytes(_tiff(400, 300, bandas=3))
    r = convertir(ruta, ruta.name, limites=Limites(archivo_bytes=10_000))
    assert r.estado == "rechazado" and r.avisos == ("archivo_grande",)
    assert r.procedencia.sha256 == ""


def test_carpeta_con_archivos_mayores_que_el_tope(sin_ocr, tmp_path):
    origen, destino = tmp_path / "o", tmp_path / "d"
    origen.mkdir()
    (origen / "geo.tif").write_bytes(_tiff(400, 300, bandas=3, etiquetas=_geo(UTM)))
    (origen / "foto.tif").write_bytes(_tiff(400, 300, bandas=3))
    for corrida in range(2):
        convertir_carpeta(origen, destino, limites=Limites(archivo_bytes=10_000), procesos=1)
        archivos = json.loads((destino / "manifiesto.json").read_text("utf-8"))["archivos"]
        assert archivos["geo.tif"]["avisos"] == ["geotiff_solo_metadatos"], corrida
        assert archivos["geo.tif"]["estado"] == "parcial"
        assert "EPSG:32718" in (destino / archivos["geo.tif"]["md"]).read_text("utf-8")
        assert archivos["foto.tif"]["avisos"] == ["archivo_grande"]
        assert archivos["foto.tif"]["md"] is None and archivos["foto.tif"]["sha256"] == ""
