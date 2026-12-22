#!/usr/bin/env bash
# Instalación y actualización de las versiones públicas en Ubuntu 24.04.
set -Eeuo pipefail
umask 077

app=/srv/dlsiis/gestion
config=/etc/dlsiis
copias=/var/backups/dlsiis-gestion
marca=/run/dlsiis-gestion-mantenimiento
web=dlsiis-gestion
correo=dlsiis-correo
repositorio=https://github.com/mjimenezganan/gestion-departamentos

estado_servidor() {
  local unidad activo inicio pid inclusiones
  printf '%-20s %-15s %s\n' Servicio Estado 'Al reiniciar'
  for unidad in apache2 mysql "$web" "$correo"; do
    activo=$(systemctl is-active "$unidad.service" 2>/dev/null) || true
    inicio=$(systemctl is-enabled "$unidad.service" 2>/dev/null) || true
    printf '%-20s %-15s %s\n' "$unidad" "${activo:-desconocido}" "${inicio:-desconocido}"
  done
  printf 'active = en marcha · enabled = arranque automático\n\n'

  # ExecStart puede haber cambiado desde el arranque. Solo mostramos los
  # argumentos relevantes del proceso, nunca el entorno ni el contenido del JSON.
  pid=$(systemctl show "$web.service" -p MainPID --value 2>/dev/null) || pid=
  if [[ $pid =~ ^[1-9][0-9]*$ ]] && grep -aqw gunicorn "/proc/$pid/cmdline" 2>/dev/null; then
    printf 'Gunicorn detectado en %s (PID %s).\n' "$web" "$pid"
  else
    printf 'No se pudo identificar Gunicorn en %s.\n' "$web"
  fi
  pid=$(systemctl show "$correo.service" -p MainPID --value 2>/dev/null) || pid=
  if [[ $pid =~ ^[1-9][0-9]*$ ]]; then
    python3 -I - "$pid" <<'PYTHON' || printf 'No se pudo identificar el JSON activo.\n'
import argparse
import os
import sys
from pathlib import Path

proc = Path("/proc") / sys.argv[1]
try:
    args = os.fsdecode((proc / "cmdline").read_bytes()).rstrip("\0").split("\0")
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--capturas")
    opciones, _ = parser.parse_known_args(args)
    ruta = opciones.config
    if ruta is None:
        raise ValueError
    if not ruta.is_absolute():
        ruta = (proc / "cwd").readlink() / ruta
    print(f"JSON del proxy (PID {proc.name})  {str(ruta)!r}")
    if opciones.capturas:
        print("Modo de captura activo. Los mensajes se guardan en disco.")
    else:
        print("Entrega SMTP sin comprobar. Solicita un enlace de acceso.")
except (OSError, ValueError, argparse.ArgumentError):
    print("No se pudo identificar el JSON del proceso de correo.")
PYTHON
  else
    printf 'Proxy sin PID principal disponible. No se conoce un JSON activo.\n'
  fi
  if inclusiones=$(apache2ctl -t -D DUMP_INCLUDES 2>&1); then
    if grep -Fq '/etc/apache2/dlsiis-gestion.inc' <<<"$inclusiones"; then
      printf 'Apache incluye /etc/apache2/dlsiis-gestion.inc\n'
    else
      printf 'Apache sin incluir dlsiis-gestion.inc. Revisa las reglas del VirtualHost.\n'
    fi
  else
    printf 'No se pudieron consultar las inclusiones de Apache.\n'
  fi
}

if [[ ${1:-} == --help ]]; then
  printf 'Uso: sudo bash %s [--estado]\nSin opciones abre el asistente. --estado solo consulta los servicios.\n' "$0"
  exit 0
fi
if [[ ${1:-} == --estado ]]; then
  estado_servidor
  exit 0
fi
if (( EUID != 0 )) || [[ ! -t 0 || ! -t 1 ]]; then
  printf 'Ejecuta sudo bash %s desde una terminal interactiva.\n' "$0" >&2
  exit 1
