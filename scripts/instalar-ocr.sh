#!/usr/bin/env bash
# Instala los componentes de OCR de docintake (Tesseract con spa/eng/osd, OCRmyPDF, Ghostscript)
# en Linux (apt) y macOS (Homebrew). Es idempotente: lo ya instalado no se vuelve a instalar.
# Termina ejecutando `python -m docintake doctor` (o con $PYTHON) y sale con su codigo.
# Codigos propios: 3 = sistema no soportado, sin gestor de paquetes, sin permisos o sin un Python
# ($PYTHON, por defecto python3) que importe docintake.
set -euo pipefail

aviso() { printf '%s\n' "$*"; }
fallo() {
  printf 'error: %s\n' "$*" >&2
  exit 3
}

APT_PAQUETES=(tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng tesseract-ocr-osd ocrmypdf)
BREW_FORMULAS=(tesseract tesseract-lang ocrmypdf ghostscript)

instalar_linux() {
  command -v apt-get >/dev/null 2>&1 || fallo "apt-get not found; install manually: ${APT_PAQUETES[*]}"
  command -v dpkg-query >/dev/null 2>&1 || fallo "dpkg-query not found"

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
    aviso "Already installed: ${presentes[*]}"
  fi
  if [ "${#faltan[@]}" -eq 0 ]; then
    aviso "Nothing to install."
    return 0
  fi

  local sudo_cmd=()
  if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || fallo "root or sudo is required to install: ${faltan[*]}"
    sudo_cmd=(sudo)
  fi
  aviso "Installing: ${faltan[*]}"
  "${sudo_cmd[@]}" apt-get update
  "${sudo_cmd[@]}" apt-get install -y "${faltan[@]}"
}

instalar_macos() {
  command -v brew >/dev/null 2>&1 || fallo "Homebrew not found (https://brew.sh); install manually: ${BREW_FORMULAS[*]}"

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
    aviso "Already installed: ${presentes[*]}"
  fi
  if [ "${#faltan[@]}" -eq 0 ]; then
    aviso "Nothing to install."
    return 0
  fi
  aviso "Installing: ${faltan[*]}"
  brew install "${faltan[@]}"
}

py="${PYTHON:-python3}"
# Antes de instalar nada: sin un Python con docintake el doctor final fallaria como si faltara algo.
"$py" -c 'import docintake' >/dev/null 2>&1 ||
  fallo "$py cannot import docintake; install it there first (pip install docintake) or set PYTHON=/path/to/python"

case "$(uname -s)" in
  Linux) instalar_linux ;;
  Darwin) instalar_macos ;;
  *) fallo "unsupported system: $(uname -s). On Windows use scripts\\instalar-ocr.ps1 or see 'python -m docintake doctor'." ;;
esac

codigo=0
"$py" -m docintake doctor || codigo=$?
exit "$codigo"
