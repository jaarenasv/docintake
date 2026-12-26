"""Formatos antiguos de Office (`.doc`, `.xls`, `.ppt`, contenedor OLE) a traves de LibreOffice.

LibreOffice es opcional: sin el, el archivo sale `no_soportado` con el aviso `requiere_libreoffice`.
Con el, se convierte sin ventana al formato nuevo (docx, xlsx o pptx) dentro de la carpeta privada
de trabajo y despues pasa por el conversor de ese formato. Corre dentro del hijo aislado: el tope
de tiempo del archivo tambien corta a LibreOffice.

`DOCINTAKE_SOFFICE` elige el ejecutable; vacia, desactiva LibreOffice.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

from docintake.registro import Contexto, Conversion, registrar

DESTINO = {
    ".doc": "docx", ".dot": "docx",
    ".xls": "xlsx", ".xlt": "xlsx",
    ".ppt": "pptx", ".pps": "pptx", ".pot": "pptx",
}  # fmt: skip


def _en_path(nombre: str) -> str | None:
    """Busca `nombre` solo en las carpetas absolutas del PATH. No usa `shutil.which`: en Windows
    mira
    antes el directorio actual, y un `soffice.bat` dejado en una carpeta descargada correria al
    convertir un `.doc`. En Windows solo cuenta un `.exe`."""
    sufijo = ".exe" if os.name == "nt" else ""
    for carpeta in os.environ.get("PATH", "").split(os.pathsep):
        if not carpeta or not os.path.isabs(carpeta):
            continue
        ruta = os.path.join(carpeta, nombre + sufijo)
        if os.path.isfile(ruta) and (os.name == "nt" or os.access(ruta, os.X_OK)):
            return ruta
    return None


def buscar_soffice() -> str | None:
    """`DOCINTAKE_SOFFICE` (vacia: ninguno); en Windows, la carpeta de instalacion estandar; despues
    `soffice` o `libreoffice` en las carpetas absolutas del PATH. Una `DOCINTAKE_SOFFICE` que no es
    ruta absoluta se ignora (como si no hubiera LibreOffice)."""
    elegido = os.environ.get("DOCINTAKE_SOFFICE")
    if elegido is not None:
        return elegido if elegido and os.path.isabs(elegido) else None
    if os.name == "nt":
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            raiz = os.environ.get(var)
            if raiz and os.path.isabs(raiz):
                ruta = os.path.join(raiz, "LibreOffice", "program", "soffice.exe")
                if os.path.isfile(ruta):
                    return ruta
    for nombre in ("soffice", "libreoffice"):
        ruta = _en_path(nombre)
        if ruta:
            return ruta
    return None


# El documento es de un tercero: LibreOffice no debe seguir sus enlaces (red o archivos locales), ni
# activar OLE/DDE, ni correr macros. Claves de org.openoffice.Office.Common/Security/Scripting.
_SEGURIDAD = {
    "DisableActiveContent": "true",  # OLE incrustado activo y DDE
    # enlaces de documentos fuera de las ubicaciones de confianza
    "BlockUntrustedRefererLinks": "true",
    "DisableMacrosExecution": "true",
    "MacroSecurityLevel": "3",  # muy alta
}


def perfil_seguro(perfil: Path) -> None:
    """Siembra el perfil privado de LibreOffice con la configuracion de seguridad antes de
    arrancarlo."""
    usuario = perfil / "user"
    usuario.mkdir(parents=True, exist_ok=True)
    props = "".join(
        f'<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        f'<prop oor:name="{k}" oor:op="fuse"><value>{v}</value></prop></item>\n'
        for k, v in _SEGURIDAD.items()
    )
    (usuario / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        f"{props}</oor:items>\n",
        encoding="utf-8",
    )


def convertir_ole(datos: bytes, contexto: Contexto) -> Conversion:
    extension = contexto.extension
    destino = DESTINO.get(extension)
    if destino is None:
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["ole_no_reconocido"], paginas=None,
            hojas=None)
    soffice = buscar_soffice()
    if soffice is None:
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["requiere_libreoffice"], paginas=None,
            hojas=None)
    trabajo = contexto.trabajo
    if trabajo is None:
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["conversion_fallida"], paginas=None,
            hojas=None)
    # Carpeta propia por llamada: los adjuntos de un mismo correo comparten `contexto.trabajo`, y
    # una salida de la llamada anterior no puede pasar por la de esta.
    try:
        trabajo = Path(tempfile.mkdtemp(prefix="ole-", dir=trabajo))
    except OSError:
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["conversion_fallida"], paginas=None,
            hojas=None)
    # Nunca el nombre del usuario en la linea de comandos: un nombre fijo evita espacios, tildes y
    # nombres que empiezan con '-'.
    entrada = trabajo / f"entrada{extension}"
    entrada.write_bytes(datos)
    perfil_seguro(trabajo / "perfil")
    # Quien corta a tiempo es el padre, matando el arbol entero (hijo, LibreOffice y sus procesos).
    # Si este timeout venciera antes, en Windows mataria solo el primer proceso y dejaria huerfanos
    # al resto: por eso es solo una red de seguridad, con margen.
    restante = max(1.0, contexto._fin - time.monotonic()) + 60
    subprocess.run(
        [soffice, "--headless", "--norestore", "--nologo",
         # perfil propio: no choca con uno abierto
         f"-env:UserInstallation={(trabajo / 'perfil').as_uri()}",
         "--convert-to", destino, "--outdir", str(trabajo), str(entrada)],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=restante, check=False,
    )  # fmt: skip
    salida = trabajo / f"entrada.{destino}"
    if not salida.is_file():
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["conversion_fallida"], paginas=None,
            hojas=None)
    conversor = contexto._registro.get(destino)
    if conversor is None:
        return Conversion(
            estado="no_soportado", tramos=[], avisos=["conversion_fallida"], paginas=None,
            hojas=None)
    resultado = conversor(salida.read_bytes(), contexto)
    avisos = ["convertido_con_libreoffice", *resultado.avisos]
    return Conversion(
        estado=resultado.estado, tramos=resultado.tramos, avisos=avisos,
        paginas=resultado.paginas, hojas=resultado.hojas)


registrar("ole", convertir_ole)
