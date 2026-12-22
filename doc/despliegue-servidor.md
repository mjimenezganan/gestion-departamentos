# Despliegue en el servidor

Si la web ya funciona, empieza por [comprobar los servicios](#comprobar-los-servicios) y [ver qué configuración de correo está activa](#servicio-local-de-correo). Puedes hacer ambas consultas sin interrumpir la web.

Para un servidor nuevo, ve a [Instalar o continuar](#instalar-o-continuar). Para cambiar de versión, ve a [Actualizar código y base de datos](#actualizar-código-y-base-de-datos).

## Comprobar los servicios

Comprueba con `bash instalar-servidor.sh --help` si tu instalador admite `--estado`. Si tienes una versión anterior, usa los comandos manuales de esta guía. Si admite la opción, ejecuta desde una sesión SSH en el servidor:

```bash
sudo bash instalar-servidor.sh --estado
```

La consulta muestra los cuatro servicios, identifica Gunicorn, busca el JSON del proxy en ejecución y comprueba si Apache incluye el fragmento de Gestión. Puedes consultar los estados directamente con systemd:

```bash
for servicio in apache2 mysql dlsiis-gestion dlsiis-correo; do
    echo "=== $servicio ==="
    systemctl is-active "$servicio"
    systemctl is-enabled "$servicio"
done
```

| Servicio | Función | Dirección prevista |
| --- | --- | --- |
| `apache2` | Recibe las peticiones HTTPS y sirve los estáticos | URL pública bajo `/gestion/` |
| `mysql` | Mantiene los datos de Gestión y la vista de correos autorizados | Socket local |
| `dlsiis-gestion` | Ejecuta Django con Gunicorn | `127.0.0.1:8001` |
| `dlsiis-correo` | Recibe las peticiones de Django y envía los enlaces por SMTP | `127.0.0.1:8765` |

Para cada servicio se esperan dos respuestas. **active** indica que funciona ahora. **enabled** indica que está configurado para arrancar al reiniciar. Un servicio puede estar activo y aparecer como `disabled`. Tras el siguiente reinicio, repite la consulta para confirmar que los cuatro arrancaron bien.

Para ver los procesos, sus puertos y las unidades que los lanzan, ejecuta lo siguiente:

```bash
sudo systemctl status dlsiis-gestion dlsiis-correo --no-pager
sudo ss -ltnp | grep -E ':(8001|8765)\b'
systemctl show dlsiis-gestion dlsiis-correo \
    -p FragmentPath -p ExecStart -p ActiveState -p UnitFileState
```

`FragmentPath` indica el archivo de la unidad. `ExecStart` muestra el comando que systemd tiene configurado para arrancarla. Si cambiaste la unidad con el servicio en marcha, el proceso puede seguir usando los argumentos anteriores.

## Servicio local de correo

### Qué JSON está usando el proxy

Si tienes dos configuraciones SMTP, busca **JSON del proxy** en la salida de `--estado`. También puedes consultar el proceso directamente, incluso con un instalador antiguo:

```bash
pid=$(systemctl show dlsiis-correo -p MainPID --value)
if [ "${pid:-0}" -gt 0 ]; then
    sudo cat "/proc/$pid/cmdline" | tr '\0' '\n' |
        grep -A1 -E '^--(config|capturas)(=|$)'
else
    echo 'El proxy no tiene un proceso principal en marcha.'
fi
```

La ruta que acompaña a `--config` identifica el JSON que el proxy lee al atender cada solicitud. La [unidad de referencia](plantillas-servidor/dlsiis-correo.service) usa `/etc/dlsiis/correo-smtp.json`. Si aparece `--capturas`, el proceso guarda los mensajes en disco. Evita compartir el contenido del JSON y de los archivos `.env`, que contienen claves.

### Probar otro perfil SMTP y reiniciar el proxy

Si editas el JSON activo, el proxy lee los cambios en la siguiente solicitud. Para probar otro archivo sin modificar el original, usa una configuración temporal de systemd. **La prueba afecta a todos los envíos de la web** hasta que restaures el perfil anterior.

**Prepara el perfil.** Usa un [perfil de prueba](plantillas-servidor/correo-smtp.example.json) con tu buzón en `destinatariosPermitidos` y sin `cuentasMySQL`. Activa `envioHabilitado`. En `smtp`, ajusta `servidor`, `remitente`, `usuario` y `contrasena`. Mantén `verificarCertificado` en `true` y configura `tls` y `puerto` según tu proveedor, normalmente `starttls` con 587 o `tls` con 465.

**Selecciona el archivo.** Sustituye la ruta de ejemplo por la de tu segundo JSON. Comprueba que el usuario del proxy puede leerlo y que la sintaxis es válida. Crea un archivo temporal con un nombre que esté libre:

```bash
sudo -u dlsiis-correo python3 -m json.tool /etc/dlsiis/correo-prueba.json >/dev/null
sudo mkdir -p /run/systemd/system/dlsiis-correo.service.d
sudo vim /run/systemd/system/dlsiis-correo.service.d/99-prueba-smtp.conf
```

En el archivo, deja el primer `ExecStart=` vacío para sustituir la orden anterior. Copia la orden de tu unidad cambiando solo `--config`. Con la unidad de referencia quedaría así:

```ini
[Service]
ExecStart=
ExecStart=/srv/dlsiis/gestion/.venv/bin/python /srv/dlsiis/gestion/src/correo_local.py --config /etc/dlsiis/correo-prueba.json --datos /var/lib/dlsiis-correo
```

**Reinicia el proxy.** Recarga las unidades, reinicia solo el proxy y consulta su estado:

```bash
sudo systemctl daemon-reload
sudo systemctl restart dlsiis-correo
sudo systemctl status dlsiis-correo --no-pager
```

[Comprueba el JSON activo](#qué-json-está-usando-el-proxy) y prueba el envío como se indica a continuación.

**Al terminar**, elimina únicamente el archivo temporal de la prueba, reinicia el proxy y confirma que vuelve a usar el JSON anterior:

```bash
sudo rm /run/systemd/system/dlsiis-correo.service.d/99-prueba-smtp.conf
sudo systemctl daemon-reload
sudo systemctl restart dlsiis-correo
```

### Comprobar el envío

1. Solicita desde la web un enlace de acceso para una cuenta UPM activa que puedas consultar.
2. Revisa los últimos mensajes del proxy:

   ```bash
   sudo journalctl -u dlsiis-correo -n 40 --no-pager
   ```

3. Comprueba que has recibido el mensaje y que el enlace abre la aplicación.

El mensaje **Correo de acceso aceptado por SMTP** confirma la aceptación por el proveedor. La llegada al buzón se comprueba por separado. El instalador no envía mensajes de prueba.

Si aparece `SMTPServerDisconnected`, fíjate en la fase que indica el registro. Una desconexión durante la negociación TLS ocurre antes de enviar las credenciales. Estos son algunos ejemplos:

| Fase o aviso | Qué revisar |
| --- | --- |
| JSON de correo inválido | Corrige la línea y columna indicadas en el archivo activo. |
| Conexión o conexión TLS directa | Comprueba el servidor, el puerto y la conectividad desde el servidor de Gestión. |
| Negociación STARTTLS | Comprueba que el puerto admite STARTTLS y que el certificado es válido para el servidor configurado. |
| Autenticación, código 535 | Revisa el usuario y la contraseña de aplicación del proveedor. |
| Entrega, código 550 | Revisa el remitente autorizado, el destinatario y las restricciones del proveedor. |
| Cierre | El proveedor ya aceptó el mensaje. Comprueba el buzón antes de repetir el envío. |

El proxy registra el tipo de error y el código SMTP cuando está disponible. Omite el texto de la respuesta del proveedor, que podría contener datos privados.

### Cuándo arranca el proxy durante la instalación

El asistente detiene los servicios de Gestión y correo antes de sustituir el código. Conserva el JSON existente. Si falta o está vacío, ofrece configurar SMTP. Para arrancar y habilitar el proxy comprueba lo siguiente.

- El [JSON de producción](plantillas-servidor/correo-smtp-produccion.example.json) incluye `cuentasMySQL`. La cuenta lectora consulta la [vista de correos UPM activos](plantillas-servidor/correo-cuentas-mysql.sql). Una lista manual de destinatarios sirve para ensayos.
- La unidad indica `--config /etc/dlsiis/correo-smtp.json`.
- La URL pública y la clave compartida coinciden en `correo.env` y `gestion.env`.

Si la unidad apunta a otro perfil, el asistente puede dejar el proxy detenido aunque estuviera activo antes. Revisa el motivo en el resumen antes de volver a instalar. Para enviar mensajes reales, revisa también que el perfil elegido tenga `envioHabilitado` y `verificarCertificado` activados y use `tls` o `starttls`.

## Cuentas con contraseña local

### Administrar accesos desde la web

Abre **Administración → Accesos** con una cuenta independiente o con el perfil administrativo de Dirección o Secretaría.

- **Cuentas independientes.** Pulsa **Añadir cuenta**, indica un correo que no pertenezca a otra ficha y escribe dos veces la contraseña. Estas cuentas tienen todos los permisos administrativos y solo entran por contraseña. La cabecera y la auditoría identifican a la cuenta. Nunca se inicia sesión como titular de un cargo.
- **Cambiar o retirar un acceso.** Usa **Cambiar contraseña** o **Eliminar** en la fila de la cuenta. Ambas acciones cierran sus sesiones. Para eliminar tu propia cuenta, entra primero con otra. Se conserva la autoría de las operaciones anteriores.
- **Accesos personales.** La segunda tabla permite consultar, configurar o revocar la contraseña de cada titular y del PTGAS autorizado. Para autorizar PTGAS, abre la ficha en **Personal → Personal del Departamento**. Los permisos personales siguen dependiendo de la autorización o del nombramiento vigente.

La migración 0031 conserva las contraseñas vigentes de los antiguos alias en cuentas independientes. Invalida las sesiones de los titulares y descarta las claves futuras que se hubiesen programado con un relevo. Si una clave era compartida, cámbiala al renovar el equipo.

### Programar un relevo de Dirección o Secretaría

Desde **Personal → Personal del Departamento**, pulsa el cargo, elige a la persona que lo asumirá e indica su primer día. También puedes editar el cargo en la ficha del titular saliente e indicar su último día y quién le sucederá al día siguiente.

La primera petición a partir de esa fecha aplica el relevo antes de validar la sesión. Cambian los permisos personales y se cierran las sesiones de los titulares afectados. Las cuentas independientes conservan sus contraseñas y permisos.

Para cancelar un relevo pendiente, abre el nombramiento futuro desde el aviso del listado de personal y confirma **Eliminar periodo**.

### Ver todas las cuentas y gestionar claves desde el servidor

En una sesión SSH, define esta función de Bash para ejecutar órdenes de Django con el usuario y el entorno de la instalación:

```bash
gestion_django() {
    sudo systemd-run --pty --wait --collect --uid=dlsiis-gestion \
        -p EnvironmentFile=/etc/dlsiis/gestion.env \
        --working-directory=/srv/dlsiis/gestion \
        /srv/dlsiis/gestion/.venv/bin/python src/manage.py "$@"
}
```

El filtro **Acceso** del listado web indica si la ficha está activa. Para ver qué cuentas independientes y personales con permiso administrativo tienen contraseña y cuáles pueden añadirla, ejecuta esta consulta:

```bash
gestion_django shell -c '
from django.contrib.auth.hashers import is_password_usable
from django.db.models import Q
from personas.models import Persona

def mostrar(tipo, usuario, clave):
    estado = "Con contraseña" if clave and is_password_usable(clave) else "Sin contraseña"
    print(tipo, usuario, estado, sep=" | ")

for cuenta in Persona.objects.filter(cuenta_administrativa=True, is_active=True):
    mostrar("Independiente", cuenta.username, cuenta.password)

autorizados = Q(responsabilidades__isnull=False) | Q(colectivo=Persona.Colectivo.PTGAS, ptgas_autorizado=True)
for persona in Persona.objects.filter(autorizados, is_active=True).distinct():
    mostrar("Personal", persona.username, persona.password)
'
```

El comando pide la clave dos veces sin mostrarla. Usa al menos 14 caracteres. Para asignar o sustituir una contraseña, utiliza el identificador que aparece en el listado:

```bash
gestion_django credencial_local administracion@ejemplo.org
```

Para crear una cuenta independiente desde el servidor, usa un correo libre. Si la cuenta independiente ya existe, se sustituye su contraseña:

```bash
gestion_django credencial_local --crear administracion@upm.es
```

Asegúrate antes de conservar otra vía de acceso administrativo. Para retirar únicamente el acceso por contraseña de una cuenta, sustituye el usuario de ejemplo por el que corresponda:

```bash
gestion_django credencial_local persona@upm.es --revocar
```

Los cambios invalidan las sesiones y los enlaces de acceso pendientes de la persona afectada. No hace falta reiniciar los servicios.

## Qué hizo la última instalación

El asistente muestra al terminar la versión, las migraciones, la comprobación HTTPS, el estado de los servicios y los archivos creados o conservados. Guarda el resumen en `resumen.txt` y al final de `instalacion.log`. Cada ejecución tiene su propia carpeta. Si la última se interrumpió o se usó un instalador anterior, consulta el registro:

```bash
sudo cat /etc/dlsiis/version-instalada
sudo bash -c '
    cd /var/backups/dlsiis-gestion || exit 1
    ultimo=$(ls -td operacion-*/ | head -1)
    test -n "$ultimo" || exit 1
    echo "$PWD/$ultimo"
    if test -f "$ultimo/resumen.txt"; then
        cat "$ultimo/resumen.txt"
    else
        tail -80 "$ultimo/instalacion.log"
    fi
'
sudo journalctl -u dlsiis-gestion -u dlsiis-correo -n 40 --no-pager
```

La fecha del directorio `/srv/dlsiis/gestion/` puede seguir igual. El asistente sincroniza `src/` y `logo/svg/` mediante `rsync -a`, que conserva fechas, instala `requirements.txt` y reutiliza el entorno Python. Solo crea las unidades de systemd cuando faltan. Reutiliza `correo.env` y el JSON si tienen contenido.

### Cómo se incorpora el fragmento de Apache

El asistente crea `/etc/apache2/dlsiis-gestion.inc` si falta y examina el VirtualHost HTTPS elegido. El archivo puede existir aunque el sitio use tus reglas manuales.

| Configuración previa del VirtualHost | Qué hace el asistente |
| --- | --- |
| Ya incluye el fragmento | Conserva la inclusión. |
| Ya tiene `ProxyPass /gestion/` | Conserva las directivas y añade solo las reglas de mantenimiento si falta el marcador. |
| Falta el proxy de Gestión | Añade `Include /etc/apache2/dlsiis-gestion.inc`. |

Si el primer comando no muestra el fragmento, revisa las directivas del segundo antes de añadir un `Include` que podría duplicarlas. Comprueba si Apache incluye el archivo y en qué sitio están las reglas:

```bash
sudo apache2ctl -t -D DUMP_INCLUDES | grep dlsiis
sudo grep -nE 'dlsiis|ProxyPass|/gestion/' /etc/apache2/sites-enabled/*
```

## Instalar o continuar

Prepara un servidor Ubuntu 24.04 con acceso SSH y `sudo`, un VirtualHost HTTPS activo para el dominio de la aplicación y acceso administrativo a MySQL. El instalador puede instalar Python 3.12, MySQL, Apache, Gunicorn y sus dependencias. El certificado del dominio se gestiona en Apache.

Para cargar datos propios, prepara un ZIP de **Todo** exportado desde **Administración → Backup**. Para habilitar el acceso por correo, prepara el servidor SMTP, remitente y credenciales del proveedor.

El primer comando descarga el asistente de la rama pública principal. La versión del código que instalará se elige después en el menú. Revisa el script descargado antes de ejecutarlo con `sudo`.

Ejecuta estos dos comandos **en el servidor**, desde una sesión SSH interactiva:

```bash
curl -fLS https://raw.githubusercontent.com/mjimenezganan/gestion-departamentos/main/src/operacion/instalar-servidor.sh -o instalar-servidor.sh
sudo bash instalar-servidor.sh
```

El menú de terminal usa `dialog` sobre ncurses. Elige **Instalar o continuar una instalación** e indica la versión. El asistente te pide el archivo del VirtualHost HTTPS existente. Si todavía falta la configuración de Django, también te pide la URL completa, por ejemplo `https://departamento.ejemplo.invalid/gestion`.

Durante la instalación se preparan las dependencias, se conserva la configuración existente y se aplican las migraciones. El asistente reutiliza `gestion.env` si ya está en `/etc/dlsiis/` y puede recuperar la copia de una instalación anterior que lo dejó junto al código. Si una ejecución se interrumpe, vuelve a elegir **Instalar o continuar** con la misma versión. Las migraciones ya aplicadas y las fichas ya cargadas se conservan.

### Primera carga en el servidor

Si la base está vacía, **Instalar o continuar una instalación** solicita primero la ruta del ZIP de **Todo**. Puedes dejarla vacía. Si creas cuentas antes de importar el ZIP, tendrás que restaurarlo desde **Administración → Backup**. Para aplazar la carga inicial por consola, omite también la creación de cuentas.

El asistente ofrece crear hasta dos cuentas administrativas independientes. Para cada una escribe un correo libre que usarás como identificador y una contraseña de entre 14 y 512 caracteres. Confirma la contraseña en el segundo cuadro. No se envían enlaces a estas cuentas. Los correos deben ser distintos entre sí y de los de las fichas personales.

Puedes corregir los datos u omitir una cuenta. Al reanudar, el asistente cuenta las independientes activas con contraseña y ofrece solo las que faltan hasta dos. Conserva los accesos existentes. El registro de instalación no guarda las contraseñas.

### Comprobaciones al terminar

1. Abre la URL del servicio, pulsa **Acceso administrativo con contraseña** y entra con una de las cuentas creadas.
2. En **Administración → General**, revisa el nombre, las siglas, el código, el centro de referencia y el resto de datos del Departamento.
3. Gestiona las fichas de usuarios en **Personal → Personal del Departamento**. Revisa las cuentas independientes y las contraseñas del personal autorizado en **Administración → Accesos**.

El asistente valida la configuración de Apache y comprueba localmente por HTTPS la página de acceso antes de retirar el marcador de mantenimiento. Comprueba desde el navegador el acceso administrativo y el [envío de un enlace](#comprobar-el-envío). La documentación de la API está en `/gestion/api/v1/docs`.

### Si falla mktemp antes de aparecer el menú

Las versiones anteriores del asistente usaban el directorio temporal del sistema para extraer la aplicación. Si aparece `mktemp: failed to create directory` con una ruta bajo `/tmp`, el intento se ha detenido antes de parar servicios. Comprueba los directorios y los posibles enlaces simbólicos:

```bash
ls -ld /tmp /var/tmp
```

Si `/var/tmp` está disponible, puedes arrancar el asistente anterior desde la carpeta donde lo descargaste:

```bash
sudo TMPDIR=/var/tmp bash instalar-servidor.sh
```

Revisa también por qué falta `/tmp`. Otras herramientas del sistema pueden necesitarlo. Si es un enlace roto o un punto de montaje, comprueba su destino antes de hacer cambios.

El asistente corregido extrae el paquete en una subcarpeta privada de la operación en `/var/backups/dlsiis-gestion/`. Al terminar elimina esa subcarpeta y conserva el registro y las copias.

## Actualizar código y base de datos

Ejecuta el mismo asistente, elige **Actualizar a una release** e indica la versión publicada. La actualización omite la carga inicial del ZIP y la creación de cuentas administrativas. El asistente guarda la copia previa, actualiza el código, instala las dependencias, aplica las migraciones y genera los estáticos. Conserva los archivos de entorno, las unidades ya instaladas, el VirtualHost y los datos. El último número instalado se guarda en `/etc/dlsiis/version-instalada` tras comprobar el acceso.

Si la actualización falla, el asistente muestra el directorio con el registro y las copias. El marcador de mantenimiento queda activo para que puedas corregir el fallo y continuar. Si necesitas volver atrás después de migrar, restaura el código del archivo `codigo-anterior.tar.gz` y el volcado `base-anterior.sql.gz` en una base vacía. Apunta Django y la vista de correo a la base recuperada y ejecuta `limpiar_accesos --tras-restaurar` antes de abrir el servicio, para invalidar las sesiones y enlaces anteriores. [Guía de copias](copias-de-la-aplicacion.md)

## Referencia del servidor

### Archivos en el servidor

| Ruta | Uso |
| --- | --- |
| `/srv/dlsiis/gestion/` | Código de la versión y entorno Python `.venv/`. Incluye `staticfiles/` para Apache y `backup/` para las copias de la aplicación. |
| `/etc/dlsiis/gestion.env` | [Entorno de Django](plantillas-servidor/gestion.env.example). URL pública, conexión MySQL y claves de la aplicación. |
| `/etc/systemd/system/dlsiis-gestion.service` | [Unidad web](plantillas-servidor/dlsiis-gestion.service). Gunicorn en `127.0.0.1:8001`. |
| `/etc/apache2/dlsiis-gestion.inc` | [Fragmento de Apache](plantillas-servidor/dlsiis-gestion.inc) que incorpora el VirtualHost HTTPS. Sirve los estáticos y reenvía `/gestion/` a Gunicorn. |
| `/etc/dlsiis/correo.env` | [Entorno del proxy](plantillas-servidor/correo.env.example). URL pública y clave compartida con Django. |
| `/etc/dlsiis/correo-smtp.json` | [Configuración del correo](plantillas-servidor/correo-smtp-produccion.example.json). Datos SMTP y acceso MySQL de solo lectura. |
| `/etc/systemd/system/dlsiis-correo.service` | [Unidad de correo](plantillas-servidor/dlsiis-correo.service). Proxy en `127.0.0.1:8765`. |
| `/var/backups/dlsiis-gestion/` | Registro de cada ejecución, copia del código anterior, versiones de Python y volcado previo de MySQL si la base ya existía. |

Las rutas internas conservan los nombres de las instalaciones anteriores. El asistente escribe el código y los archivos de sistema como `root`. La cuenta Linux `dlsiis-gestion` ejecuta Django y escribe en `staticfiles/` y `backup/`. La cuenta Linux `dlsiis-correo` ejecuta el proxy. Apache solo lee los estáticos.

### Cuentas y bases de datos MySQL

| Cuenta MySQL local | Uso |
| --- | --- |
| `dlsiis_gestion` | Django lee y escribe en su base propia y aplica las migraciones. |
| `dlsiis_correo` | El proxy lee únicamente la vista de correos UPM activos en `dlsiis_correo.cuentas_activas`. |

En una instalación nueva el asistente puede crear ambas cuentas. Si ya existe la cuenta MySQL de Gestión, el asistente comprueba antes del mantenimiento que puede conectarse a `localhost` con la contraseña de `/etc/dlsiis/gestion.env`. Si falta o falla esa contraseña, te pide la contraseña **actual de esa cuenta MySQL** y la guarda en `gestion.env` tras verificarla. La contraseña de MySQL queda tal como está.

La contraseña de `root` de MySQL se pide por separado si la conexión administrativa local la requiere.

## Publicar una nueva versión

Las versiones se preparan en el repositorio de trabajo y se publican en el repositorio público desde allí. Consulta el [procedimiento de publicación](publicar-version.md).
