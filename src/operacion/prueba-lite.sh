#!/usr/bin/env bash
# Prueba lite de Gestión de Docencia: SQLite local, sin Docker ni MySQL,
# con las personas ficticias de personas-pruebas.json.
#
# Uso desde la raíz del proyecto:
#   src/operacion/prueba-lite.sh             prepara el entorno y arranca en 127.0.0.1:8000
#   src/operacion/prueba-lite.sh --reiniciar borra la base SQLite antes de preparar
#
# Variables opcionales: PYTHON (intérprete base, por defecto python3) y PUERTO.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$RAIZ"

PYTHON="${PYTHON:-python3}"
PUERTO="${PUERTO:-127.0.0.1:8000}"
VENV="$RAIZ/.venv"
BASE="$RAIZ/private/desarrollo.sqlite3"
MANAGE="$RAIZ/src/manage.py"
PERSONAS="$RAIZ/src/operacion/personas-pruebas.json"

if [[ "${1:-}" == "--reiniciar" ]]; then
  rm -f "$BASE"
  echo "Base SQLite eliminada: $BASE"
fi

# El arranque de settings.py no crea la carpeta private/, y SQLite no la crea sola.
mkdir -p "$RAIZ/private"

if [[ ! -x "$VENV/bin/python" ]]; then
  "$PYTHON" -m venv "$VENV"
fi
# Solo Django y Argon2: mysqlclient se omite porque necesita cabeceras de MySQL y no lo usa SQLite.
"$VENV/bin/python" -m pip install -q "Django>=5.2.8,<5.3" "argon2-cffi>=23.1,<26"

"$VENV/bin/python" "$MANAGE" migrate --noinput
"$VENV/bin/python" "$MANAGE" cargar_personas "$PERSONAS" --solo-inicial

export DLSIIS_BASE_URL="${DLSIIS_BASE_URL:-http://127.0.0.1:${PUERTO##*:}}"
echo "Base: $BASE"
if [[ -z "${DLSIIS_MAIL_URL:-}" ]]; then
  echo "Capturas de correo local: $RAIZ/private/correo-previa/capturas/"
fi
echo "Servidor: http://$PUERTO  (Ctrl+C para detener)"
exec "$VENV/bin/python" "$MANAGE" runserver "$PUERTO"
