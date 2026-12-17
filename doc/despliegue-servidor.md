# Despliegue en el servidor

El instalador descarga las versiones del [repositorio público Gestión de Departamentos](https://github.com/mjimenezganan/gestion-departamentos). La dirección de la aplicación es el dominio HTTPS de tu instalación seguido de `/gestion/`.

## Antes de empezar

Prepara un servidor Ubuntu 24.04 con acceso SSH y `sudo`, un VirtualHost HTTPS activo para el dominio de la aplicación y acceso administrativo a MySQL. El instalador puede instalar Python 3.12, MySQL, Apache, Gunicorn y sus dependencias. El certificado del dominio se gestiona en Apache.

Para cargar datos propios, prepara un ZIP de **Todo** exportado desde **Administración → Backup**. Para habilitar el acceso por correo, prepara el servidor SMTP, remitente y credenciales del proveedor.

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

En una instalación nueva el asistente puede crear ambas cuentas. Si ya existe el entorno de Django, reutiliza la cuenta y la base configuradas. En una instalación con contraseña de MySQL root, el cliente MySQL la pide en la terminal.

## Instalar o continuar

Ejecuta estos dos comandos **en el servidor**, desde una sesión SSH interactiva:

```bash
curl -fLS https://raw.githubusercontent.com/mjimenezganan/gestion-departamentos/v0.1/src/operacion/instalar-servidor.sh -o instalar-servidor.sh
sudo bash instalar-servidor.sh
```

El menú de terminal usa `dialog` sobre ncurses. Elige **Instalar o continuar una instalación** e indica la versión. El asistente te pide el archivo del VirtualHost HTTPS existente. Si todavía falta la configuración de Django, también te pide la URL completa, por ejemplo `https://departamento.ejemplo.invalid/gestion`.

Durante la instalación se preparan las dependencias, se conserva la configuración existente y se aplican las migraciones. El asistente reutiliza `gestion.env` si ya está en `/etc/dlsiis/` y puede recuperar la copia de una instalación anterior que lo dejó junto al código. Si una ejecución se interrumpe, vuelve a elegir **Instalar o continuar** con la misma versión. Las migraciones ya aplicadas y las fichas ya cargadas se conservan.

### Primera carga en el servidor

Cuando la base no tiene personas, el asistente solicita la ruta del ZIP de **Todo**. Tras importar los datos, ofrece crear las contraseñas de Dirección y Secretaría. Si la carga ya se hizo, conserva los datos y permite configurar los accesos locales cuando lo indiques.

### Servicio local de correo

Si aún falta la configuración, el asistente ofrece preparar el SMTP de producción. Introduce los datos del proveedor en el diálogo. En MySQL, el instalador crea o actualiza la [vista de cuentas activas](plantillas-servidor/correo-cuentas-mysql.sql). El alta o la baja de una ficha se refleja en esa vista al guardar en **Personal del Departamento**.

El asistente conserva el JSON existente. Para una instalación anterior con lista manual de destinatarios, prepara el [JSON de producción](plantillas-servidor/correo-smtp-produccion.example.json) con las credenciales SMTP y la cuenta lectora de MySQL. El asistente deja señalado el correo como pendiente si todavía falta configurar el servicio de producción.

### Apache y comprobaciones

El asistente incorpora el fragmento en el VirtualHost HTTPS seleccionado o conserva las directivas de un despliegue existente. Durante las migraciones, Apache usa el marcador de mantenimiento para responder 503 a las peticiones externas a `/gestion/`. El asistente valida Apache y comprueba la página de acceso por HTTPS antes de quitar el marcador.

Comprueba después en un navegador el acceso administrativo y el enlace de correo de una ficha UPM activa. La documentación de la API está en `/gestion/api/v1/docs`. Los registros de los procesos están disponibles con:

```bash
sudo journalctl -u dlsiis-gestion -u dlsiis-correo -n 40 --no-pager
```

## Actualizar código y base de datos

Ejecuta el mismo asistente, elige **Actualizar a una release** e indica la versión publicada. El asistente guarda la copia previa, actualiza el código, instala las dependencias, aplica las migraciones y genera los estáticos. Conserva los archivos de entorno, las unidades ya instaladas, el VirtualHost y los datos. El último número instalado se guarda en `/etc/dlsiis/version-instalada` tras comprobar el acceso.

Si la actualización falla, el asistente muestra el directorio con el registro y las copias. El marcador de mantenimiento queda activo para que puedas corregir el fallo y continuar. Si necesitas volver atrás después de migrar, restaura el código del archivo `codigo-anterior.tar.gz` y el volcado `base-anterior.sql.gz` en una base vacía. Apunta Django y la vista de correo a la base recuperada y ejecuta `limpiar_accesos --tras-restaurar` antes de abrir el servicio, para invalidar las sesiones y enlaces anteriores. [Guía de copias](copias-de-la-aplicacion.md)

## Publicar una nueva versión

Las versiones se preparan en el repositorio de trabajo y se publican en el repositorio público desde allí. Consulta el [procedimiento de publicación](publicar-version.md).
