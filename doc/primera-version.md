# Primera versión de Gestión de Docencia

## Desarrollo local

Con Docker Compose instalado, ejecutar desde la raíz del proyecto:

```bash
docker compose up --build -d
docker compose exec web python src/manage.py credencial_local direccion.pruebas@upm.es
docker compose exec web python src/manage.py test personas
```

El sitio de desarrollo está en <http://localhost:8000>. Se inicializa una base MySQL de desarrollo con cuentas ficticias. El comando de credenciales pide la contraseña de forma interactiva. Las cuentas ficticias carecen de contraseña hasta que se configura una.

El servicio de correo de desarrollo captura mensajes en un volumen privado. Desde `docker compose exec correo sh` se pueden localizar los archivos `.eml` bajo `/capturas` y abrir el enlace del mensaje en el navegador. El destinatario debe estar en la lista de `src/operacion/correo-captura.json`. Cada enlace caduca a los 30 minutos y se consume al pulsar **Iniciar sesión**. El fragmento del enlace mantiene el token fuera de la URL que ve Apache.

Si abres el archivo como texto en el editor, copia la línea completa de la URL, incluido el fragmento `#token=…`. Al abrirla, la página prepara el botón **Iniciar sesión** y retira el fragmento de la barra de direcciones.

`PYTHON_VERSION` y `MYSQL_VERSION` permiten probar las combinaciones `3.12`/`8.0` y `3.14`/`8.4`. Usa un nombre de proyecto de Compose distinto (`-p dlsiis-ubuntu26`) para probar MySQL 8.4 con un volumen independiente. Detén antes la instancia que esté ocupando el puerto 8000. Para pruebas rápidas sin Docker, consulta la prueba lite de la sección siguiente.

## API pública

La [guía de la API](api-publica.md) describe cómo consultar profesorado, tutorías, titulaciones y asignaturas por curso y cómo habilitar la publicación del curso desde **Administración → Fases**.

## Incidencias de la aplicación

Usa el sobre **Enviar incidencia**, junto a **Salir**, para registrar un título y un texto. La incidencia queda en el buzón general. Administración puede ver el recuento en **Inicio**, abrir el mensaje desde **Administración → Incidencias** y borrarlo tras confirmar.

## Prueba lite sin Docker

`src/operacion/prueba-lite.sh` prepara una instancia con SQLite, sin MySQL ni Docker, y carga las personas ficticias de `src/operacion/personas-pruebas.json`. Desde la raíz del proyecto:

```bash
src/operacion/prueba-lite.sh
```

El script crea `.venv/` con Django y Argon2, crea `private/`, aplica las migraciones, carga las personas de prueba y arranca el servidor en <http://127.0.0.1:8000>. Se puede repetir sin efectos: las personas ya cargadas no se duplican. `--reiniciar` borra antes la base `private/desarrollo.sqlite3` para empezar de cero. Variables opcionales: `PYTHON` (intérprete base, por defecto `python3`) y `PUERTO`.

Para entrar como Dirección, crear una contraseña local con `.venv/bin/python src/manage.py credencial_local direccion.pruebas@upm.es`. Para acceder por correo, solicita un enlace con una ficha personal activa y abre el último archivo `.eml` en `private/correo-previa/capturas/`. La prueba local con SQLite guarda el mensaje directamente sin arrancar el proxy ni enviar correo real. El mantenimiento de `.venv/` y `private/` queda fuera de Git.

Esta prueba omite `mysqlclient`, que requiere cabeceras de MySQL, y no sustituye al ensayo con MySQL de Docker.

## Ensayo con la copia ficticia

Descarga la [copia completa de prueba](../examples/backup-prueba-completo.zip). Su [inventario de casos](../examples/README.md) indica en qué curso consultar los cambios de tribunales, las uniones y fusiones, los desdobles y las horas declaradas. Incluye ejemplos de TFT reales del curso seleccionado, tesis, PIE, docencia en otro campus y asignaturas coordinadas por otros departamentos.

