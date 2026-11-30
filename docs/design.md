# docintake: technical design

A short description of how the library is built and why. The behavior visible to users is documented
in the [README](../README.md).

## Goals

- Turn untrusted documents (PDF, DOCX, XLSX, PPTX, email, HTML, CSV, images) into Markdown that
  keeps provenance: where each span came from.
- Treat every input as hostile. A broken or malicious file must produce a status, never a crash of
  the host process and never an unbounded use of time, memory or disk.
- No network access, no database, wheels from PyPI only.

## Pipeline

`convertir(datos, nombre, ...)` runs these steps:

1. **Size check.** If the input is a `Path` larger than `Limites.archivo_bytes`, it is rejected with
   a `stat`, before reading it.
2. **Hash and detection.** The SHA-256 is computed and the type is detected from the content (see
   below).
3. **Container checks.** For zip-based formats (DOCX, XLSX, PPTX) a guard inspects the zip
   directory before anything is decompressed, to refuse zip bombs and corrupt containers.
4. **Conversion in an isolated child process.** The converter registered for the detected type runs
   in a child process with a time cap and, on Linux, a memory cap.
5. **Result.** The converter returns spans (`Tramo`) that are joined into the Markdown; each span
   becomes a `Bloque` with character offsets, and everything is wrapped in a `Resultado` with a
   status, warnings and provenance.

## Process isolation

Converters run in a child process started with the `spawn` method, so it does not inherit the
parent's state. The parent waits with a deadline and communicates through a pipe.

- **Time:** when the deadline passes, the parent kills the whole process group on POSIX (the child is
  its own group leader, so grandchildren such as OCR tools die too) or the process tree with
  `taskkill /T` on Windows, and reports `tiempo`.
- **Memory:** on Linux the child lowers its `RLIMIT_AS` to a fixed cap (1.5 GiB by default, never
  above the hard limit). The cap is not applied on other platforms. Exceeding it is reported as
  `memoria`.
- **Crashes:** a child that dies without answering is reported as `hijo_caido`; any other failure is
  reported as `error`. None of these carry document text.
- **Private working directory:** the parent creates a `0700` directory per call. The child writes
  its temporary copies there and the parent removes it afterwards, even when the child could not
  clean up.

## Detection by content

The type is decided from the bytes, never from the extension: magic numbers for PDF and images, the
zip central directory for the Office formats (looking for the characteristic part names), header
lines for email, markup for HTML and a delimiter and column-count heuristic over a bounded sample for
CSV. Detection never raises; anything odd is `desconocido`. If the file name suggests another type,
the conversion goes on with the detected type and adds `extension_no_coincide`.

## Converters and the registry

Each type has a module-level function `(datos, limites, opciones) -> Conversion` registered in
`registro`. Being module-level makes it picklable, so the parent resolves it and the child imports it.
The registry is internal (`docintake.registro`), not part of the public API.
Most Office and HTML formats go through `markitdown` (plugins disabled, input only from bytes, never
a URL); PDF, XLSX, PPTX, email and images have dedicated converters. Embedded images are never
inlined: they appear as `[imagen]` and are counted in a warning.

## Blocks and provenance

Every converter produces a list of `Tramo` (a piece of Markdown plus a reference such as
`pagina:3` or `hoja:Resumen`). The core joins them and computes, for each one, the `[inicio, fin)`
character range in the final Markdown. A consumer can therefore cite "page 3" for any sentence it
uses. `Procedencia` adds the name, SHA-256, detected type, byte size, page count or sheet names and
the library version. When a limit is applied (pages, rows, columns, attachments) the status is
`parcial` and a warning says which part is missing.

## OCR

OCR is optional and relies on system binaries (`ocrmypdf`, `tesseract`), detected at run time and
cached per process and `PATH`. Pages without text (and pages mostly covered by images, such as a
stamped scan) are rendered, sent through OCR and merged back; for images the whole image is read.
OCR works on a private copy that is always deleted; for password-protected PDFs the copy is already
decrypted, and the password never appears in arguments, environment, files or logs. Without the
binaries the conversion still completes, with an `ocr_no_disponible` warning.

## Limits

`Limites` is a frozen dataclass whose defaults are the maximum accepted values. Consumers can lower
a cap but never raise it: a larger value raises `ValueError` at construction. The caps cover input
size, decompressed size, PDF pages, sheet rows, email attachments, email nesting depth and wall-clock
seconds (which include OCR and are shared by an email and its attachments).

## Folders

`convertir_carpeta` walks a tree without following symbolic links and, on Windows, junctions and
other name-surrogate reparse points (they come out as `enlace_simbolico`; cloud placeholders such as
OneDrive files are ordinary files). Every file is checked with `lstat`, opened with `O_NOFOLLOW`
where the platform has it, and the descriptor must be the same file (`st_dev`, `st_ino`) that the
`lstat` saw, so a file swapped for a link in between is rejected also on Windows, where `open`
follows links. Races on the directory components of the path are accepted, on Windows too. It
converts with a process pool and writes `<path>.md` files plus a `manifiesto.json`. Output paths are
sanitized so they always stay inside the destination. A file is skipped when its SHA-256 and the
library version match the manifest.

## Untrusted text

The Markdown is data. `como_dato` wraps it in a `documento_no_confiable` element with a fixed
sentence and a random per-call boundary, neutralizes look-alike tags in the content (after Unicode
normalization, so full-width characters and invisible code points do not help) and escapes the
attributes. It is the only supported way to hand the text to an agent or a model.

## Logging and privacy

Nothing logs document text or full file names. Only metadata is recorded: SHA-256, type, byte size,
page count, duration, status and warning codes. Test fixtures are synthetic; no real document is
part of the repository.
