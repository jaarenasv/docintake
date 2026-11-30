#!/usr/bin/env bash
# Instala los componentes de OCR de docintake (Tesseract con spa/eng/osd, OCRmyPDF, Ghostscript)
# en Linux (apt) y macOS (Homebrew). Es idempotente: lo ya instalado no se vuelve a instalar.
# Termina ejecutando `python -m docintake doctor` (o con $PYTHON) y sale con su codigo.
# Codigos propios: 3 = sistema no soportado, sin gestor de paquetes o sin permisos.
set -euo pipefail

aviso() { printf '%s\n' "$*"; }
fallo() {
  printf 'error: %s\n' "$*" >&2
  exit 3
}

APT_PAQUETES=(tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng tesseract-ocr-osd ocrmypdf)
BREW_FORMULAS=(tesseract tesseract-lang ocrmypdf ghostscript)

instalar_linux() {
  command -v apt-get >/dev/null 2>&1 || fallo "no se encontro apt-get; instale a mano: ${APT_PAQUETES[*]}"
  command -v dpkg-query >/dev/null 2>&1 || fallo "no se encontro dpkg-query"

  local faltan=() presentes=() p estado
  for p in "${APT_PAQUETES[@]}"; do
    estado="$(dpkg-query -W -f='${Status}' "$p" 2>/dev/null || true)"
    if [ "$estado" = "install ok installed" ]; then
      presentes+=("$p")
    else
      faltan+=("$p")
    fi
  done

  if [ "${#presentes[@]}" -gt 0 ]; then
    aviso "Ya instalado: ${presentes[*]}"
  fi
  if [ "${#faltan[@]}" -eq 0 ]; then
    aviso "No hay nada que instalar."
    return 0
  fi

  local sudo_cmd=()
  if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || fallo "hace falta root o sudo para instalar: ${faltan[*]}"
    sudo_cmd=(sudo)
  fi
  aviso "Instalando: ${faltan[*]}"
  "${sudo_cmd[@]}" apt-get update
  "${sudo_cmd[@]}" apt-get install -y "${faltan[@]}"
}

instalar_macos() {
  command -v brew >/dev/null 2>&1 || fallo "no se encontro Homebrew (https://brew.sh); instale a mano: ${BREW_FORMULAS[*]}"

  local instaladas faltan=() presentes=() f
  instaladas="$(brew list --formula)"
  for f in "${BREW_FORMULAS[@]}"; do
    if printf '%s\n' "$instaladas" | grep -qx "$f"; then
      presentes+=("$f")
    else
      faltan+=("$f")
    fi
  done

  if [ "${#presentes[@]}" -gt 0 ]; then
    aviso "Ya instalado: ${presentes[*]}"
  fi
  if [ "${#faltan[@]}" -eq 0 ]; then
    aviso "No hay nada que instalar."
    return 0
  fi
  aviso "Instalando: ${faltan[*]}"
  brew install "${faltan[@]}"
}

case "$(uname -s)" in
  Linux) instalar_linux ;;
  Darwin) instalar_macos ;;
  *) fallo "sistema no soportado: $(uname -s). En Windows use scripts\\instalar-ocr.ps1 o vea 'python -m docintake doctor'." ;;
esac

codigo=0
"${PYTHON:-python3}" -m docintake doctor || codigo=$?
exit "$codigo"
