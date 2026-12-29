"""OCR de paginas de PDF con OCRmyPDF y Tesseract (binarios del sistema, detectados al ejecutar).

Se llaman por subprocess con lista de argumentos (sin shell). Trabaja sobre una copia en un
directorio temporal: el original nunca se modifica. No registra ni devuelve stdout/stderr de las
herramientas (se descartan) ni texto del documento.

Si el proceso actual ya es lider de su grupo (el hijo aislado lo es), ocrmypdf corre dentro de ese
grupo y el padre mata el grupo entero al vencer; si no, ocrmypdf recibe su propio grupo y aqui se
mata completo.

PDF con contrasena de apertura: se descifra en memoria (pypdfium2, FPDF_REMOVE_SECURITY) y solo la
copia descifrada, escrita 0600 en un directorio 0700, llega a OCRmyPDF. La contrasena nunca sale de
este modulo: ni argv, ni entorno, ni archivos, ni logs. Si el padre pasa `trabajo` (directorio
privado que el borra aunque el hijo muera a SIGKILL), las copias van ahi; ademas se borran al
terminar.
"""

from __future__ import annotations

import functools
import io
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Sequence
from contextvars import ContextVar
from pathlib import Path

from docintake import doctor
from docintake.aislamiento import _TASKKILL

IDIOMAS = "spa+eng"
_TOPE_CONSULTA = ContextVar("_TOPE_CONSULTA", default=15.0)


class _ConsultaInconclusa(Exception):
    """El sondeo acotado fallo y no debe quedar en cache."""


def _disponible_en(segundos: float) -> bool | None:
    # Acotar el primer sondeo sin cambiar la clave de cache que reutiliza ocr_pdf.
    token = _TOPE_CONSULTA.set(min(15.0, segundos))
    try:
        return ocr_disponible()
    except _ConsultaInconclusa:
        return None
    finally:
        _TOPE_CONSULTA.reset(token)


@functools.lru_cache(maxsize=8)
def _idiomas(ruta_path: str, tessdata_prefix: str | None = None) -> frozenset[str] | None:
    """Idiomas de Tesseract para ese PATH y ese TESSDATA_PREFIX (una sola consulta por proceso y
    combinacion: si el instalador cambia TESSDATA_PREFIX, se vuelve a consultar), o None si no se
    pueden listar."""
    tope = _TOPE_CONSULTA.get()
    idiomas = doctor._listar_idiomas(tope)
    if idiomas is None and tope < 15:
        raise _ConsultaInconclusa
    return idiomas


@functools.lru_cache(maxsize=8)
def _sin_ghostscript(ruta_path: str) -> bool:
    """True si ocrmypdf (>= 17) esta en `ruta_path` y no necesita Ghostscript, o False si no se
    puede confirmar. Se consulta la version de ocrmypdf aparte de _binario."""
    ruta = shutil.which("ocrmypdf")
    if ruta is None:
        return False
    tope = _TOPE_CONSULTA.get()
    salida = doctor._ejecutar([ruta, "--version"], tope)
    if salida is None:
        if tope < 15:
            raise _ConsultaInconclusa
        return False
    return doctor._version_sin_ghostscript(salida)


def _consultar() -> frozenset[str] | None:
    if shutil.which("ocrmypdf") is None or shutil.which("tesseract") is None:
        return None
    if doctor._ghostscript() is None and not _sin_ghostscript(os.environ.get("PATH", "")):
        return None
    idiomas = _idiomas(os.environ.get("PATH", ""), os.environ.get("TESSDATA_PREFIX"))
    # Sin cache: es mirar dos archivos, y el instalador puede copiarlos con el proceso vivo.
    if idiomas is not None and doctor._falta_configs(idiomas) is not None:
        return None
    return idiomas


def ocr_disponible() -> bool:
    """`ocrmypdf` y `tesseract` en el PATH actual, Ghostscript presente (buscado como en
    `diagnosticar_ocr`), `tesseract --list-langs` incluye spa y eng y la carpeta tessdata en uso
    tiene `configs/hocr` y `configs/txt` (los usa OCRmyPDF). Pensada tambien para
    comprobaciones de salud del servicio. `osd` es opcional: sin el, el OCR corre sin enderezar
    paginas. Ghostscript solo hace falta con ocrmypdf anterior a la 17. Para saber que falta y
    como instalarlo: `diagnosticar_ocr()`."""
    idiomas = _consultar()
    return idiomas is not None and {"spa", "eng"} <= idiomas


