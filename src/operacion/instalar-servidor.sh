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

if [[ ${1:-} == --help ]]; then
  printf 'Uso: sudo bash %s\nAbre un asistente para instalar, continuar o actualizar Gestión de Departamentos.\n' "$0"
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
preguntar() { ui --inputbox "$1" 9 74 "${2:-}"; }
secreto() { ui --passwordbox "$1" 9 74; }
fallar() { printf '%s\n' "$*" >&2; exit 1; }

exec 9>/run/dlsiis-gestion-instalar.lock
flock -n 9 || fallar 'Ya hay un instalador de Gestión de Departamentos en ejecución.'
install -d -m 0700 "$copias"
registro=$(mktemp -d "$copias/operacion-XXXXXXXX")
log="$registro/instalacion.log"
trabajo=$(mktemp -d)
trap 'rm -rf "$trabajo"' EXIT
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
asignar_env() {
  local valor=${2//\\/\\\\}
  valor=${valor//\"/\\\"}
  printf '%s="%s"\n' "$1" "$valor"
}
comprobar_identificador() {
  [[ $1 =~ ^[a-zA-Z0-9_]+$ ]] || fallar "Identificador MySQL inválido: $1"
}

version_actual=
[[ ! -s "$config/version-instalada" ]] || version_actual=$(<"$config/version-instalada")
accion=$(ui --menu 'Elige una operación' 12 74 3 \
  instalar 'Instalar o continuar una instalación' \
  actualizar 'Actualizar a una release') || exit 0
version=$(preguntar 'Versión publicada (por ejemplo, 0.1)' "${version_actual:-0.1}") || exit 0
version=${version#v}
[[ $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || fallar 'Indica una versión como 0.1.'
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
if [[ ! -s "$config/gestion.env" && -s "$app/gestion.env" ]]; then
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

if [[ ! -s "$config/gestion.env" ]]; then
  url=$(preguntar 'URL pública HTTPS, incluida la ruta /gestion' 'https://') || exit 0
  url=${url%/}
  [[ $url =~ ^https://[a-zA-Z0-9.-]+/gestion$ ]] || fallar 'Usa una URL https://dominio/gestion.'
  bd=dlsiis_gestion
  usuario_db=dlsiis_gestion
  existe=$("${mysql_admin[@]}" -NBe "SELECT COUNT(*) FROM mysql.user WHERE User='$usuario_db' AND Host='localhost'")
  if [[ $existe == 0 ]]; then
    clave_db=$(openssl rand -hex 32)
  else
    clave_db=$(secreto 'Contraseña del usuario MySQL dlsiis_gestion ya creado') || exit 0
    [[ -n $clave_db ]] || fallar 'La cuenta MySQL existente requiere su contraseña.'
  fi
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
  install -m 0600 "$trabajo/gestion.env" "$config/gestion.env"
fi

url=$(valor_env "$config/gestion.env" DLSIIS_BASE_URL)
url=${url%/}
[[ $url =~ ^https://([a-zA-Z0-9.-]+)/gestion$ ]] || fallar 'Revisa DLSIIS_BASE_URL en gestion.env.'
dominio=${BASH_REMATCH[1]}
bd=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_DATABASE)
usuario_db=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_USER)
comprobar_identificador "$bd"
comprobar_identificador "$usuario_db"
[[ $(valor_env "$config/gestion.env" DLSIIS_MYSQL_HOST) == localhost ]] ||
  fallar 'El asistente gestiona MySQL local mediante el socket de localhost.'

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
existe=$("${mysql_admin[@]}" -NBe "SELECT COUNT(*) FROM mysql.user WHERE User='$usuario_db' AND Host='localhost'")
if [[ $existe == 0 ]]; then
  clave_db=$(valor_env "$config/gestion.env" DLSIIS_MYSQL_PASSWORD)
  clave_db=${clave_db//\'/\'\'}
  hacer "${mysql_admin[@]}" <<SQL
SET SESSION sql_mode='NO_BACKSLASH_ESCAPES';
CREATE USER '$usuario_db'@'localhost' IDENTIFIED BY '$clave_db';
SQL
fi
hacer "${mysql_admin[@]}" <<SQL
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES
ON \`$bd\`.* TO '$usuario_db'@'localhost';
SQL

hacer rsync -a --delete "$trabajo/src/" "$app/src/"
hacer rsync -a --delete "$trabajo/logo/svg/" "$app/logo/svg/"
install -m 0644 "$trabajo/requirements.txt" "$app/requirements.txt"
[[ -x "$app/.venv/bin/python" ]] || hacer python3.12 -m venv "$app/.venv"
hacer "$app/.venv/bin/python" -m pip install -r "$app/requirements.txt"
hacer "$app/.venv/bin/python" -m pip check
hacer django --pipe migrate --noinput

fase 'Comprobando los datos y los accesos'
personas=$(django --pipe shell -c 'from personas.models import Persona; print(Persona.objects.count())' 2>>"$log" | tail -n 1)
if [[ $personas == 0 ]]; then
  zip=$(preguntar 'Ruta al ZIP de Todo para la primera carga. Deja vacío para cargarlo en otra ejecución.') || exit 0
  if [[ -n $zip ]]; then
    install -d -m 0750 -o root -g "$(id -gn "$web")" /srv/dlsiis/datos-privados
    install -m 0640 -o root -g "$(id -gn "$web")" "$zip" /srv/dlsiis/datos-privados/instalacion-todo.zip
    hacer django --pipe restaurar_copia_inicial /srv/dlsiis/datos-privados/instalacion-todo.zip
    personas=1
  fi
fi
if [[ $personas != 0 ]] && ui --defaultno --yesno '¿Configurar ahora la contraseña local de Dirección y Secretaría?' 7 73; then
  django --pty credencial_local director.dlsiis.etsiinf@upm.es
  django --pty credencial_local secretario.dlsiis.etsiinf@upm.es
fi
hacer django --pipe collectstatic --noinput
hacer django --pipe check --deploy

fase 'Preparando los servicios y Apache'
for unidad in "$web" "$correo"; do
  if ! systemctl cat "$unidad.service" >/dev/null 2>&1; then
    install -m 0644 "$plantillas/$unidad.service" "/etc/systemd/system/$unidad.service"
  fi
done
if [[ ! -s "$config/correo.env" ]]; then
  {
    asignar_env DLSIIS_BASE_URL "$url"
    asignar_env DLSIIS_MAIL_KEY "$(valor_env "$config/gestion.env" DLSIIS_MAIL_KEY)"
  } >"$trabajo/correo.env"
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
  install -o root -g "$(id -gn "$correo")" -m 0640 "$trabajo/correo.json" "$config/correo-smtp.json"
fi

correo_listo=false
if [[ -s "$config/correo-smtp.json" ]]; then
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
SELECT email FROM \`$bd\`.personas_persona WHERE is_active = 1 AND email LIKE '%@upm.es';
CREATE USER IF NOT EXISTS '$usuario_correo'@'localhost' IDENTIFIED BY '$clave_proxy';
GRANT SELECT ON \`$registro_correo\`.cuentas_activas TO '$usuario_correo'@'localhost';
SQL
    correo_listo=true
  fi
fi

hacer a2enmod proxy proxy_http headers rewrite
[[ -e /etc/apache2/dlsiis-gestion.inc ]] || install -m 0644 "$plantillas/dlsiis-gestion.inc" /etc/apache2/dlsiis-gestion.inc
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
  if [[ " $comando_correo " == *" --config $config/correo-smtp.json "* &&
        $(valor_env "$config/correo.env" DLSIIS_BASE_URL) == "$url" &&
        $(valor_env "$config/correo.env" DLSIIS_MAIL_KEY) == "$(valor_env "$config/gestion.env" DLSIIS_MAIL_KEY)" ]]; then
    hacer systemctl enable --now "$correo.service"
  else
    correo_listo=false
  fi
fi
hacer systemctl reload apache2
hacer curl -fsS --retry 3 --retry-all-errors --resolve "$dominio:443:127.0.0.1" \
  "$url/acceso/" -o /dev/null
printf '%s\n' "$version" >"$config/version-instalada"
rm "$marca"
mensaje="Versión $version instalada en $url.\nRegistro y copias: $registro."
if ! $correo_listo; then
  mensaje="$mensaje\nCorreo de producción pendiente."
fi
if [[ $personas == 0 ]]; then
  mensaje="$mensaje\nCarga del ZIP inicial pendiente."
fi
ui --msgbox "$mensaje" 11 76
