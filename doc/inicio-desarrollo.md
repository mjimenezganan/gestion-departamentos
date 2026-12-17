# Inicio de desarrollo y pruebas

Ejecuta los comandos desde la raíz del repositorio.

## Primer arranque con SQLite

```bash
src/operacion/prueba-lite.sh
```

El script prepara `.venv`, aplica las migraciones, carga las cuentas ficticias y arranca la aplicación en [http://127.0.0.1:8000](http://127.0.0.1:8000). La base se guarda en `private/desarrollo.sqlite3`. Pulsa **Ctrl+C** para detener el servidor.

## Arrancar con el entorno y la base existentes

```bash
.venv/bin/python src/manage.py migrate
.venv/bin/python src/manage.py runserver 127.0.0.1:8000
```

`migrate` aplica las migraciones pendientes a la base existente, incluida la de los permisos de carga docente por período. Reserva la opción `--reiniciar` del script para cuando quieras borrar la base local y empezar de cero.

## Probar el acceso por correo sin enviar mensajes reales

En [Acceso institucional](http://127.0.0.1:8000/acceso/), solicita un enlace para `docente.pruebas@upm.es` u otra ficha personal activa. La pantalla indica cuándo se usa la captura local. Para abrir la carpeta en macOS:

```bash
open private/correo-previa/capturas/
```

Abre el último archivo `.eml` dirigido a esa cuenta y pulsa el enlace. Caduca a los 30 minutos y solo sirve una vez. No compartas estos archivos. Se admiten cuatro solicitudes por dirección cada 15 minutos. Las cuentas administrativas independientes usan únicamente contraseña.

En desarrollo con SQLite y dirección local, la aplicación escribe los archivos directamente. Para ensayar el proxy por separado, configura `DLSIIS_MAIL_URL` con su URL antes de arrancar la web. En ese caso el proxy controla el destino.

## Entrar con el usuario de pruebas

El usuario ficticio de Dirección es **`direccion.pruebas@upm.es`**. Para asignarle una contraseña local o cambiarla, ejecuta en otra terminal:

```bash
.venv/bin/python src/manage.py credencial_local direccion.pruebas@upm.es
```

El comando te pide la contraseña de forma interactiva. Después, entra con ese usuario en [Acceso administrativo con contraseña](http://127.0.0.1:8000/acceso/administracion/).

Si ya configuraste **`director.dlsiis.etsiinf@upm.es`**, puedes usar su contraseña habitual. Desde la migración 0031 es una cuenta independiente. En **Administración → Accesos** puedes crear otras, cambiar contraseñas o eliminar cuentas.

## Ejecutar las pruebas automatizadas

```bash
.venv/bin/python src/manage.py test personas
```

Django utiliza una base separada para las pruebas.

## Probar con ambos cursos

Para comparar tribunales de cursos consecutivos, restaura la [copia ficticia](../examples/README.md) en una instancia de pruebas.

Para ensayar con MySQL y el servicio de captura de correo, consulta la [guía de desarrollo con Docker Compose](primera-version.md#desarrollo-local).
