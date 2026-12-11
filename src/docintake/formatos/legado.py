"""Formatos antiguos de Office (`.doc`, `.xls`, `.ppt`, contenedor OLE) a traves de LibreOffice.

LibreOffice es opcional: sin el, el archivo sale `no_soportado` con el aviso `requiere_libreoffice`.
Con el, se convierte sin ventana al formato nuevo (docx, xlsx o pptx) dentro de la carpeta privada de
trabajo y despues pasa por el conversor de ese formato. Corre dentro del hijo aislado: el tope de
tiempo del archivo tambien corta a LibreOffice.

`DOCINTAKE_SOFFICE` elige el ejecutable; vacia, desactiva LibreOffice.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from docintake.registro import Conversion, registrar
from docintake.tipos import Limites

DESTINO = {".doc": "docx", ".xls": "xlsx", ".ppt": "pptx"}


def buscar_soffice() -> str | None:
    elegido = os.environ.get("DOCINTAKE_SOFFICE")
    if elegido is not None:
        return elegido or None
    for nombre in ("soffice", "libreoffice"):
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    if os.name == "nt":
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            raiz = os.environ.get(var)
            if raiz:
                ruta = os.path.join(raiz, "LibreOffice", "program", "soffice.exe")
                if os.path.isfile(ruta):
                    return ruta
    return None


def convertir_ole(datos: bytes, limites: Limites, opciones: dict) -> Conversion:
    extension = opciones.get("extension", "")
    destino = DESTINO.get(extension)
    if destino is None:
        return ("no_soportado", [], ["ole_no_reconocido"], None, None)
    soffice = buscar_soffice()
    if soffice is None:
        return ("no_soportado", [], ["requiere_libreoffice"], None, None)
    trabajo = Path(opciones["trabajo"])
    # Nunca el nombre del usuario en la linea de comandos: un nombre fijo evita espacios, tildes y
    # nombres que empiezan con '-'.
    entrada = trabajo / f"entrada{extension}"
    entrada.write_bytes(datos)
    # Quien corta a tiempo es el padre, matando el arbol entero (hijo, LibreOffice y sus procesos). Si
    # este timeout venciera antes, en Windows mataria solo el primer proceso y dejaria huerfanos al
    # resto: por eso es solo una red de seguridad, con margen.
    restante = max(1.0, opciones["fin"] - time.monotonic()) + 60
    subprocess.run(
        [soffice, "--headless", "--norestore", "--nologo",
         f"-env:UserInstallation={(trabajo / 'perfil').as_uri()}",  # perfil propio: no choca con uno abierto
         "--convert-to", destino, "--outdir", str(trabajo), str(entrada)],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=restante, check=False,
    )  # fmt: skip
    salida = trabajo / f"entrada.{destino}"
    if not salida.is_file():
        return ("no_soportado", [], ["conversion_fallida"], None, None)
    conversor = opciones["registro"].get(destino)
    if conversor is None:
        return ("no_soportado", [], ["conversion_fallida"], None, None)
    estado, tramos, avisos, paginas, hojas = conversor(salida.read_bytes(), limites, opciones)
    return (estado, tramos, ["convertido_con_libreoffice", *avisos], paginas, hojas)


registrar("ole", convertir_ole)
