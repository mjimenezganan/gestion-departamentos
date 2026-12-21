# Copias temporales en Administración

En **Administración → Backup**, marca los bloques que quieras incluir y pulsa **Guardar copia**. **Todos los cursos** marca las casillas de sus cursos. Si cambias una de esas casillas, la copia pasa a incluir solo los cursos marcados. Puedes combinar los cursos con Personal y Administración en el mismo ZIP. Los administradores pueden crear copias. Dirección y Secretaría pueden restaurarlas tras confirmar el alcance en una instalación con las migraciones aplicadas.

| Copia | Qué guarda y restaura |
| --- | --- |
| **Personal** | Fichas, colectivos, bajas e historial de categorías. Las áreas y las categorías deben existir en el destino o venir en la misma copia. Se conservan las autorizaciones vigentes del PTGAS que siga siendo PTGAS y la titularidad de Dirección y Secretaría. |
| **Administración** | Fases y sus permisos, valores comunes, identidad del Departamento y parámetros de ApiUPM, historial de cargos y relevos de Dirección y Secretaría, autorización y delegación del PTGAS y auditoría global. Permite guardar y recuperar la configuración de Administración por separado. |
| **Cursos individuales** | Fase, archivo de cargos anuales antiguos, tutorías con su histórico, titulaciones y asignaturas con sus grupos y bajas, docentes, solicitudes de colaboración y venia con su aprobación, tribunales, propuestas, Comisión y auditoría. Cada curso se sustituye por su año o se crea si falta. Los cursos que no están marcados se conservan. |
| **Todos los cursos** | El conjunto de cursos que existía al guardar. Al restaurar se eliminan los cursos ausentes en el ZIP. La pantalla de confirmación muestra cuáles están incluidos. Si también marcas **Personal** y **Administración**, obtienes una copia de **Todo**. |

Si un dato que se conserva o restaura necesita una referencia que falta, la operación se cancela. Para restaurar solo cursos, el personal, las fases y los cargos referenciados deben estar ya en el destino. Los ZIP de formatos anteriores se pueden seguir restaurando. La identidad se guarda en `administracion.json`, en la sección `general`. Al restaurar una copia anterior se recupera el código del Departamento desde los parámetros históricos de ApiUPM, o se usa D470 si no figuraba.

Cada cambio de fase genera **antes de aplicar el cambio** una copia de **Todo** y otra del **curso**. Si falla alguna, el curso conserva su fase. La aplicación también guarda una copia previa cuando una restauración va a sustituir datos existentes.