fi
if ! command -v dialog >/dev/null; then
  read -r -p '¿Instalar dialog para abrir el asistente? [s/N] ' respuesta
  [[ $respuesta == [sS] ]] || exit 0
  apt-get update
  apt-get install -y dialog
fi

ui() { dialog --stdout --backtitle 'Gestión de Departamentos' "$@"; }
campo() {
  local estado=0
  # La salida estándar se captura como respuesta. El cursor va a la terminal.
  tput cnorm >&2 || true
  tput cvvis >&2 || true
  ui --hline 'Tab cambia el foco · Mayús+Tab vuelve · Intro acepta' "$@" || estado=$?
  tput cnorm >&2 || true
  return "$estado"
}
preguntar() { campo --inputbox "$1" 10 74 "${2:-}"; }
secreto() { campo --insecure --passwordbox "$1" 10 74; }
fallar() { printf '%s\n' "$*" >&2; exit 1; }

exec 9>/run/dlsiis-gestion-instalar.lock
flock -n 9 || fallar 'Ya hay un instalador de Gestión de Departamentos en ejecución.'
install -d -m 0700 "$copias"
registro=$(mktemp -d "$copias/operacion-XXXXXXXX")
log="$registro/instalacion.log"
# Directorio privado de esta ejecución, independiente de /tmp y de TMPDIR.
trabajo=$(mktemp -d "$registro/trabajo-XXXXXXXX")
trap 'rm -rf -- "$trabajo"' EXIT
trap 'ui --msgbox "La operación se ha detenido. Consulta $log.\nSi el mantenimiento está activo, vuelve a ejecutar el asistente para continuar." 10 76 || true' ERR
hacer() { "$@" >>"$log" 2>&1; }
fase() { ui --infobox "$1" 5 70; printf '%s\n' "$1" >>"$log"; }

# systemd lee el fichero de entorno sin interpretarlo como un script de shell.
valor_env() {
  systemd-run --quiet --pipe --wait --collect -p "EnvironmentFile=$1" /usr/bin/printenv "$2"
}
django() {
  local terminal="$1"
  shift
  systemd-run "$terminal" --collect --service-type=exec --uid="$web" \
    -p "EnvironmentFile=$config/gestion.env" --working-directory="$app" \
    "$app/.venv/bin/python" src/manage.py "$@"
}
# El comando --crear también puede renovar cuentas en las versiones ya publicadas.
# Comprobar la disponibilidad y crear bajo el mismo bloqueo evita sustituir claves.
crear_cuenta_inicial() {
  django --pipe shell -c '
import sys
from django.core.management import call_command, CommandError
from django.db import transaction
from django.db.models import Q
from personas.models import Persona
from personas.seguridad import bloquear_responsabilidades

correo = sys.stdin.readline().strip().lower()
with transaction.atomic():
    bloquear_responsabilidades()
    if Persona.objects.filter(Q(email__iexact=correo) | Q(username__iexact=correo)).exists():
        raise CommandError("Ese correo ya está en uso. Elige otro identificador.")
    call_command("credencial_local", "--crear", "--", correo)
'
}

