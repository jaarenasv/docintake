# Changelog

## 0.4.2 - 2026-12-29

### Added

- GeoTIFF and BigTIFF: the metadata comes out as a table in a `geotiff` block (size, bands, data
  type, compression, coordinate system, unit, pixel size, extent, no-data value and GDAL metadata).
  The extent is given in the file's own coordinate system, without reprojecting.
  - With a single band of more than 8 bits (up to 40 million pixels) it adds the minimum, maximum
    and mean; if they cannot be computed, the warning is `raster_sin_estadisticas`.
  - Images of 8 bits or less also go through OCR. If OCR is missing or fails, the result is
    `parcial` with the metadata.
  - A GeoTIFF larger than `archivo_bytes`, given as a `Path` or inside a folder, returns only its
    metadata (`parcial`, warning `geotiff_solo_metadatos`) instead of `archivo_grande`.
- `numpy` is now a direct dependency (it was already installed through `markitdown`).

### Fixed

- A scanned PDF that already has a text layer no longer loses that text when OCR is missing or
  fails: it comes out as `parcial` with the text and `paginas_sin_texto`, instead of `requiere_ocr`
  with empty Markdown.
- PDF text whose font has no Unicode mapping (it came out as `(cid:N)`) is recovered with OCR.
  Pages with 20 or more of these characters go through OCR in batches, worst first, while there is
  time; the OCR text replaces the original only if it has more readable characters. Pages that
  still have any are listed in `texto_ilegible:[...]`, and the document is `parcial` if one of them
  has 20 or more. If time runs out, the warning is `ocr_incompleto`.
- Ghostscript is no longer required with ocrmypdf 17.0.0 or later, which rasterizes with pypdfium2.
  In that case `doctor` shows it as `[optional]` and its absence does not change the exit code. It
  is still required with earlier versions.
- On Windows, `doctor` says when Tesseract is installed but not in `PATH`, and which folder to add.

## 0.4.1 - 2026-12-25

### Added

- The MCP tools `convertir_carpeta` and `convertir_comprimido` report progress with MCP progress
  notifications (how many files out of how many, without names) when the client requests it. If
  sending one fails, progress is turned off for the rest of that call and the conversion goes on.

### Fixed

- Ctrl+C in the MCP server exits with code 130 and no traceback, also with stdin open. In the
  middle of a call, it first terminates the isolated child process (and its own children) of the
  conversion that the server process is running, then deletes the temporary work folders that the
  server process created. The conversion workers of `convertir_carpeta` ignore Ctrl+C while the
  server runs, so the signal no longer breaks the pool and marks files as failed by mistake; the
  server terminates them before exiting. What a worker started on its own (its isolated child,
  ocrmypdf, LibreOffice, 7-Zip) is not terminated.
- The missing optional dependency warning only appears when what is missing is the `mcp` package
  itself; another import error propagates.
- In the MCP server, library warnings no longer go through `logging`'s last-resort handler.
- A write failure when extracting from a compressed archive (disk full, no permission, read-only,
  quota) is reported as `sin_espacio_temporal` instead of as a corrupt archive. This applies to
  zip, tar, gzip and bzip2, to copying volumes of a split archive, to creating the extraction and
  temporary folders, and to the temporary copy of a 7z or rar before calling 7-Zip; not to what
  7-Zip itself writes when extracting, which comes out as `comprimido_corrupto` or
  `volumen_faltante`.
- A tar cut inside a header, or with garbage before the end marker, is rejected as
  `comprimido_corrupto`.
- A tar.gz or tar.bz2 is no longer decompressed a third time to check the end marker.
- RTF text no longer includes the binary data of `\binN` or of `\pict` images, and scanning large
  files is much faster.
- Nested ODT notes come out in order.
- The table size cap of ODT, ODS and ODP counts what is actually output (separator row and escaped
  `|`), without splitting rows.
- CLI progress no longer cancels the run if stderr fails.

### Changed

- `sin_espacio_temporal` now also covers writing what was extracted. This applies to zip, tar,
  gzip and bzip2, to copying volumes of a split archive, to creating the extraction and temporary
  folders, and to the temporary copy of a 7z or rar before calling 7-Zip; not to what 7-Zip itself
  writes when extracting, which comes out as `comprimido_corrupto` or `volumen_faltante`.
- ODT, ODS and ODP rows cut by the table size cap are reported as `filas_truncadas`, not as
  `columnas_truncadas`.
- When an ODT yields no text, `convertir_odt` returns the table cap warnings
  (`filas_truncadas:tabla`, `columnas_truncadas:tabla`) after `sin_texto`. Before, it returned
  only `sin_texto`.
- MCP tool descriptions are now in English.
- The development dependency `ruff` is pinned to `==0.15.20`.

## 0.4.0 - 2026-12-25

### Added