def _matar(proc: subprocess.Popen, grupo_propio: bool) -> None:
    try:
        if grupo_propio:
            os.killpg(proc.pid, signal.SIGKILL)
        elif os.name == "nt":  # sin grupos POSIX: taskkill /T baja tambien a los nietos
            subprocess.run(
                [_TASKKILL, "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
            )  # fmt: skip
            proc.kill()
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


def _descifrar(datos: bytes, contrasena: str) -> bytes | None:
    """PDF sin cifrado, en memoria. None si no se puede (contrasena mala o PDF roto)."""
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(datos, password=contrasena or None)
        try:
            salida = io.BytesIO()
            doc.save(salida, flags=pdfium.raw.FPDF_REMOVE_SECURITY)
            return salida.getvalue()
        finally:
            doc.close()
    except Exception:  # noqa: BLE001 - sin detalle del documento ni de la contrasena
        return None


def _escribir_privado(ruta: Path, datos: bytes) -> None:
    fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(datos)


def ocr_pdf(
    datos: bytes,
    paginas: Sequence[int],
    *,
    segundos: float,
    contrasena: str | None = None,
    trabajo: str | None = None,
) -> dict[int, str] | str:
    """Texto por pagina (1-indexada) o un codigo de falla: ocr_no_disponible | tiempo | ocr_fallido.

    `contrasena` (no None) = el PDF esta cifrado: se descifra en memoria antes de escribir nada.
    `trabajo`: directorio privado donde crear el temporal (por defecto, el temporal del sistema)."""
    paginas = sorted(set(paginas))
    if not paginas:
        return {}
    if not ocr_disponible():
        return "ocr_no_disponible"
    if segundos <= 0:
        return "tiempo"
    posix = hasattr(os, "killpg") and hasattr(os, "getpgrp")
    # Dentro del hijo aislado (lider de su grupo) no se crea otra sesion: el padre mata el grupo.
    grupo_propio = posix and os.getpgrp() != os.getpid()
    if contrasena is not None:
        datos = _descifrar(datos, contrasena)  # type: ignore[assignment]
        if datos is None:
            return "ocr_fallido"
    with tempfile.TemporaryDirectory(prefix="docintake-ocr-", dir=trabajo) as tmp:
        os.chmod(tmp, 0o700)
        # ocrmypdf, tesseract y ghostscript crean sus intermedios (origin.pdf, PNG, hOCR) en TMPDIR
        # y, muertos a SIGKILL, no los limpian: su TMPDIR es este directorio privado, que borra
        # el padre aunque todo muera.
        env = {**os.environ, "OMP_THREAD_LIMIT": "1", "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp}
        entrada, salida = Path(tmp) / "entrada.pdf", Path(tmp) / "salida.pdf"
        _escribir_privado(entrada, datos)
        # --rotate-pages: endereza paginas escaneadas de lado (usa el idioma osd de Tesseract;
        # sin osd se omite en vez de fallar).
        # --invalidate-digital-signatures: OCRmyPDF se niega a tocar un PDF firmado; solo
        # procesamos una copia privada, asi que la firma de esa copia no importa.
        # --force-ocr: las paginas enviadas no tienen texto real (a lo sumo un numero de pagina);
        # --skip-text se las saltaria por tener "algo" de texto.
        rotar = ["--rotate-pages"] if "osd" in (_consultar() or ()) else []
        args = [
            shutil.which("ocrmypdf") or "ocrmypdf", "--force-ocr", *rotar,
            "--invalidate-digital-signatures",
            "--jobs", "1", "-l", IDIOMAS,
            "--pages", ",".join(map(str, paginas)), "--output-type", "pdf",
            str(entrada), str(salida),
        ]  # fmt: skip
        try:
            proc = subprocess.Popen(
                args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=grupo_propio,
            )  # fmt: skip
        except OSError:
            return "ocr_fallido"
        try:
            codigo = proc.wait(timeout=segundos)
        except subprocess.TimeoutExpired:
            _matar(proc, grupo_propio)
            return "tiempo"
        except BaseException:
            _matar(proc, grupo_propio)
            raise
        if grupo_propio:
            _matar(proc, True)  # sin tesseract huerfanos tras un exito o un fallo
        if codigo != 0 or not salida.exists():
            return "ocr_fallido"
        try:
            import pdfplumber

            textos: dict[int, str] = {}
            with pdfplumber.open(salida) as pdf:
                for n in paginas:
                    pag = pdf.pages[n - 1]
                    textos[n] = (pag.extract_text() or "").strip()
                    pag.close()
            return textos
        except Exception:  # noqa: BLE001 - nunca se propaga texto del documento
            return "ocr_fallido"
