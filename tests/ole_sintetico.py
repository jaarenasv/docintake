"""Generador de contenedores OLE (CFB v3, sectores de 512 bytes) para las pruebas.

`crear_ole({"a": b"..", "s/b": b".."})` escribe un archivo que `olefile` lee: las claves con `/`
crean storages. Los streams de menos de 4096 bytes van al mini stream, como en un archivo real.
"""

from __future__ import annotations

import struct

_SECTOR = 512
_MINI = 64
_CORTE = 4096
_FIN = 0xFFFFFFFE
_LIBRE = 0xFFFFFFFF
_FAT = 0xFFFFFFFD
_NINGUNO = 0xFFFFFFFF


class _Nodo:
    def __init__(self, nombre: str, tipo: int, datos: bytes = b"") -> None:
        self.nombre, self.tipo, self.datos = nombre, tipo, datos
        self.hijos: dict[str, _Nodo] = {}
        self.sid = 0
        self.izq = self.der = self.hijo = _NINGUNO
        self.inicio, self.tam = _FIN, 0


def _arbol(entradas: dict[str, bytes]) -> _Nodo:
    raiz = _Nodo("Root Entry", 5)
    for ruta, datos in entradas.items():
        partes = ruta.split("/")
        nodo = raiz
        for p in partes[:-1]:
            nodo = nodo.hijos.setdefault(p, _Nodo(p, 1))
        nodo.hijos[partes[-1]] = _Nodo(partes[-1], 2, datos)
    return raiz


def _numerar(raiz: _Nodo) -> list[_Nodo]:
    lista = [raiz]

    def balanceado(hijos: list[_Nodo]) -> int:
        if not hijos:
            return _NINGUNO
        m = len(hijos) // 2
        nodo = hijos[m]
        nodo.izq = balanceado(hijos[:m])
        nodo.der = balanceado(hijos[m + 1 :])
        return nodo.sid

    def recorrer(nodo: _Nodo) -> None:
        hijos = sorted(nodo.hijos.values(), key=lambda h: (len(h.nombre), h.nombre.upper()))
        for h in hijos:
            h.sid = len(lista)
            lista.append(h)
        nodo.hijo = balanceado(hijos)
        for h in hijos:
            recorrer(h)

    recorrer(raiz)
    return lista


def _sectores(n_bytes: int, tam: int) -> int:
    return -(-n_bytes // tam)


def _entrada(n: _Nodo) -> bytes:
    nombre = n.nombre.encode("utf-16-le")
    return (
        nombre.ljust(64, b"\x00")
        + struct.pack("<HBBIII", len(nombre) + 2, n.tipo, 1, n.izq, n.der, n.hijo)
        + b"\x00" * 16 + struct.pack("<I", 0) + b"\x00" * 16
        + struct.pack("<IQ", n.inicio, n.tam)
    )


def crear_ole(entradas: dict[str, bytes]) -> bytes:
    nodos = _numerar(_arbol(entradas))
    flujos = [n for n in nodos if n.tipo == 2]
    grandes = [n for n in flujos if len(n.datos) >= _CORTE]
    chicos = [n for n in flujos if 0 < len(n.datos) < _CORTE]

    # Mini stream y su FAT.
    mini = bytearray()
    minifat: list[int] = []
    for n in chicos:
        cuenta = _sectores(len(n.datos), _MINI)
        n.inicio, n.tam = len(minifat), len(n.datos)
        minifat.extend(range(len(minifat) + 1, len(minifat) + cuenta))
        minifat.append(_FIN)
        mini += n.datos.ljust(cuenta * _MINI, b"\x00")
    for n in flujos:
        if not n.datos:
            n.inicio, n.tam = _FIN, 0

    # Reparto de sectores: grandes, mini stream, mini FAT, directorio, FAT.
    contenido: list[tuple[list[int], bytes]] = []
    siguiente = 0

    def reservar(datos: bytes) -> int:
        nonlocal siguiente
        cuenta = max(1, _sectores(len(datos), _SECTOR))
        indices = list(range(siguiente, siguiente + cuenta))
        siguiente += cuenta
        contenido.append((indices, datos))
        return indices[0]

    for n in grandes:
        n.inicio, n.tam = reservar(n.datos), len(n.datos)
    raiz = nodos[0]
    if mini:
        raiz.inicio, raiz.tam = reservar(bytes(mini)), len(mini)
    else:
        raiz.inicio, raiz.tam = _FIN, 0
    mf_datos = b"".join(struct.pack("<I", v) for v in minifat)
    mf_inicio = reservar(mf_datos) if minifat else _FIN
    mf_cuenta = _sectores(len(mf_datos), _SECTOR)
    entradas_dir = [_entrada(n) for n in nodos]
    vacia = (b"\x00" * 64 + struct.pack("<HBBIII", 0, 0, 0, _NINGUNO, _NINGUNO, _NINGUNO)
             + b"\x00" * 56)
    while len(entradas_dir) % 4:
        entradas_dir.append(vacia)
    dir_inicio = reservar(b"".join(entradas_dir))
    n_dir = _sectores(len(entradas_dir) * 128, _SECTOR)

    n_fat = 1
    while n_fat * 128 < siguiente + n_fat:
        n_fat += 1
    if n_fat > 109:
        raise ValueError("contenedor de prueba demasiado grande")
    fat = [_LIBRE] * (n_fat * 128)
    for indices, _ in contenido:
        for a, b in zip(indices, indices[1:]):
            fat[a] = b
        fat[indices[-1]] = _FIN
    fat_ini = siguiente
    for i in range(n_fat):
        fat[fat_ini + i] = _FAT

    cabecera = (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
        + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\x00" * 6
        + struct.pack("<IIIIIIIII", 0, n_fat, dir_inicio, 0, _CORTE, mf_inicio, mf_cuenta, _FIN, 0)
        + b"".join(struct.pack("<I", fat_ini + i) for i in range(n_fat))
        + struct.pack("<I", _LIBRE) * (109 - n_fat)
    )
    assert len(cabecera) == 512
    cuerpo = bytearray()
    for indices, datos in contenido:
        cuerpo += datos.ljust(len(indices) * _SECTOR, b"\x00")
    cuerpo += b"".join(struct.pack("<I", v) for v in fat)
    assert n_dir >= 1
    return bytes(cabecera) + bytes(cuerpo)