- MCP server (`python -m docintake mcp`, over stdio) with its four tools (`convertir`,
  `convertir_carpeta`, `convertir_comprimido`, `doctor`) and the optional `mcp` extra:
  `pip install "docintake[mcp]"`. Markdown longer than 200 000 characters is cut and gets the new
  warning `respuesta_truncada`.
- Plain text (`.txt`, `.md`, `.log` and extensionless text, type `texto`), JSON and XML (types
  `json` and `xml`, in a fenced code block).
- RTF (type `rtf`) to plain text, with `striprtf`.
- OpenDocument: `.odt`, `.ods` and `.odp` (types `odt`, `ods`, `odp`), with `defusedxml`. New
  warnings `xml_invalido` and `sin_content_xml`.
- Outlook `.msg` (type `msg`), converted like `.eml` (headers, body, attachments, embedded
  messages), with `olefile`. New warnings `msg_ilegible` and `cuerpo_no_extraido`; an S/MIME
  message gives only the headers (`parcial` + `cifrado`). A `.msg` attached to an `.eml` is
  converted as a message.
- `.tar`, `.tar.gz`/`.tgz` and `.tar.bz2`/`.tbz2` archives, and a `.gz` or `.bz2` holding a single
  file, expanded like zip with the same safety rules and limits.
- `convertir_carpeta` groups `.7z.NNN` and `.partN.rar` volumes in the same folder and extracts
  them with 7-Zip. Parts 2 and up carry `volumen_de_comprimido` with the status of the whole set;
  a missing part gives `volumen_faltante`, and more parts than `comprimido_archivos` give
  `demasiados_volumenes`. Split ZIP (`.zip.001`, `.z01`) is not supported yet.
- New dependencies: `olefile` (BSD), `striprtf` (BSD-3-Clause) and `defusedxml` (PSF).
- Document metadata in three modes (`ninguno`, `basicos` by default and `completos`) via
  `metadatos=` or `--metadatos`. Only `completos` includes author, last author, company, sender
  and DOCX comment authors.
- Embedded image OCR with `Limites(imagenes_ocr=50)` (0 disables it), `ocr_imagenes:[...]` and
  automatic folder retries after `ocr_imagenes_incompleto`.
- PDF heading detection from bookmarks or font sizes, with `titulos_no_disponibles` if font
  measurement fails.
- DOCX headers, footers, notes and comments. Tracked changes appear as accepted with
  `cambios_sin_aceptar`. Skipped auxiliary parts give `parte_ilegible`.
- `trocear(fuente, *, max_caracteres=2000, solape=200)` and `Trozo`: chunking for RAG with
  provenance, also as `python -m docintake trocear`. `progreso=` in `convertir_carpeta` and
  `convertir_comprimido`, and CLI progress that `--silencioso` hides.

### Changed (output)

- PPTX and ODP emit `[imagen]` in Markdown for unread images. PPTX also reports
  `imagenes_no_extraidas:<n>`.
- All `--json` output is ASCII (`\uXXXX`), valid in any console encoding.
- DOCX numbers footnotes [1], [2], ... and endnotes [i], [ii], ... independently.
  Unreadable DOCX files return `no_soportado` with `docx_ilegible`.
- ODT places comments under `Comentarios:` without dates. Only `completos` includes authors.
- DOCX now splits the body at level 1 and 2 headings into `seccion:<n>` blocks instead of a
  single `seccion:1`, with separate `encabezado` and `pie` blocks when present.
- PDF headings gain Markdown `#` prefixes within the existing `pagina:<n>` blocks.
- DOCX, PPTX, ODT, ODP and HTML now include text read from embedded images.
- `procedencia` and each manifest entry gain `metadatos`. The manifest also stores the mode
  under `metadatos` at the top level. Changing modes forces reconversion.
- Regenerate stored references and chunks after upgrading.

### Changed

- Content detection now takes precedence over converters registered by extension for
  `.odt`, `.ods`, `.odp`, `.rtf`, `.tar`, `.gz`, `.bz2`, `.tgz`, `.tbz2` and `.msg`.
  To replace a built-in document converter, use `registrar("<built-in type>", fn, reemplazar=True)`
  (for example, `"rtf"`). Archives bypass the converter registry.
- A `.doc` or `.xls` containing an Outlook item marker now reports `msg` instead of `ole` in
  `procedencia.tipo` and `detectar_tipo`. These documents still go through LibreOffice by default.
- New attachment types in `.eml` files, including `.txt`, `.odt`, `.msg`, `.rtf` and `.json`,
  are now converted instead of returning `adjunto_no_soportado`.
- A `.json` file whose contents resemble CSV is now detected as `json` instead of `csv`.

- `.txt` and extensionless text are no longer `no_soportado` (or `desconocido` in `detectar_tipo`):
  they are type `texto`.