- En Compose o en una instancia de pruebas ya inicializada, entra como `direccion.pruebas@upm.es`, sube el ZIP en **Administración → Backup** y elige **Restaurar** en la fila de la copia. La restauración sustituye los cursos de la instancia y cierra las sesiones. Vuelve a entrar y selecciona cada uno de los tres cursos.
- En una base recién migrada, ejecuta `python src/manage.py restaurar_copia_inicial examples/backup-prueba-completo.zip`. Después crea la contraseña de Dirección con `python src/manage.py credencial_local direccion.pruebas@upm.es`. Para probar el acceso del profesorado y PTGAS, usa `docente.pruebas@upm.es` y `ptgas.pruebas@upm.es` con el correo de captura.
- El [generador](../examples/generar_backup_pruebas.py) reconstruye el ZIP desde datos ficticios. El generador y el ZIP se pueden compartir para reproducir los ensayos.

## Primera carga real

La base de producción se prepara con la copia de **Todo** que haya generado el Departamento en **Administración → Backup**. La [guía de despliegue](despliegue-servidor.md#primera-carga-en-el-servidor) describe la restauración en MySQL y el alta de las contraseñas locales de Dirección y Secretaría. Las fuentes y el procedimiento histórico de carga se custodian localmente en `datos-privados/`.

El PTGAS usa sus cuentas UPM nominativas. Puede mantener las fichas, los historiales profesionales y los valores de formularios. Los titulares pueden gestionar los permisos de PTGAS y traspasar los cargos desde el enlace del cargo en **Personal del Departamento**. Las cuentas administrativas independientes se gestionan desde **Administración → Accesos**. El traspaso mantiene intactas esas cuentas. La auditoría identifica a la cuenta que ha iniciado la sesión.

Las bajas conservan la ficha. Las credenciales y los enlaces pendientes se invalidan al desactivar una cuenta. Un traspaso revoca las sesiones afectadas y retira el acceso local de quien pierda su último permiso administrativo. Los cargos ordinarios se registran por periodos y se computan en la capacidad docente.

### Eliminar una cuenta personal

Desde otra cuenta con permisos de Dirección, abre **Personal del Departamento**, selecciona la ficha y pulsa **Eliminar cuenta y datos**. Comprueba el correo y los mandatos afectados. Para confirmar, escribe el nombre completo que muestra la pantalla. Esta operación es definitiva para todos los cursos. Elimina las sesiones, los datos propios y las asignaciones de la persona. Las asignaturas y tribunales permanecen, con sus puestos libres. En una codirección se conserva la mitad del otro docente. Las copias anteriores permanecen intactas.

Si se elimina a un titular anterior, edita la fecha de inicio del mandato real desde **Cargos** en la ficha del titular actual. Si se elimina al titular vigente, usa el enlace del cargo en **Personal del Departamento** para cubrir la vacante con la fecha de inicio real. Los relevos futuros de otras personas mantienen su fecha. Si se elimina a un sucesor previsto, el titular anterior continúa hasta el siguiente relevo.

### Uso de las herramientas

**Inicio** muestra las acciones disponibles para la persona y el curso seleccionados. **Administración** aparece en el menú superior de las personas autorizadas y permite gestionar categorías y áreas y crear cursos. El estado **Acceso habilitado** permite iniciar sesión. Desmarcarlo conserva el historial y revoca el acceso. El profesorado sin permisos administrativos dispone de su propia ficha.

En **Administración → Gestión de cursos**, **Borrar curso** abre un aviso y pide escribir el nombre del curso, por ejemplo `2026/2027`. Al confirmar, se eliminan sus datos. Los demás cursos, las fichas de personal y la configuración común se conservan. En **Administración → Backup** se pueden guardar y restaurar copias desde la aplicación. [Guía de copias](copias-de-la-aplicacion.md)

Quienes ocupan Dirección o Secretaría pueden marcar **Modo profesor** bajo el menú para usar los permisos de profesorado del curso seleccionado con su propia identidad. Al desmarcarlo recuperan los permisos de su cargo en esa sesión. Las demás sesiones de la persona conservan su propio modo.

En **Docencia → Asignaturas y Titulaciones**, administración puede editar el catálogo durante **Edición de asignaturas** y **Definición de tribunales**. Las asignaturas y las titulaciones sin asignaturas se pueden dar de baja y recuperar desde el filtro **De baja**. Las asignaturas de ApiUPM sin departamento responsable se importan en ese estado.

Al crear un curso, el catálogo comienza vacío. Elige el origen en **Docencia → Asignaturas y Titulaciones**. La primera importación prepara los tribunales compatibles del curso anterior si la fase lo permite. Al copiar el catálogo completo de otro curso se conservan también las marcas de titulaciones ignoradas y los estados de reporte.

Durante **Edición de asignaturas**, el permiso **Importar asignaturas** habilita **Descargar de ApiUPM** y **Copiar de otro curso**. Si el destino ya tiene un catálogo, la pantalla pide confirmar su sustitución definitiva. Un error de la API conserva el catálogo actual. La dirección base se mantiene en **Administración → Valores de formularios → Parámetros de ApiUPM**. El código que usa la importación procede de **Administración → General**, donde también se editan el nombre del pie de página y las siglas de la cabecera. Los valores se guardan en la base de datos de cada instalación. El curso se convierte al formato `202728` para 2027/2028, y los códigos de plan se toman del listado del departamento. La importación ignora los enlaces de las guías docentes.

En **Carga docente → Horas de docencia**, Administración dispone de **Importar reportes detenidos de otro curso** salvo en solo lectura. Elige el curso de origen y revisa la lista antes de confirmar. Se comparan todas las asignaturas activas de los dos cursos por código de titulación y asignatura, aunque el listado esté filtrado. Se conservan las horas ya declaradas y los reportes detenidos en destino. Las asignaturas con el reporte detenido quedan fuera de la exportación a Apolo.

En las fases de edición del catálogo, **Importar responsabilidad** aplica los porcentajes informados de otro curso a las coincidencias por titulación y código de asignatura. En **Titulaciones**, el filtro **Ignoradas** permite ver y reincorporar las que se han ocultado del catálogo activo. **Incorporar ignoradas de otro curso** aplica esas marcas a las titulaciones ya cargadas que coincidan por código. El resultado distingue las marcas nuevas, las que ya existían y las titulaciones sin coincidencia. Los **Tipos de asignatura** y **Departamentos** se mantienen en **Valores de formularios**, y los **Grupos de matrícula** se consultan y editan dentro de la ficha de cada asignatura.

Dirección y Secretaría pueden avanzar o retroceder un paso mediante las flechas de la cabecera y gestionar fases, casillas de permisos y delegación al PTGAS en **Administración → Fases**. En **Edición de asignaturas**, administración puede revisar los tribunales, copiar los compatibles una vez disponible el catálogo e importar de otro curso tras confirmar la sustitución. En **Definición de tribunales**, los miembros de los tribunales actuales pueden presentar propuestas. Las asignaturas y los puestos que cambian respecto al curso anterior se resaltan en naranja. La ficha muestra los titulares anteriores y el historial de propuestas. Administración puede resolver las solicitudes cuando la fase lo autoriza.

En la tabla de permisos de una fase, una casilla bloqueada y marcada indica que la acción siempre está permitida para ese colectivo. Una casilla bloqueada y vacía indica que la acción queda fuera de su ámbito en esa fase.

En **Coordinadores y Tribunales** se gestionan los tribunales de las asignaturas coordinadas, la Comisión y las previsiones de asignaturas no coordinadas. Las solicitudes se gestionan desde **Docencia → Colaboraciones y Venias**.

El profesorado ve solo los tribunales de los que forma parte. Cualquiera de sus cuatro miembros puede proponer cambios si la fase lo permite. Administración designa al coordinador inicial y puede guardar cambios directamente. Usa el filtro **Estado** para buscar asignaturas sin coordinador o tribunales con algún puesto sin cubrir.

El listado muestra la última solicitud pendiente de cada puesto con los valores anterior y solicitado. En la ficha puedes consultar todas las solicitudes y quién las presentó. Para aplicar cambios, Administración puede pulsar **Revisar últimas solicitudes** al editar el tribunal o seleccionar varias asignaturas y pulsar **Aceptar solicitudes seleccionadas** o **Rechazar solicitudes seleccionadas**. En la revisión se puede elegir **Aceptar las últimas por puesto** o **Rechazar todas las pendientes**. Si se aceptan los cambios, las solicitudes anteriores del mismo puesto quedan como sustituidas. Si las propuestas o designaciones cambian antes de confirmar, vuelve a revisar la selección.

**Descargar Excel** incluye todos los tribunales que puedes consultar en el curso seleccionado. La hoja tiene filtros en todas las columnas y se ordena por nombre de titulación y de asignatura. El nombre de cada titulación lleva el mismo fondo pastel entre descargas. El naranja resalta la asignatura y los puestos que cambian respecto al curso anterior cuando está disponible. Incluye únicamente las designaciones vigentes de cada tribunal.

Las columnas **C.T.** y **C.A.** contienen los códigos de titulación y asignatura. Su ancho se ajusta al contenido y deja espacio para el filtro de la cabecera.

Para retirar una solicitud pendiente, Administración puede pulsar **Rechazar solicitud** en la ficha del tribunal o en su historial. Tras confirmar, queda registrada como rechazada.

En la ficha, **Vaciar tribunal** permite a Administración retirar las cuatro designaciones tras confirmar. Se conserva el historial y se rechazan las propuestas pendientes.

Al editar un tribunal, pulsa **Copiar tribunal de otra asignatura**. Elige la titulación de origen y selecciona la asignatura por su nombre. Pulsa **Copiar designaciones al formulario** y revisa los puestos antes de guardar o enviar la propuesta. Si algún titular del origen ya no está disponible, su puesto queda vacío en el formulario.

En **Docencia → Colaboraciones y Venias**, cada solicitud ocupa una fila. **Solicitudes pendientes** reúne las que esperan la aprobación del Departamento o de la UPM. **Solicitudes aprobadas** muestra las aprobadas por la UPM. Cada tabla tiene sus propios filtros de asignatura, titulación, interesado y semestre. El nombre del interesado abre su solicitud y el de la asignatura abre todas sus solicitudes vigentes.

**Añadir solicitud** permite elegir asignatura, modalidad, persona beneficiaria y horas. El profesorado puede solicitar colaboraciones y venias para las asignaturas que coordina en los semestres abiertos.

Hasta la aprobación del Departamento, quien presentó la solicitud y Administración pueden editarla y borrarla. Desde esa aprobación, incluida la etapa de espera de la UPM, nadie puede editarla y solo Administración puede borrarla. El lápiz y la papelera aparecen al principio de la fila según tus permisos.

Administración puede marcar filas pendientes, revisar el lote y aprobarlo primero por el Departamento y después por la UPM. También puede denegar solicitudes en cualquiera de las dos etapas. Las denegadas se conservan en el registro, quedan fuera de los listados y del cálculo de límites y permiten una nueva solicitud.

Para borrar una solicitud pendiente o aprobada, pulsa la papelera de su fila y confirma. La acción solo afecta a esa fila, aunque haya otras seleccionadas. La solicitud se elimina y queda constancia del borrado. Revisa las horas ya declaradas en **Carga docente**, que se conservan y pueden quedar sin autorización.

La referencia de horas es el total de ECTS por 12 horas por cada grupo de matrícula incluido en **Asignaturas y Titulaciones**. Administración puede marcar las exclusiones en la tabla de grupos, visible al abrir la edición de la asignatura. Los avisos del listado se configuran en **Administración → General**. Los valores iniciales son 1 grupo en máster y 5 en grado. Las colaboraciones predoctorales tienen un límite de 60 horas por persona y curso y del 30 % por asignatura. Las posdoctorales tienen un límite de 80 horas y del 40 %. Las venias registran horas por asignatura sin esos límites.

En **Administración → Fases**, los permisos se agrupan por herramienta. En **Colaboraciones y Venias** se pueden habilitar por separado la consulta y la edición del profesorado en S1 y S2. La edición incluye la consulta. En esta herramienta y en los permisos de futura **Carga docente**, las asignaturas anuales o indeterminadas entran en ambos semestres.

**Inicio** muestra, para el curso seleccionado, los recuentos de asignaturas con tribunal incompleto y sin coordinador para Administración. El profesorado ve sus tribunales incompletos y si sus tutorías están sin definir, tienen horas incorrectas o están completas.

#### Previsión de asignaturas a cargo de otros departamentos

En **Docencia → Coordinadores y Tribunales → Asignaturas no coordinadas por el Departamento**, puedes filtrar por nombre de asignatura, titulación, departamento responsable y horas asignables. Pasa el puntero sobre el código del departamento o enfócalo con el teclado para consultar su nombre. **Con horas asignables** muestra las asignaturas con ECTS propios positivos. Si aparece **Reparto pendiente**, completa los ECTS y el porcentaje propio en el catálogo. Cuando el reparto sea positivo y la fase permita editar tribunales, selecciona a un profesor del Departamento y pulsa el disquete. Para retirar la designación, guarda **Sin designar**.

**Importar profesores responsables de otro curso** está disponible para Administración cuando la fase permite copiar y editar tribunales. Elige el curso de origen y confirma la sustitución. Se revisa todo el curso, aunque el listado esté filtrado. Se copian las designaciones entre asignaturas no coordinadas con los mismos códigos de titulación y asignatura y ECTS propios positivos en ambos cursos. El profesor debe estar disponible en el curso de destino. Las demás designaciones se conservan. La importación no modifica los tribunales ni las horas declaradas.

El profesor responsable puede abrir la asignatura desde la pestaña o desde **Carga docente**. Las uniones y fusiones siguen las reglas habituales de coordinación y periodo. En el reporte solo se admite profesorado del Departamento. No se tramitan colaboraciones ni venias. Con el criterio provisional de cómputo por asignatura, 6 ECTS al 50 % permiten registrar 36 horas entre todos los grupos y subgrupos. El límite se comprueba sobre horas registradas, antes de los coeficientes de dedicación personal.

La previsión se incluye en la ficha de cada profesor. El informe y el Excel de subida excluyen estas asignaturas. En **Cotejo con Apolo → Asignaturas a cargo de otros departamentos** aparecen las discrepancias con los CSV de profesores por asignatura del curso y departamento seleccionados. Una diferencia positiva indica más horas en la previsión. Una negativa indica más horas en Apolo. El cotejo cubre solo las asignaturas incluidas en la descarga. Se compara el nombre completo ignorando el orden, las mayúsculas y las tildes. Las variantes de nombre pueden necesitar revisión.

#### Aulas y grupos

**Docencia → Carga docente** abre en **Aulas y fusiones de grupos**. Para localizar un grupo, escribe parte del nombre del aula o elige una escuela. Puedes combinar los dos filtros. Para ver las clases en otras escuelas, elige **No ETSIINF**. Las siglas se ajustan al centro de referencia de **Administración → General**. Una fusión aparece completa si coincide una de sus ubicaciones iniciales o la común. Los grupos sin escuela explícita se muestran con el centro de referencia. Escribe el aula, selecciona el centro por sus siglas y guarda la fila con el disquete. El centro de referencia se muestra en un tono más claro. Se configura en **Administración → General** y inicialmente es ETSIINF. Cambiar la referencia conserva las ubicaciones guardadas con centro explícito. En las fusiones durante el semestre puedes guardar un centro para cada aula inicial y otro para el aula común.

También puedes completar **Aula** y **Escuela** junto al nombre de cada grupo al reportar docencia. Guarda la docencia para aplicar los cambios. Puedes corregir la ubicación después de introducir las horas sin tener que volver a repartirlas. Administración puede hacerlo incluso si aún no hay coordinador. Para unir o fusionar grupos se mantiene el requisito de coordinación común.

Para compartir aula desde la primera semana, selecciona los grupos del mismo periodo y coordinación y pulsa **Unir**. La clase compartida se nombra con la primera asignatura seleccionada y un número de unión del curso. Los grupos de matrícula quedan debajo y el aula se guarda en la fila de la unión. En Administración, la primera casilla marcada muestra todas las clases de su coordinación. Las clases de periodos incompatibles se muestran en gris.

Para fusionar clases más adelante, desmarca **Desde el inicio de las clases**, elige la semana en el deslizador y pulsa **Unir**. Guarda el aula común en la fila de la fusión. Las aulas iniciales se pueden editar en las filas grises. El nombre de la fusión abre los controles para cambiar su semana o modalidad. Las clases pueden incluir uniones. Se pueden fusionar clases anuales con indeterminadas. Las clases de semestres incompatibles quedan deshabilitadas al marcar la primera clase. La primera clase seleccionada según el orden de la tabla es el destino y declara toda su docencia. Cada clase trasladada declara las semanas previas al traslado.

Puedes seleccionar una unión existente para volver a agruparla. Una nueva unión desde el inicio reúne todas las matrículas en una sola clase. En una fusión durante el semestre, las uniones conservan sus propias matrículas, que se muestran en un tercer nivel.

**Deshacer unión** copia a cada grupo las horas y los desdobles registrados cuando compartían clase desde el inicio. Si la copia supera los límites de docencia o de las autorizaciones, se conserva la unión. **Deshacer fusión** conserva las horas propias de cada clase. Revisa las de las clases que se trasladaban, porque pueden quedar pendientes desde la semana en que empezó la fusión. En **Sólo lectura** la herramienta queda en consulta.

Desde **Horas de docencia**, puedes descargar el Excel para preparar la carga en Apolo o abrir el informe **Por titulación y asignatura**. Las horas globales y las de grupos pequeños de cada docente se reparten entre las matrículas de su propia clase. Por ejemplo, al fusionar dos uniones en la semana 5, las matrículas de la unión de destino se reparten las horas declaradas para 15 semanas y las de la otra se reparten las horas declaradas para sus cuatro semanas previas. El Excel identifica las autorizaciones de UPM y admite filtros por columna. Administración puede localizar asignaturas sin horas, con menos de 8 h/ECTS o con más de 12 h/ECTS.

En **Horas de docencia**, abre una asignatura para ver todos sus grupos de clase. Guarda toda la asignatura con el disquete de su cabecera. Marca **Dividir en subgrupos** para elegir entre dos y cinco. Añade docentes con el signo más y escribe las horas del grupo principal y de cada subgrupo en una sola fila por docente. Las horas por alumno se calculan a partir de esas filas. La ficha muestra las medias y avisa cuando hay diferencias entre grupos o subgrupos. Al guardar se comprueban las 12 h/ECTS por alumno y las horas de colaboración o venia por asignatura. La asignatura muestra el reparto por grupo de matrícula y los porcentajes de colaboradores, venias y externos.

En **Personal → Horarios de tutorías**, administración ve los horarios del profesorado en activo y puede abrir el de cada persona desde su nombre. Las bajas dejan de aparecer en esta herramienta y mantienen sus horarios registrados. Cada docente registra los tramos presenciales con día, inicio y fin. El total se actualiza al cambiar el horario. El botón **Guardar horario** guarda todos los tramos a la vez y se habilita para el profesorado al completar las horas previstas para su categoría profesional. Puedes configurarlas en **Administración → Capacidad docente → Figuras de profesorado**. Administración puede guardar un total distinto y recibe un aviso. La edición se rige por los permisos de cada fase.

El listado permite buscar por nombre o apellidos y filtrar por 0 horas, por exceso o por defecto. **Distintas de las previstas** reúne todas las diferencias, incluidos los horarios vacíos. Por defecto se ve el último horario guardado. En **Administración → Fases**, el permiso **Consultar por fecha** está marcado inicialmente solo para Administración. Si tienes permiso, elige una fecha y pulsa **Consultar** para ver el horario al cierre de ese día en Madrid. Pulsa **Ahora** para volver al horario actual.

Si la persona tiene tutorías en otro curso, **Importar horario de otro curso** permite cargar sus tramos en el formulario. Puedes ajustarlos antes de pulsar **Guardar horario**.

En **Administración → Valores de formularios**, abre **Unidades docentes**, **Grupos** o **Unidades de gasto** para añadir valores o cambiar sus nombres. Cada lista es independiente. Las dos listas de unidades parten de Sistemas, Programación, Ingeniería de Software y Análisis Numérico. Los grupos iniciales son Emprendimiento, Redes, Programación, IPO, Seguridad, Numérico, BBDD, IngSW y Compiladores.

En **Personal del Departamento**, abre la ficha de un profesor y elige su unidad docente, grupo y unidad de gasto en **Datos básicos**. Guarda la ficha. Puedes dejar cualquiera de los tres campos vacío. Las asignaciones se mantienen entre cursos y se consultan en la ficha. Si un valor está en uso, cambia primero las fichas que lo utilizan para poder eliminarlo.

El despacho se consulta en **Mi ficha** y se mantiene desde **Personal del Departamento**. En una instalación existente, `python src/manage.py cargar_personas --actualizar-despachos` aplica los despachos indicados en el registro inicial.

La importación histórica de tutorías carga horarios por curso solo para docentes que aún carezcan de tramos registrados. Conserva los totales del archivo aunque difieran de las horas previstas.

En **Docencia → Carga docente → Docentes externos**, el profesorado consulta el listado del curso cuando tiene acceso a Carga docente y puede añadir personas cuando la fase habilita la edición de docencia. Administración puede editar las fichas y su disponibilidad en las fases que permitan editar tribunales o docencia. En **Sólo lectura** se mantiene la consulta.

Cada alta pide el nombre completo, la escuela y el departamento. Ambos catálogos están en **Administración → Valores de formularios**. Los 58 códigos de departamento se han obtenido del listado general de ApiUPM y los nombres abreviados se han completado con fuentes de la UPM. La importación de asignaturas desde ApiUPM también incorpora códigos de departamento nuevos al catálogo. [ApiUPM](https://www.upm.es/apiupm/staticData-pages.php) · [Directorio de departamentos de la UPM](https://www.upm.es/UPM/Departamentos)

Al final de la ficha de **Horas de docencia**, la tabla de departamentos compara el porcentaje de las horas repartidas de la asignatura con el porcentaje asignado en el catálogo. Las colaboraciones y las venias se contabilizan en el departamento propio. Si falta un único porcentaje externo y se conoce el del Departamento, se muestra el resto hasta el 100 %. Para un reparto de varios departamentos, Administración puede indicar sus porcentajes en la ficha de la asignatura de **Asignaturas y Titulaciones**.

Para completar fichas existentes desde un registro de adscripciones, usa el cargador de docentes del curso con `--solo-adscripciones`. El comando rellena los campos vacíos.

Al abrir otro curso se registra al profesorado activo y se copian los externos activos del anterior. Los solicitantes se incorporan de nuevo para el curso nuevo. La [copia ficticia](../examples/README.md) permite ensayar este flujo y consultar ejemplos de adscripción.

## Aceptación detrás de Apache

Usar un nombre HTTPS propio y restringido a las personas que prueben la aplicación. La instancia Django se ejecuta fuera del directorio público, desde una cuenta de servicio. Configurar `DLSIIS_ENV=acceptance`, `DLSIIS_BASE_URL`, `DLSIIS_SECRET_KEY` y las variables `DLSIIS_MYSQL_HOST`, `DLSIIS_MYSQL_PORT`, `DLSIIS_MYSQL_DATABASE`, `DLSIIS_MYSQL_USER`, `DLSIIS_MYSQL_PASSWORD`, `DLSIIS_MAIL_URL` y `DLSIIS_MAIL_KEY` según el entorno. Proporcionar una base y secretos propios. Incluir en `DLSIIS_BASE_URL` el prefijo HTTPS si Apache publica la aplicación bajo una subruta.

Ejecutar Gunicorn detrás de Apache en una interfaz local. Servir `/static/` desde el directorio generado por `python src/manage.py collectstatic --noinput`. Habilitar `DLSIIS_BEHIND_HTTPS_PROXY=1` solo con el backend aislado detrás de Apache. Apache debe sobrescribir `X-Forwarded-Proto` y `X-Real-IP` con valores que controle. Separar las cuentas y configuraciones de los procesos web y de correo, y restringir la salida SMTP a la cuenta del servicio de correo. Ejecutar periódicamente `python src/manage.py limpiar_accesos` y validar la configuración con `python src/manage.py check --deploy`.

El proceso de correo escucha en `127.0.0.1` y acepta únicamente la solicitud autenticada de un correo de acceso. Iniciarlo con `python src/correo_local.py --config RUTA_PRIVADA --datos DIRECTORIO_PRIVADO`, con `DLSIIS_BASE_URL` y `DLSIIS_MAIL_KEY` coincidentes con la aplicación. En producción, el JSON privado configura SMTP y una conexión de solo lectura a la vista de cuentas UPM activas. Para una prueba de entrega, usa el perfil manual con un único buzón autorizado. [Configuración del correo para el despliegue](despliegue-servidor.md#servicio-local-de-correo)

En aceptación, comprobar el enlace de un solo uso, el acceso por contraseña con el correo detenido, las sesiones tras reiniciar Gunicorn, el cambio de titular, la baja de una cuenta y la restauración de la base aislada. Consulta el [procedimiento de despliegue y recuperación](despliegue-servidor.md).

Configurar las copias consistentes diarias y antes de actualizaciones importantes con el mecanismo de MySQL del Departamento. Tras restaurar, con la aplicación detenida, ejecutar `python src/manage.py limpiar_accesos --tras-restaurar` y verificar los titulares y las credenciales habilitadas antes de reabrir el sitio.
