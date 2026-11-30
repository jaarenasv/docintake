# Changelog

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