- `.odt`, `.ods` and `.odp` are no longer expanded as zip archives; they are converted.
- `convertir()` now reports `comprimido_por_volumenes` for 7z data named `.7z.001`.
- The new built-in types (`texto`, `json`, `xml`, `rtf`, `odt`, `ods`, `odp`, `msg`, `tar`, `gz`,
  `bz2`) are taken: `registrar` with one of those names now raises `ValueError` unless
  `reemplazar=True`, and then without custom extensions or signature.

## 0.3.1 - 2026-12-16

### Fixed

- `convertir_carpeta` and `convertir_comprimido` retry a `rechazado` entry when the `limites` differ
  from the previous run, also for entries inside an expanded archive. Before, a file rejected by a
  cap stayed rejected after raising the cap, as long as it did not change.
- Converters added with `registrar` now apply to `.eml` attachments, by signature and by the
  attachment's extension, like a standalone file. The extension also reaches the converter's
  `Contexto`, so a `.doc`, `.xls` or `.ppt` attachment now goes through LibreOffice like a standalone
  file (before: `ole_no_reconocido`), each in its own working folder. An attachment without a
  filename behaves as before.
- If the system temporary folder is `origen` or inside it, `convertir_carpeta` extracts archives
  and creates its working folders in a new `destino/.docintake-tmp-*` folder (removed at the end),
  not in `origen`. External programs (LibreOffice, 7-Zip) still follow `TMP`/`TEMP`. The folder
  walk also skips the temporary folders of the run.

### Changed

- `DOCINTAKE_7Z` and `DOCINTAKE_SOFFICE` need an absolute path. A relative value is ignored, as if
  the program were not installed (`requiere_7zip` / `requiere_libreoffice`), and `doctor` says why.
  Empty still turns the program off.
- The manifest has a new key, `limites`, with the `Limites` of the run.
- Documented: `.epub`, `.jar` and other zip files without a converter of their own are expanded like
  any `.zip`; a converter registered by extension takes priority.

## 0.3.0 - 2026-12-11

### Added

- Archives: `.zip`, `.rar` and `.7z`. `convertir_comprimido(origen, destino, *, limites=None,
  procesos=2, reciclar_cada=50)` expands an archive into a private temporary folder and converts its
  contents like `convertir_carpeta`, with the internal paths as manifest keys. `convertir_carpeta`
  expands the archives it finds (`bases.zip/anexos/a.pdf`); the archive entry itself comes out
  `ok` + `comprimido_expandido`. Archives inside archives are expanded up to `anidacion` levels;
  beyond that, `rechazado` + `anidacion`. A re-run does not extract an unchanged archive again.
  `python -m docintake convertir bases.zip --salida out` uses `convertir_comprimido`.
- `.zip` is read with `zipfile`; `.rar` and `.7z` need 7-Zip (`DOCINTAKE_7Z`; on Windows `NanaZipC`
  or `7-Zip\7z.exe` in Program Files; then `7zz` or `7z` in the absolute folders of `PATH`, never the
  current folder). Extraction runs in the isolated child, never asks for a password, validates the
  whole listing first (absolute paths, drive letters, `..`, `:`, control characters, trailing dot or
  space, links, devices, declared size) and checks the disk again afterwards.
- New `Limites` fields, which can only be lowered: `comprimido_entrada_bytes` (500 MiB, the archive
  itself), `comprimido_bytes` (2 GiB, total decompressed) and `comprimido_archivos` (5 000 entries).
- New warnings: `es_comprimido`, `comprimido_expandido`, `requiere_7zip`, `cifrado`,
  `ruta_insegura`, `enlace_en_comprimido`, `comprimido_demasiado_grande`, `demasiados_archivos`,
  `comprimido_corrupto`, `comprimido_por_volumenes`, `nombre_duplicado` and `no_extraido`.
- Custom converters, public and stable from this version: `registrar(tipo, fn, *, extensiones=(),
  firma=None, reemplazar=False)`, with `Conversion` and `Contexto` exported. `fn(datos, contexto)`
  must be a module-level function and runs in the isolated child with the same caps as the internal
  converters. New types can be detected by extension or by a byte signature. Registering an existing
  type raises `ValueError` unless `reemplazar=True`.
- `diagnosticar()` and `python -m docintake doctor` also report LibreOffice and 7-Zip, with the
  command to install them. They do not change the exit code of `doctor`, which still depends only on
  the OCR components.

### Changed

- `convertir` on an archive returns `no_soportado` + `es_comprimido` instead of treating it as an
  unknown file.
- Converters receive `(datos, contexto)` and return a `Conversion` (before, a tuple). This only
  affects code that used the internal registry.
- `requiere_7zip` is retried by `convertir_carpeta`, like `requiere_libreoffice`.

### Fixed

- A converter registered in the script that calls `convertir_carpeta` did not reach its worker
  processes (`spawn`); it does now, also from inside the `if __name__ == "__main__":` guard.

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
