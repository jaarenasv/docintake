#!/usr/bin/env bash
# Comprueba que el arbol no contiene rutas locales, correos ni etiquetas de revision interna.
# Sale con 0 si esta limpio, con 1 si encuentra algo y con 2 ante un error de uso.
#
# Pasada generica (siempre; la usa la CI): patrones sensibles a mayusculas, impresos con su linea.
#
# Pasada privada (opcional): REVISAR_FUGA_TERMINOS nombra un archivo, fuera del repositorio, con un
# patron ERE por linea (sin distinguir mayusculas; se ignoran las lineas vacias y las que empiezan
# con #). De sus coincidencias solo se imprime archivo:linea, nunca el texto encontrado.
#   REVISAR_FUGA_ESTRICTO=1   sin lista de terminos es un fallo (exit 1), no un aviso.
#   REVISAR_FUGA_HISTORIAL=1  revisa tambien el historial de git (autores, mensajes y diffs de
#                             todas las referencias); solo informa cuantas lineas coinciden.
set -u
export LC_ALL=C

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2

EXCLUIR=(
    --exclude-dir=.git --exclude-dir=.venv --exclude-dir=dist
    --exclude-dir=.superpowers --exclude-dir=__pycache__
    --exclude-dir=.pytest_cache --exclude-dir=.ruff_cache
)

# Raices de unidad que no son del sistema, perfiles de usuario en los tres sistemas y etiquetas de
# revision interna. Sensible a mayusculas: `id:\n` no es una ruta.
RUTAS='(^|[^A-Za-z0-9_])[D-Z]:\\|[A-Za-z]:\\Users\\|/home/[a-z][a-z0-9_-]*/|/Users/[A-Za-z][A-Za-z0-9_-]*/|\(R[0-9]{2}\)'
CORREO='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
# Correos permitidos: noreply y los dominios de ejemplo de las fixtures.
PERMITIDO='@(([A-Za-z0-9-]+\.)*noreply\.[A-Za-z0-9.-]+|example\.(com|org|net)|ejemplo\.cl|x\.cl|[A-Za-z0-9.-]+\.(invalid|test|example))$'

fallo=0

if coincidencias=$(grep -rnIE "$RUTAS" . "${EXCLUIR[@]}" --exclude=revisar_fuga.sh); then
    echo "Rutas locales o etiquetas internas:" >&2
    echo "$coincidencias"
    fallo=1
fi

correos=$(grep -rnoIE "$CORREO" . "${EXCLUIR[@]}" | grep -vE "$PERMITIDO")
if [ -n "$correos" ]; then
    echo "Correos que no son noreply ni de ejemplo:" >&2
    echo "$correos"
    fallo=1
fi

lista="${REVISAR_FUGA_TERMINOS:-}"
if [ -z "$lista" ]; then
    if [ "${REVISAR_FUGA_ESTRICTO:-}" = "1" ]; then
        echo "REVISAR_FUGA_ESTRICTO=1 y REVISAR_FUGA_TERMINOS no esta definida." >&2
        exit 1
    fi
    echo "Sin lista de terminos privados (REVISAR_FUGA_TERMINOS): solo la pasada generica."
elif [ ! -r "$lista" ]; then
    echo "No se puede leer la lista de terminos privados." >&2
    exit 2
else
    patrones=$(mktemp) || exit 2
    trap 'rm -f "$patrones"' EXIT
    # Sin CR ni lineas vacias: una linea vacia en grep -f coincide con todo.
    tr -d '\r' < "$lista" | grep -vE '^[[:space:]]*(#|$)' > "$patrones"
    if [ ! -s "$patrones" ]; then
        echo "La lista de terminos privados esta vacia." >&2
        exit 2
    fi
    if ubicaciones=$(grep -rnIiE -f "$patrones" . "${EXCLUIR[@]}" | cut -d: -f1,2) \
        && [ -n "$ubicaciones" ]; then
        echo "Terminos privados encontrados (no se muestra el texto):" >&2
        while IFS= read -r u; do echo "termino privado en $u"; done <<< "$ubicaciones"
        fallo=1
    fi
    nombres=$(find . \( -name .git -o -name .venv -o -name dist -o -name .superpowers \
        -o -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune -o -print \
        | grep -ciE -f "$patrones")
    if [ "$nombres" != "0" ]; then
        echo "Terminos privados en $nombres nombres de archivo o directorio." >&2
        fallo=1
    fi
    if [ "${REVISAR_FUGA_HISTORIAL:-}" = "1" ]; then
        if ! git rev-parse --git-dir > /dev/null 2>&1; then
            echo "REVISAR_FUGA_HISTORIAL=1 fuera de un repositorio git." >&2
            exit 2
        fi
        n=$(git log -p --all --format='%an %ae %cn %ce%n%B' | grep -ciE -f "$patrones")
        if [ "$n" != "0" ]; then
            echo "Terminos privados en el historial de git: $n lineas." >&2
            fallo=1
        else
            echo "Historial de git sin terminos privados."
        fi
    fi
fi

if [ "$fallo" -ne 0 ]; then
    exit 1
fi
echo "Sin referencias prohibidas."
exit 0