Los ZIP incluyen un manifiesto con versión de formato, fecha, alcance y huellas de los documentos. Las copias de curso usan referencias por correo institucional para el personal. Sus identificadores internos de asignaturas, docentes y propuestas pueden reasignarse al restaurar para evitar conflictos con otros cursos. La restauración aplica los cambios en una transacción. [Transacciones en Django](https://docs.djangoproject.com/en/5.2/topics/db/transactions/)

Desde el formato 11, **Administración** guarda el catálogo de escuelas y centros de la UPM. La copia de un curso incluye la escuela de cada docente externo. Para trasladar un curso que use siglas añadidas localmente, incluye Administración en la misma copia o da de alta esas siglas antes de restaurar. Las copias anteriores conservan el catálogo existente y recuperan los departamentos de origen de las fichas antiguas.

Desde el formato 12, la copia del curso incluye el código de departamento de cada docente externo. Para trasladar fichas con departamentos añadidos localmente, incluye Administración en la misma copia o da de alta esos códigos en el destino. Los ZIP anteriores mantienen el catálogo de departamentos disponible y restauran el texto de origen de las fichas.

Desde el formato 13, la copia del curso incluye los porcentajes de responsabilidad de los departamentos externos por asignatura. Los ZIP anteriores recuperan el porcentaje del departamento propio.

Desde el formato 14, la copia de un curso incluye el estado del reporte de docencia para cada asignatura. Al restaurar una copia anterior, el reporte queda habilitado.

El formato 20 guarda el centro de referencia en Administración y los centros de impartición en la carga de cada curso. En copias anteriores, la configuración general parte de ETSIINF y las aulas sin centro explícito muestran la referencia del Departamento.

El formato 19 guarda los permisos de consulta de tutorías por fecha. Al restaurar una copia anterior se habilita esa consulta solo para Administración en todas las fases.

El formato 18 separa el historial de categorías (**Personal**) de los nombramientos (**Administración**). Para recuperar ambos, restaura los dos bloques juntos. Los relevos futuros conservan su fecha y sucesor. Los relevos solo afectan a los permisos personales.

Al migrar o restaurar una copia completa anterior, la categoría y los cargos de Dirección y Secretaría empiezan en fecha desconocida. Los demás cargos antiguos se sitúan en su curso, del 1 de septiembre al 30 de agosto, y quedan abiertos los del último curso registrado. Revisa esas fechas antes de utilizarlas para reducciones.

Desde el formato 17, cada curso guarda las versiones de las tutorías y Administración guarda el permiso de consulta de los horarios del profesorado. Para las fechas anteriores al primer cambio registrado solo se conoce el horario inicial.

Desde el formato 16, el bloque **Administración** guarda el permiso único de publicación en la API por fase. Al restaurar una copia anterior se aplica la configuración inicial, con la publicación activa para las fases posteriores a **Definición de tribunales**.

El bloque **Administración** guarda el buzón de incidencias desde el formato 10. Restaurar una copia anterior conserva el buzón existente. El nombre del remitente queda registrado en el mensaje y se conserva si su ficha no está disponible.

Los grupos de clase, sus matrículas, fusiones y horas se guardan en `carga-docente.json` dentro del curso desde el formato 7. El formato 8 conserva los nombres de las uniones y su contador por curso, y permite varias clases de origen en una misma fusión. El formato 9 incorpora el aula común de las fusiones. Las fusiones restauradas de versiones anteriores muestran el aula de la clase de destino. Las copias anteriores al formato 8 numeran las uniones existentes al restaurarlas. Las solicitudes, incluidas las denegadas, y sus estados se guardan en `colaboraciones-y-venias.json` dentro del curso. Los ZIP anteriores a ese documento restauran el curso sin solicitudes registradas de este tipo. Las copias anteriores al formato 5 recuperan los umbrales iniciales de 1 grupo en máster y 5 en grado. Las colaboraciones se calculan con los grupos incluidos en cada ficha restaurada.

## Gestionar las copias guardadas

Filtra el listado por contenido y por fechas de creación, ambas incluidas. Los filtros **Personal**, **Administración** y los cursos muestran también las copias mixtas que los contienen. **Todo** muestra las copias completas y **Todos los cursos** incluye cualquier copia que abarcara todos los cursos de su instalación de origen.

Dirección y Secretaría disponen de estas acciones.

- **Descargar** guarda el ZIP de una fila en el equipo.
- **Subir ZIP** incorpora una copia de hasta 100 MiB, con comprobación del formato y de la integridad de sus documentos. Se guarda con su fecha de creación y un nombre propio, preservando las copias existentes. Usa **Restaurar** en la fila cuando quieras aplicar sus datos.
- **Borrar seleccionadas** abre una confirmación con los ZIP que se van a eliminar definitivamente. Marca las filas por separado o usa **Seleccionar todas las copias del listado** para marcar las que cumplen los filtros actuales.

## Carpeta y traslado a otro entorno

La carpeta es `backup/` en la raíz de la aplicación, por ejemplo `/srv/dlsiis/gestion/backup`. Las copias se guardan por fecha de creación en subcarpetas `AAAA-MM-DD`. La aplicación crea la carpeta al guardar la primera copia si no existe. Se excluye de Git y debe quedar fuera de las rutas que sirve Apache.

```text
backup/
  AAAA-MM-DD/
    AAAA-MM-DD-HHMMSS-administracion-identificador.zip
    AAAA-MM-DD-HHMMSS-personal_curso-2026-2027-identificador.zip
```

Para usar otra unidad, detén el servicio, mueve la carpeta conservando sus subcarpetas y sustituye `backup` por un enlace simbólico a la ubicación nueva. La cuenta de Gunicorn debe poder leer, escribir y recorrer el destino. Conserva el acceso restringido a esa cuenta y a quien gestione las copias. Vuelve a arrancar y crea una copia de prueba para comprobar el destino.

Docker Compose usa un volumen de desarrollo propio montado en `/app/backup`, que conserva las copias entre arranques del contenedor.

El nombre de los ZIP nuevos incluye la fecha, la hora y los bloques incluidos. En una selección larga de cursos indica su cantidad. El listado y el manifiesto detallan los años. Para trasladar una copia a otra instancia, copia el ZIP manteniendo su nombre y su subcarpeta de fecha dentro de `backup/` del destino. Aparecerá en **Administración → Backup**. En una instalación vacía, usa la carga inicial de una copia de Todo desde consola y habilita después los accesos locales de Dirección y Secretaría. [Primera carga en el servidor](despliegue-servidor.md#primera-carga-en-el-servidor) Puedes trasladar el personal, la configuración y los cursos deseados en un único ZIP.

Los ZIP contienen datos personales. Quedan fuera las contraseñas y sus hashes, las sesiones, los enlaces de acceso, los contadores de intentos y los secretos del servidor. Al restaurar datos globales se cierran las sesiones y se invalidan los enlaces pendientes. La instancia conserva sus credenciales locales para quienes mantienen la autorización. Las cuentas independientes se conservan en el destino. Los registros de autoría de otra instalación no conceden acceso.

Las copias de esta pestaña son puntos de trabajo e intercambio. Quien opera el servidor puede retirar los ZIP temporales cuando dejen de ser necesarios. La copia periódica de MySQL y su restauración operativa se gestionan por separado. [Procedimiento de actualización en el servidor](despliegue-servidor.md#actualizar-código-y-base-de-datos)
