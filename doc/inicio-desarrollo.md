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

## Entrar con el usuario de pruebas

El usuario ficticio de Dirección es **`direccion.pruebas@upm.es`**. Para asignarle una contraseña local o cambiarla, ejecuta en otra terminal:

```bash
.venv/bin/python src/manage.py credencial_local direccion.pruebas@upm.es
```

El comando te pide la contraseña de forma interactiva. Después, entra con ese usuario en [Acceso administrativo con contraseña](http://127.0.0.1:8000/acceso/administracion/).

Si ya configuraste una contraseña para el alias del cargo **`director.dlsiis.etsiinf@upm.es`**, puedes entrar con ese alias y su contraseña. El alias y el usuario nominativo tienen credenciales independientes.

## Ejecutar las pruebas automatizadas

```bash
.venv/bin/python src/manage.py test personas
```

Django utiliza una base separada para las pruebas.

## Probar con ambos cursos

Para comparar tribunales de cursos consecutivos, restaura la [copia ficticia](../examples/README.md) en una instancia de pruebas.

Para ensayar con MySQL y el servicio de captura de correo, consulta la [guía de desarrollo con Docker Compose](primera-version.md#desarrollo-local).