configurar_credencial() {
  local ordinal=$1 cuenta= clave repetida salida motivo
  while true; do
    if ! cuenta=$(preguntar "$ordinal cuenta administrativa independiente. Correo de acceso" "$cuenta"); then
      motivo='Entrada cancelada.'
    elif [[ ! $cuenta =~ ^[^@[:space:]]+@[^@[:space:]]+$ || ${#cuenta} -gt 150 ]]; then
      motivo='Introduce un correo válido de hasta 150 caracteres.'
    elif ! clave=$(secreto "$cuenta\nNueva contraseña local (mínimo 14 caracteres)") ||
         ! repetida=$(secreto "$cuenta\nRepite la contraseña local"); then
      motivo='Entrada cancelada.'
    elif [[ $clave != "$repetida" ]]; then
      motivo='Las contraseñas no coinciden.'
    elif (( ${#clave} < 14 || ${#clave} > 512 )); then
      motivo='La contraseña debe tener entre 14 y 512 caracteres.'
    else
      fase "Creando la cuenta administrativa"
      if salida=$(printf '%s\n' "$cuenta" "$clave" "$repetida" | crear_cuenta_inicial 2>&1); then
        printf '%s cuenta administrativa creada.\n' "$ordinal" >>"$log"
        cuentas=$((cuentas + 1))
        return 0
      fi
      motivo=$(sed -n 's/.*CommandError: //p' <<<"$salida")
      if [[ -z $motivo ]]; then
        motivo="No se pudo crear la cuenta. Comprueba el servicio y la base de datos."
      fi
    fi
    if ! ui --yes-label 'Reintentar' --no-label 'Omitir cuenta' --yesno "$ordinal cuenta\n$motivo\n¿Volver a introducir los datos?" 12 76; then
      printf 'Se omite la creación de la cuenta.\n' >>"$log"
      return 0
    fi
  done
}

configurar_accesos() {
  [[ $accion == instalar ]] || return 0
  fase 'Comprobando los datos y los accesos'
  personas=$(django --pipe shell -c 'from personas.models import Persona; print(Persona.objects.count())' 2>>"$log" | tail -n 1)
  if [[ $personas == 0 ]]; then
    zip=$(preguntar 'Ruta al ZIP de Todo para la primera carga. Deja vacío para continuar sin ZIP.') || exit 0
    if [[ -n $zip ]]; then
      install -d -m 0750 -o root -g "$(id -gn "$web")" /srv/dlsiis/datos-privados
      install -m 0640 -o root -g "$(id -gn "$web")" "$zip" /srv/dlsiis/datos-privados/instalacion-todo.zip
      hacer django --pipe restaurar_copia_inicial /srv/dlsiis/datos-privados/instalacion-todo.zip
      personas=1
    fi
  fi

  local aviso='Cada cuenta necesita un correo libre y una contraseña local. Podrás gestionar los accesos desde la web.'
  cuentas=$(django --pipe shell -c '
from personas.models import Persona
activas = Persona.objects.filter(cuenta_administrativa=True, is_active=True)
print(sum(1 for cuenta in activas if cuenta.password and cuenta.has_usable_password()))
' 2>>"$log" | tail -n 1)
  [[ $cuentas =~ ^[0-9]+$ ]] || fallar 'No se pudieron comprobar las cuentas administrativas.'
  if (( cuentas >= 2 )); then
    return 0
  fi
  if [[ $personas == 0 ]]; then
    aviso+="\n\nSin ZIP, crear una cuenta cierra la carga inicial por consola. Podrás restaurar la copia en Administración → Backup. Si prefieres cargarla en otra ejecución, elige No."
  fi
  if (( cuentas == 0 )); then
    if ui --defaultno --yesno "¿Configurar las dos cuentas administrativas iniciales?\n\n$aviso" 15 76; then
      configurar_credencial Primera
      configurar_credencial Segunda
    fi
  elif ui --defaultno --yesno "Ya hay una cuenta administrativa. ¿Crear la segunda?\n\n$aviso" 12 76; then
    configurar_credencial Segunda
  fi
}

resumir_accesos() {
  if [[ $accion == actualizar ]]; then
    printf 'Se conservan las cuentas y contraseñas administrativas.\n'
    return 0
  fi
  if [[ -n ${zip:-} ]]; then
    printf 'Copia inicial restaurada.\n'
  elif [[ $personas == 0 && $cuentas == 0 ]]; then
    printf 'Carga del ZIP inicial pendiente.\n'
  fi
  printf 'Cuentas administrativas independientes con contraseña habilitada: %s.\n' "$cuentas"
  if (( cuentas == 0 )); then
    printf 'Para crear una cuenta, vuelve a elegir Instalar o continuar una instalación.\n'
  fi
  printf '\nPrimeros pasos\n'
  printf '1. Entra con una cuenta independiente en Acceso administrativo con contraseña.\n'
  printf '2. En Administración → General, revisa el nombre, las siglas, el código,\n   el centro de referencia y los demás datos del Departamento.\n'
  printf '3. Gestiona los usuarios en Personal → Personal del Departamento y\n   los permisos y contraseñas en Administración → Accesos.\n'
}
asignar_env() {
  local valor=${2//\\/\\\\}
  valor=${valor//\"/\\\"}
  printf '%s="%s"\n' "$1" "$valor"
}
comprobar_identificador() {
  [[ $1 =~ ^[a-zA-Z0-9_]+$ ]] || fallar "Identificador MySQL inválido: $1"
}
probar_cuenta_web() {
  local identidad clave=$1
  [[ -n $clave && $clave != *$'\n'* && $clave != *$'\r'* ]] || return 1
  {
    printf '[client]\nhost=localhost\nprotocol=socket\n'
    asignar_env user "$usuario_db"
    asignar_env password "$clave"
  } >"$trabajo/mysql-web.cnf"
  identidad=$("${mysql_web[@]}" -NBe 'SELECT CURRENT_USER()' 2>>"$log") || return 1
  if [[ $identidad != "$usuario_db@localhost" ]]; then
    printf 'MySQL autenticó como %s y se esperaba %s@localhost.\n' "$identidad" "$usuario_db" >>"$log"
    return 1
  fi
}

version_actual=
[[ ! -s "$config/version-instalada" ]] || version_actual=$(<"$config/version-instalada")
accion=$(ui --menu 'Elige una operación' 12 74 3 \
  instalar 'Instalar o continuar una instalación' \
  actualizar 'Actualizar a una release') || exit 0
version=$(preguntar 'Versión publicada (por ejemplo, 0.3.0)' "${version_actual:-0.3.0}") || exit 0
version=${version#v}
[[ $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || fallar 'Indica una versión como 0.3.0.'
if [[ $accion == instalar && -n $version_actual && $version_actual != "$version" ]]; then
  fallar "La versión instalada es $version_actual. Elige Actualizar para cambiarla."
fi
if [[ -n $version_actual ]] && dpkg --compare-versions "$version" lt "$version_actual"; then
  fallar "La versión $version es anterior a $version_actual. Usa las copias para volver atrás."
fi
ui --yesno "Se instalará la versión $version en $app. Se conservarán la configuración y las copias del servidor." 8 76 || exit 0

fase 'Descargando la release e instalando dependencias'
hacer apt-get update
hacer apt-get install -y curl ca-certificates apache2 mysql-server python3.12-venv python3.12-dev \
  default-libmysqlclient-dev pkg-config build-essential rsync openssl
hacer curl -fsSL --proto '=https' "$repositorio/archive/refs/tags/v$version.tar.gz" -o "$trabajo/release.tar.gz"
hacer tar -xzf "$trabajo/release.tar.gz" --strip-components=1 -C "$trabajo"
plantillas="$trabajo/doc/plantillas-servidor"
[[ -f "$trabajo/src/manage.py" && -f "$plantillas/dlsiis-gestion.service" ]] ||
  fallar 'El paquete descargado no contiene la aplicación y sus plantillas.'

fase 'Preparando el entorno del servidor'
id "$web" >/dev/null 2>&1 || hacer useradd --system --user-group --home-dir "$app" --shell /usr/sbin/nologin "$web"
id "$correo" >/dev/null 2>&1 || hacer useradd --system --user-group --home-dir /var/lib/dlsiis-correo --shell /usr/sbin/nologin "$correo"
install -d -m 0755 "$app" "$config"
install -d -o "$web" -g "$(id -gn "$web")" -m 0755 "$app/staticfiles"
install -d -o "$web" -g "$(id -gn "$web")" -m 0700 "$app/backup"

[[ ! -d "$app/.git" ]] || fallar 'La ruta contiene un checkout Git. El instalador gestiona instalaciones por paquete.'
estado_gestion=conservado
estado_entorno=conservado
estado_json=conservado
estado_fragmento=conservado
unidades_creadas=()
if [[ ! -s "$config/gestion.env" && -s "$app/gestion.env" ]]; then
  estado_gestion="recuperado desde $app"
  install -m 0600 "$app/gestion.env" "$config/gestion.env"
fi

mysql_admin=(mysql)
mysql_copia=(mysqldump)
if ! mysql -NBe 'SELECT 1' >/dev/null 2>&1; then
  clave_mysql_admin=$(secreto 'Contraseña de root de MySQL local') || exit 0
  {
    printf '[client]\nuser=root\n'
    asignar_env password "$clave_mysql_admin"
  } >"$trabajo/mysql.cnf"
  mysql_admin=(mysql "--defaults-extra-file=$trabajo/mysql.cnf")
  mysql_copia=(mysqldump "--defaults-extra-file=$trabajo/mysql.cnf")
  hacer "${mysql_admin[@]}" -NBe 'SELECT 1'
fi

fase 'Comprobando la cuenta MySQL de Gestión'
mysql_web=(env "MYSQL_TEST_LOGIN_FILE=$trabajo/mysql-web-login.cnf" mysql "--defaults-file=$trabajo/mysql-web.cnf")
entorno_nuevo=0
clave_guardada=
if [[ -s "$config/gestion.env" ]]; then
  url=$(valor_env "$config/gestion.env" DLSIIS_BASE_URL)
  url=${url%/}
  bd=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_DATABASE)
  usuario_db=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_USER)
  [[ $(valor_env "$config/gestion.env" DLSIIS_MYSQL_HOST) == localhost ]] ||
    fallar 'El asistente gestiona MySQL local mediante el socket de localhost.'
  clave_guardada=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_PASSWORD 2>>"$log") || clave_guardada=
else
  entorno_nuevo=1
  url=$(preguntar 'URL pública HTTPS, incluida la ruta /gestion' 'https://') || exit 0
  url=${url%/}
  bd=dlsiis_gestion
  usuario_db=dlsiis_gestion
fi
[[ $url =~ ^https://([a-zA-Z0-9.-]+)/gestion$ ]] || fallar 'Usa una URL https://dominio/gestion en gestion.env.'
dominio=${BASH_REMATCH[1]}
comprobar_identificador "$bd"
comprobar_identificador "$usuario_db"

existe=$("${mysql_admin[@]}" -NBe "SELECT COUNT(*) FROM mysql.user WHERE User='$usuario_db' AND Host='localhost'" 2>>"$log")
clave_db=$clave_guardada
if [[ $existe == 0 ]]; then
  [[ -n $clave_db ]] || clave_db=$(openssl rand -hex 32)
elif ! probar_cuenta_web "$clave_db"; then
  clave_db=$(secreto "Introduce la contraseña actual de $usuario_db@localhost para guardarla en gestion.env.") || exit 0
  if ! probar_cuenta_web "$clave_db"; then
    hacer "${mysql_admin[@]}" -e "SELECT User, Host, plugin, account_locked FROM mysql.user WHERE User='$usuario_db' AND Host='localhost'"
    ui --msgbox "MySQL no ha validado la cuenta $usuario_db@localhost. Consulta $log. Se conserva la configuración anterior." 9 76
    exit 1
  fi
fi

if (( entorno_nuevo )); then
  clave_correo=$(openssl rand -hex 32)
  if [[ -s "$config/correo.env" ]]; then
    clave_correo=$(valor_env "$config/correo.env" DLSIIS_MAIL_KEY)
  fi
  {
    asignar_env DLSIIS_ENV production
    asignar_env DLSIIS_BASE_URL "$url"
    asignar_env DLSIIS_BEHIND_HTTPS_PROXY 1
    asignar_env DLSIIS_MYSQL_HOST localhost
    asignar_env DLSIIS_MYSQL_DATABASE "$bd"
    asignar_env DLSIIS_MYSQL_USER "$usuario_db"
    asignar_env DLSIIS_MYSQL_PASSWORD "$clave_db"
    asignar_env DLSIIS_SECRET_KEY "$(openssl rand -hex 32)"
    asignar_env DLSIIS_MAIL_KEY "$clave_correo"
  } >"$trabajo/gestion.env"
  estado_gestion=creado
  install -m 0600 "$trabajo/gestion.env" "$config/gestion.env"
elif [[ $clave_db != "$clave_guardada" ]]; then
  entorno_actualizado=$(mktemp "$config/.gestion.env.XXXXXXXX")
  {
    sed '/^[[:space:]]*DLSIIS_MYSQL_PASSWORD[[:space:]]*=/d' "$config/gestion.env"
    asignar_env DLSIIS_MYSQL_PASSWORD "$clave_db"
  } >"$entorno_actualizado"
  estado_gestion="actualizado para MySQL"
  mv -f "$entorno_actualizado" "$config/gestion.env"
fi

vhost=$(preguntar "Archivo del VirtualHost HTTPS de $dominio (bajo /etc/apache2)" '/etc/apache2/sites-enabled/') || exit 0
[[ -f $vhost ]] || fallar 'Selecciona el archivo del VirtualHost HTTPS.'
touch "$marca"

fase 'Guardando la instalación anterior'
for unidad in "$web" "$correo"; do
  if systemctl is-active --quiet "$unidad.service"; then
    hacer systemctl stop "$unidad.service"
  fi
done
existentes=()
for ruta in src requirements.txt logo/svg; do
  if [[ -e "$app/$ruta" ]]; then
    existentes+=("$ruta")
  fi
done
if (( ${#existentes[@]} )); then
  hacer tar -czf "$registro/codigo-anterior.tar.gz" -C "$app" "${existentes[@]}"
fi
if [[ -x "$app/.venv/bin/python" ]]; then
  "$app/.venv/bin/python" -m pip freeze --all >"$registro/paquetes-antes.txt"
fi
if [[ $("${mysql_admin[@]}" -NBe "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='$bd'") != 0 ]]; then
  "${mysql_copia[@]}" --single-transaction --quick --hex-blob --no-tablespaces --set-gtid-purged=OFF \
    "$bd" 2>>"$log" | gzip >"$registro/base-anterior.sql.gz.part"
  volcado="$registro/base-anterior.sql.gz"
  gzip -t "$volcado.part"
  mv "$volcado.part" "$volcado"
fi

fase 'Preparando MySQL y el código'
hacer "${mysql_admin[@]}" <<SQL
CREATE DATABASE IF NOT EXISTS \`$bd\` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
SQL
if [[ $existe == 0 ]]; then
  clave_sql=${clave_db//\'/\'\'}
  hacer "${mysql_admin[@]}" <<SQL
SET SESSION sql_mode='NO_BACKSLASH_ESCAPES';
CREATE USER '$usuario_db'@'localhost' IDENTIFIED BY '$clave_sql';
SQL
  if ! probar_cuenta_web "$clave_db"; then
    fallar "MySQL no ha validado la cuenta recién creada $usuario_db@localhost. Consulta $log."
  fi
fi
hacer "${mysql_admin[@]}" <<SQL
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES
ON \`$bd\`.* TO '$usuario_db'@'localhost';
SQL
hacer "${mysql_web[@]}" --database="$bd" -NBe 'SELECT DATABASE()'

hacer rsync -a --delete "$trabajo/src/" "$app/src/"
hacer rsync -a --delete "$trabajo/logo/svg/" "$app/logo/svg/"
install -m 0644 "$trabajo/requirements.txt" "$app/requirements.txt"
[[ -x "$app/.venv/bin/python" ]] || hacer python3.12 -m venv "$app/.venv"
hacer "$app/.venv/bin/python" -m pip install -r "$app/requirements.txt"
hacer "$app/.venv/bin/python" -m pip check
hacer django --pipe migrate --noinput

configurar_accesos
fase 'Recopilando archivos estáticos y comprobando Django'
hacer django --pipe collectstatic --noinput
hacer django --pipe check --deploy

fase 'Preparando los servicios y Apache'
for unidad in "$web" "$correo"; do
  if ! systemctl cat "$unidad.service" >/dev/null 2>&1; then
    unidades_creadas+=("$unidad")
    install -m 0644 "$plantillas/$unidad.service" "/etc/systemd/system/$unidad.service"
  fi
done
if [[ ! -s "$config/correo.env" ]]; then
  {
    asignar_env DLSIIS_BASE_URL "$url"
    asignar_env DLSIIS_MAIL_KEY "$(valor_env "$config/gestion.env" DLSIIS_MAIL_KEY)"
  } >"$trabajo/correo.env"
  estado_entorno=creado
  install -m 0600 "$trabajo/correo.env" "$config/correo.env"
fi
# El proveedor se define solo cuando aún falta su configuración.
if [[ ! -s "$config/correo-smtp.json" ]] && ui --yesno '¿Configurar ahora el SMTP de producción?' 7 70; then
  smtp_host=$(preguntar 'Servidor SMTP') || exit 0
  smtp_puerto=$(preguntar 'Puerto SMTP' 587) || exit 0
  smtp_tls=$(ui --menu 'Modo TLS del proveedor' 11 66 2 starttls 'STARTTLS' tls 'TLS directo') || exit 0
  remitente=$(preguntar 'Correo remitente SMTP') || exit 0
  smtp_usuario=$(preguntar 'Usuario SMTP' "$remitente") || exit 0
  smtp_clave=$(secreto 'Credencial del proveedor SMTP') || exit 0
  clave_proxy=$(openssl rand -hex 32)
  if [[ $("${mysql_admin[@]}" -NBe "SELECT COUNT(*) FROM mysql.user WHERE User='dlsiis_correo' AND Host='localhost'") != 0 ]]; then
    clave_proxy=$(secreto 'Contraseña del usuario MySQL dlsiis_correo ya creado') || exit 0
  fi
  printf '%s\0' "$smtp_host" "$smtp_puerto" "$smtp_tls" "$remitente" "$smtp_usuario" "$smtp_clave" "$clave_proxy" |
    python3 -c '
import json, sys
host, puerto, tls, remitente, usuario, clave, mysql = sys.stdin.read().split("\0")[:-1]
puerto = int(puerto)
if not host or not remitente or not mysql or not 1 <= puerto <= 65535:
    sys.exit("Revisa los datos SMTP y la clave del usuario MySQL.")
json.dump({
    "envioHabilitado": True,
    "smtp": {"servidor": host, "puerto": puerto, "tls": tls, "verificarCertificado": True,
             "remitente": remitente, "usuario": usuario, "contrasena": clave},
    "cuentasMySQL": {"base": "dlsiis_correo", "usuario": "dlsiis_correo", "contrasena": mysql},
    "maximoPorHora": 50, "maximoPorDestinatarioPorHora": 4,
}, sys.stdout, indent=2)
' >"$trabajo/correo.json"
  estado_json=creado
  install -o root -g "$(id -gn "$correo")" -m 0640 "$trabajo/correo.json" "$config/correo-smtp.json"
fi

correo_listo=false
motivo_correo="Falta correo-smtp.json."
[[ -s "$config/correo-smtp.json" ]] || estado_json=pendiente
if [[ -s "$config/correo-smtp.json" ]]; then
  motivo_correo="JSON inválido o sin cuentasMySQL."
  if python3 -c 'import json,sys; sys.exit("cuentasMySQL" not in json.load(open(sys.argv[1])))' "$config/correo-smtp.json"; then
    registro_correo=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["cuentasMySQL"]["base"])' "$config/correo-smtp.json")
    usuario_correo=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["cuentasMySQL"]["usuario"])' "$config/correo-smtp.json")
    comprobar_identificador "$registro_correo"
    comprobar_identificador "$usuario_correo"
    clave_proxy=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["cuentasMySQL"]["contrasena"])' "$config/correo-smtp.json")
    clave_proxy=${clave_proxy//\'/\'\'}
    hacer "${mysql_admin[@]}" <<SQL
SET SESSION sql_mode='NO_BACKSLASH_ESCAPES';
CREATE DATABASE IF NOT EXISTS \`$registro_correo\` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW \`$registro_correo\`.cuentas_activas AS
SELECT email FROM \`$bd\`.personas_persona WHERE is_active = 1 AND cuenta_administrativa = 0 AND email LIKE '%@upm.es';
CREATE USER IF NOT EXISTS '$usuario_correo'@'localhost' IDENTIFIED BY '$clave_proxy';
GRANT SELECT ON \`$registro_correo\`.cuentas_activas TO '$usuario_correo'@'localhost';
SQL
    correo_listo=true
  fi
fi

hacer a2enmod proxy proxy_http headers rewrite
if [[ ! -e /etc/apache2/dlsiis-gestion.inc ]]; then
  install -m 0644 "$plantillas/dlsiis-gestion.inc" /etc/apache2/dlsiis-gestion.inc
  estado_fragmento=creado
fi
cp -p "$vhost" "$registro/virtualhost.antes"
hacer python3 "$trabajo/src/operacion/preparar-virtualhost.py" "$vhost" "$dominio"
if ! hacer apache2ctl configtest; then
  cp -p "$registro/virtualhost.antes" "$(readlink -f "$vhost")"
  fallar "Apache rechazó la configuración. Consulta $log."
fi

fase 'Arrancando y comprobando la instalación'
hacer systemctl daemon-reload
hacer systemctl enable --now "$web.service"
if $correo_listo; then
  comando_correo=$(systemctl show "$correo.service" -p ExecStart --value)
  if [[ " $comando_correo " != *" --config $config/correo-smtp.json "* ]]; then
    motivo_correo="La unidad no indica --config $config/correo-smtp.json."
  elif [[ $(valor_env "$config/correo.env" DLSIIS_BASE_URL) != "$url" ]]; then
    motivo_correo="La URL del proxy difiere de la web o no se pudo leer."
  elif ! clave_proxy=$(valor_env "$config/correo.env" DLSIIS_MAIL_KEY) ||
       [[ -z $clave_proxy || $clave_proxy != "$(valor_env "$config/gestion.env" DLSIIS_MAIL_KEY)" ]]; then
    motivo_correo="Las claves de correo difieren o no se pudieron leer."
  else
    hacer systemctl enable --now "$correo.service"
    motivo_correo=
  fi
fi
hacer systemctl reload apache2
hacer curl -fsS --retry 3 --retry-all-errors --resolve "$dominio:443:127.0.0.1" \
  "$url/acceso/" -o /dev/null
printf '%s\n' "$version" >"$config/version-instalada"
rm "$marca"

resumen="$registro/resumen.txt"
{
  printf 'Versión %s instalada en %s\n' "$version" "$url"
  printf 'Código sincronizado en %s\n' "$app"
  printf 'Migraciones completadas y acceso HTTPS comprobado localmente.\n'
  resumir_accesos
  printf '\n'
  estado_servidor 2>>"$log"
  if [[ -n $motivo_correo ]]; then
    printf 'El asistente no arrancó el proxy. %s\n' "$motivo_correo"
  fi
  printf '\nConfiguración\n'
  for unidad in "$web" "$correo"; do
    if [[ " ${unidades_creadas[*]} " == *" $unidad "* ]]; then
      printf '%s.service  creada\n' "$unidad"
    else
      printf '%s.service  conservada\n' "$unidad"
    fi
  done
  printf 'gestion.env  %s\ncorreo.env  %s\ncorreo-smtp.json  %s\n' "$estado_gestion" "$estado_entorno" "$estado_json"
  printf 'dlsiis-gestion.inc  %s\n' "$estado_fragmento"
  if cmp -s "$registro/virtualhost.antes" "$vhost"; then
    printf 'VirtualHost conservado  %s\n' "$vhost"
  else
    printf 'VirtualHost modificado  %s\n' "$vhost"
  fi
  printf '\nRegistro y copias en %s\n' "$registro"
} >"$resumen"
cat "$resumen" >>"$log"
ui --title 'Resultado de la instalación' --exit-label 'Cerrar' --textbox "$resumen" 0 0 || cat "$resumen"
