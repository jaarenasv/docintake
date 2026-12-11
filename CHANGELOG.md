# Changelog

## 0.2.2 - 2026-12-11

### Added

- `python -m docintake convertir <file|folder> --salida <dir> [--json]`: converts a file to
  `<dir>/<name with extension>.md` or a folder through `convertir_carpeta`, and prints one line per
  file with its status, path and warnings (non-printable characters escaped). Exit code 0 = every
  file `ok` or `parcial`, 1 = some other status, 64 = wrong usage. `--json` prints the `Resultado`
  without the Markdown, or the manifest.
- `.doc`, `.xls` and `.ppt`, and the templates `.dot`, `.xlt`, `.pps` and `.pot` (`ole`), are
  converted through LibreOffice when it is installed (the standard Windows folder, `soffice` or
  `libreoffice` in the absolute folders of `PATH`, or `DOCINTAKE_SOFFICE`; never the current
  folder), inside the isolated child, within the same time cap and with a private profile that
  turns off active OLE content, DDE, links from untrusted documents and macros. New warnings:
  `convertido_con_libreoffice`, `requiere_libreoffice` (LibreOffice not found) and
  `ole_no_reconocido` (another extension).
- README: how to read `parcial` through its warnings.

### Fixed

- A script without the `if __name__ == "__main__":` guard no longer waits the whole time cap per
  file: the child stops with a `RuntimeError` that names the guard (on stderr) and each file comes
  out `rechazado` with the new warning `arranque_fallido` right away.
- The isolated child greets the parent when it starts; with no greeting within 30 s the file comes
  out `rechazado` with `arranque_fallido`.
- `convertir_carpeta` retries files whose earlier result depended on something missing or on the
  environment (`requiere_libreoffice`, `ocr_no_disponible`, `arranque_fallido`,
  `sin_espacio_temporal`) instead of keeping it as final.

## 0.2.1 - 2026-12-02

### Changed

- `doctor` and `ocr_disponible()` also accept the `hocr` and `txt` configs in `tessdata/tessconfigs/`,
  where Tesseract looks when they are not in `tessdata/configs/`.
- `scripts/instalar-ocr.ps1` requires only the `hocr` and `txt` configs, the same ones `doctor`
  checks; `configs/pdf` is copied when the Tesseract install has it.
- CI: the installer workflow also runs on changes to `src/docintake/`; the Windows job without a
  virtual environment lets the script find Python on its own and checks that a second run is
  idempotent.

## 0.2.0 - 2026-11-30

### Added

- `python -m docintake doctor [--json]`: checks the OCR components (`tesseract` with `spa` and `eng`,
  `ocrmypdf`, Ghostscript, optional `osd`) and shows how to install what is missing. Exit code 0 =
  ok, 1 = something required is missing, 2 = only `osd` is missing, 64 = wrong usage. On Windows it
  shows where to download the installer script for the installed version.
- `diagnosticar_ocr()`, `Diagnostico` and `Componente` (exported): the same diagnosis from code. On
  Windows only `gswin64c` counts as Ghostscript (in `PATH` or the newest `%ProgramFiles%\gs\gs*\bin`).
- `scripts/instalar-ocr.sh` (Linux with apt, macOS with Homebrew) and `scripts/instalar-ocr.ps1`
  (Windows: winget for Tesseract, the official Ghostscript 64-bit installer pinned to a version and
  verified with SHA-256 and opened for the user to complete (Ghostscript is not in winget and has no
  silent install since 10.01), `ocrmypdf` with pip, `spa.traineddata` pinned to a
  commit and verified with SHA-256, the `configs` folder and `pdf.ttf` copied next to the languages,
  user `PATH` and `TESSDATA_PREFIX` only). Both are idempotent and end by running `doctor`; they exit
  with 3 when they cannot install or prepare something. They are not part of the wheel.
- CI: the installers are tested on macOS and Windows (weekly and on changes), on Windows also with a
  system Python outside a virtual environment (`pip --user`).

### Changed

- `ocr_disponible()` now also requires Ghostscript: it returns false where `ocrmypdf` and `tesseract`
  were present but Ghostscript was not (before, OCR failed later with `ocr_fallido`).
- `ocr_disponible()` and `doctor` also require `configs/hocr` and `configs/txt` in the tessdata folder
  Tesseract uses (OCRmyPDF runs Tesseract with them; without them every OCR call failed).
- The Tesseract language query is cached per process, `PATH` and `TESSDATA_PREFIX` (before, per
  process and `PATH`).
- README: new "OCR setup" section.

## 0.1.0 - 2026-11-29

First public release.

- `convertir(datos, nombre, *, limites, contrasena)`: PDF, DOCX, XLSX, PPTX, email (`.eml`, with
  attachments), HTML, CSV and images to Markdown with provenance (`sha256`, type detected from the
  content, pages or sheets) and blocks that locate each span in the original. Each conversion runs
  in an isolated child process with a time cap and (on Linux) a memory cap.
- Types `Estado`, `Limites` (caps that can only be lowered), `Procedencia`, `Bloque`, `Tramo` and
  `Resultado` with `to_json`/`from_json`; `detectar_tipo` by content signature.
- PDF with restrictions (`pdf_restringido`) and with an open password (`contrasena`,
  `requiere_contrasena`); defenses against zip bombs and corrupt containers.
- `convertir_carpeta`: idempotent conversion of a tree with `manifiesto.json`. Symbolic links and,
  on Windows, junctions and other name-surrogate reparse points are never followed
  (`enlace_simbolico`).
- `renderizar_paginas` and `RenderFallido`: PNG images of PDF pages.
- Optional OCR with OCRmyPDF and Tesseract (`spa+eng`) for PDF pages without text and for images,
  on a private copy that is always deleted; warnings `ocr`, `ocr_no_disponible`, `ocr_fallido`,
  `ocr_sin_resultado`. Vector-only pages still come out without text.
- `como_dato`: wraps the Markdown in `<documento_no_confiable>` with a fixed sentence and a random
  `frontera` per call, neutralizes the wrapper tags (also when disguised with Unicode) and escapes
  the attributes.
