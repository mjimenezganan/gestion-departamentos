# Historial de cambios

## 0.3.1 — 23 de diciembre de 2026

### Preparación del curso

- Los cursos nuevos empiezan sin titulaciones ni asignaturas. Administración puede importar el catálogo de otro curso o descargarlo de ApiUPM. La preparación de tribunales espera a que exista un catálogo.
- La importación de titulaciones ignoradas separa la lectura del origen de la actualización del destino para evitar una subconsulta incompatible con MySQL. Informa de las marcas nuevas, las existentes y los códigos sin coincidencia.
- **Carga docente → Horas de docencia** permite revisar e importar los reportes detenidos de otro curso sin borrar horas ni reactivar reportes.

### Actualización desde 0.3.0

Guarda una copia de la base de datos. En el [asistente de actualización](https://github.com/mjimenezganan/gestion-departamentos/blob/v0.3.1/src/operacion/instalar-servidor.sh), elige **Actualizar a una release** e indica **0.3.1**.

Esta versión no requiere nuevas migraciones. Los cursos ya creados conservan su catálogo. Para los nuevos, usa **Docencia → Asignaturas y Titulaciones** y elige **Copiar de otro curso** o **Descargar de ApiUPM** antes de importar las marcas de titulaciones ignoradas y los reportes detenidos.

## 0.3.0 — 22 de diciembre de 2026

### Panel de gestión docente

- En **Docencia → Panel de gestión**, Administración puede consultar las horas anuales o semanales, la capacidad máxima y disponible, las reducciones por cargos, tesis y PIE, la docencia presencial y computada y la carga por TFG y TFM.
- El panel compara el reparto proporcional a la capacidad disponible con la media común menos las reducciones individuales. En **Administración → General** se elige la referencia para calcular las diferencias. Por defecto se usa el reparto proporcional.
- Los filtros de unidad docente y grupo permiten comparar las medias de cada colectivo con el Departamento y consultar al profesorado que pertenece a ambos. La cobertura individual se desglosa en S1, S2, asignaturas anuales e indeterminadas, TFT y total. Consulta las [fórmulas y ejemplos](https://github.com/mjimenezganan/gestion-departamentos/blob/v0.3.0/doc/capacidad-docente.md#panel-de-gestión).

### TFG y TFM del curso actual

- Administración puede aprobar los trabajos y confirmar después su finalización por lotes. La carga se reconoce desde la aprobación y se excluyen los no presentados. La finalización cierra la edición sin duplicar la carga.

### Actualización desde 0.2.2

1. Guarda una copia de la base de datos. Descarga el [asistente de actualización](https://github.com/mjimenezganan/gestion-departamentos/blob/v0.3.0/src/operacion/instalar-servidor.sh), elige **Actualizar a una release** e indica **0.3.0**.
2. El asistente aplica las migraciones `0043_finalizacion_tft` y `0044_reparto_docente`. Los trabajos aprobados conservan su aprobación y quedan pendientes de confirmar su finalización.
3. Las nuevas copias usan el formato **28**. Se mantiene la lectura de formatos anteriores. La [copia ficticia y su generador](https://github.com/mjimenezganan/gestion-departamentos/tree/v0.3.0/examples) incluyen los nuevos estados. Restaura el ejemplo solo en una instancia de pruebas actualizada.

## 0.2.2 — 22 de diciembre de 2026

### Profesorado y capacidad docente

- **Figuras de profesorado** reúne el máximo semanal de docencia, el máximo opcional tras 24 meses de contrato y las tutorías previstas. Cada fila permite guardar los tres valores juntos. Administración puede añadir figuras y eliminar las que no tengan contratos asociados.
- Los contratos predoctorales actuales e históricos se unifican en **L.D. PREDOCT. INI. CARRERA DOC**. Si existen ambas figuras, se conserva la configuración de la corta. Las importaciones y restauraciones reconocen la denominación anterior.
- En **Administración → Valores de formularios** se gestionan las unidades docentes, los grupos y las unidades de gasto. En **Personal del Departamento → Datos básicos** se puede elegir un valor de cada lista por profesor. Las fichas existentes quedan sin asignar hasta que se editen.

### Instalación y pruebas

- El asistente permite elegir correos libres para dos cuentas administrativas independientes. Al reanudar la instalación ofrece las cuentas que faltan. Al actualizar conserva las cuentas y omite las preguntas sobre sus credenciales. El resumen de instalación indica cómo completar los datos del Departamento y gestionar usuarios y accesos.
- La [copia de prueba y su generador](https://github.com/mjimenezganan/gestion-departamentos/tree/v0.2.2/examples) incluyen tres cursos con TFT del curso seleccionado, tesis, PIE, tutorías históricas, adscripciones, asignaturas de otros departamentos y docencia en otro campus. Restaura la copia ficticia solo en una instancia de pruebas.

### Actualización desde 0.2.1

1. Guarda una copia de la base de datos antes de actualizar. Descarga el [asistente de esta versión](https://github.com/mjimenezganan/gestion-departamentos/blob/v0.2.2/src/operacion/instalar-servidor.sh), elige **Actualizar a una release** e indica **0.2.2**.
2. El asistente aplica las migraciones `0041_unificar_predoctorales` y `0042_unidades_y_grupos`. Revisa la figura predoctoral y los valores iniciales de las tres listas.
3. Las nuevas copias usan el formato **27**. Se mantiene la lectura de copias anteriores. Para restaurar la nueva copia de prueba, actualiza primero la aplicación.

## 0.2.1 — 22 de diciembre de 2026

- **Capacidad docente** permite ajustar las tutorías semanales por categoría profesional. Ayudantes y predoctorales parten de 4 horas semanales de tutoría y el resto de 6. Se respetan los valores personalizados y los horarios ya registrados. El máximo de docencia predoctoral se mantiene en 2 horas. Las tablas muestran las ayudas sobre sus títulos y los iconos para gestionar categorías y añadir cargos.
- **TFTs y tesis** omite el curso en el título. Las cabeceras de las tablas muestran la ayuda al pasar el puntero o recibir el foco, sin subrayado.
- **Colaboraciones y Venias** separa las solicitudes pendientes de las aprobadas por la UPM. Cada tabla permite filtrar por asignatura, titulación, interesado y semestre. Hasta la aprobación del Departamento, quien presentó la solicitud y Administración pueden editarla y borrarla. Desde esa aprobación, incluida la etapa de espera de la UPM, nadie puede editarla y solo Administración puede borrarla.
- Administración puede importar los profesores responsables de las asignaturas no coordinadas desde otro curso. La importación pide confirmación y mantiene las designaciones sin correspondencia válida.
- En **Asignaturas no coordinadas por el Departamento**, el botón de guardar queda junto al selector de profesor responsable. Los códigos de departamento muestran su nombre al pasar el puntero o al recibir el foco. La tabla permite filtrar por nombre de asignatura, titulación, departamento responsable y horas asignables.

### Actualización desde 0.2.0

Guarda una copia de la base de datos antes de actualizar. El asistente aplica la migración `0040_tutorias_por_categoria`. Las copias de Administración usan el formato 26 y se mantiene la lectura de versiones anteriores. Revisa las previsiones en **Administración → Capacidad docente → Tutorías previstas**.

## 0.2.0 — 21 de diciembre de 2026

Esta versión permite comparar la capacidad docente de cada persona con la docencia registrada. Incorpora los trabajos fin de titulación (TFT), las tutorías de tesis y el cálculo por campus. También permite planificar la participación del Departamento en asignaturas que coordinan otros departamentos.

### Capacidad y dedicación docente

- **Administración → Capacidad docente** permite editar los máximos semanales por figura, distinguir los contratos LOU y LOSU y configurar reducciones y topes por cargo. La ficha prorratea cada periodo por los días del curso, del 1 de septiembre al 31 de agosto.
- La ficha separa **Capacidad docente** y **Docencia registrada**. Desglosa las asignaturas y los subtotales de cada semestre, incluye las horas anuales e indeterminadas sin repartirlas y suma los TFT como carga. Los totales explican los coeficientes al pasar el puntero o al enfocarlos.
- **Administración → General** permite activar por separado la carga por TFT y las reducciones por tutoría doctoral, coordinación de PIE y participación en PIE con financiación externa. Los PIE se registran como cargos.
- Se incorporan los cuatro campus de la UPM y su relación editable con las escuelas. El criterio departamental del apartado 2.11 aplica el factor ×1,5 cuando hay responsabilidad positiva y la clase se imparte en otro centro y otro campus. Las fusiones distinguen las semanas en cada ubicación. Véase la [guía de cálculo](doc/capacidad-docente.md).

### TFT y tesis doctorales

- **Docencia → TFTs y tesis** admite dos fuentes de TFT. Administración elige entre los trabajos del curso anterior reportados en Apolo y los datos reales del curso actual. El cambio conserva ambos listados.
- La importación de Apolo acepta un TSV o texto pegado, conserva los nombres originales, asocia coincidencias únicas y consolida codirecciones. Se pueden revisar las asociaciones y añadir o editar trabajos en el listado.
- En la modalidad del curso actual, el profesorado habilitado puede solicitar sus trabajos. Administración puede aprobarlos individualmente, por selección o por filtro. Los no presentados quedan fuera del cálculo y solo Administración puede retirar una marca puesta por ella.
- El resumen anual permite filtrar y ordenar por docente o ECTS efectivos. Las codirecciones reparten los créditos al 50 % y los coeficientes del apartado 2.13 se aplican por tramos sucesivos. Las tutorías de tesis se registran por doctorando y fechas.

### Carga docente y cotejo con Apolo

- **Coordinadores y Tribunales** incorpora **Asignaturas no coordinadas por el Departamento**. Con ECTS propios asignados, Administración puede designar un coordinador interno para unir o fusionar grupos y prever horas de profesorado propio, sin colaboraciones ni venias. El límite provisional de 12 h por ECTS propio se aplica al conjunto de la asignatura.
- La previsión interna cuenta en la ficha personal y queda fuera del informe y el Excel de subida a Apolo. **Cotejo con Apolo** muestra por separado las diferencias de horas del profesorado propio en asignaturas a cargo de otros departamentos.
- El aula y la escuela se pueden editar al reportar docencia o después, sin perder las horas. Se corrige el error 404 al acceder a aulas sin coordinador desde Administración.
- **Aulas y fusiones de grupos** permite filtrar por aula y escuela, incluidas las ubicaciones comunes. La opción **No ETSIINF** se adapta al centro de referencia configurado.

### Personal, accesos y tutorías

- Los cargos pueden solaparse y la ficha identifica los periodos coincidentes. Los días repetidos del mismo cargo computan una sola vez. Las categorías profesionales siguen sin admitir solapes. Registrar Dirección o Secretaría como cargo docente no transfiere los permisos del titular.
- Dirección puede eliminar definitivamente una ficha y sus datos vinculados tras confirmar el nombre completo. Se liberan los mandatos afectados. El arranque de pruebas respeta las cuentas eliminadas.
- Los datos básicos pasan al final de las fichas de consulta y edición. Se compactan el formulario personal y la edición de fases. Las contraseñas se gestionan desde **Administración → Accesos**.
- La consulta de tutorías por fecha tiene permisos separados por fase para profesorado y Administración. El listado permite filtrar por docente y horas.

### Instalación y mantenimiento

- El instalador crea su directorio temporal dentro de la operación. El flujo de publicación puede recuperar desde la rama principal una versión etiquetada en un repositorio privado mediante la API autenticada.
- Se actualizan las guías de desarrollo, copias y despliegue y se añade el [informe de seguridad de la aplicación, los proxies y MySQL](doc/informe-seguridad.md).

### Actualización desde 0.1.1

1. Antes de actualizar, guarda una copia de la base de datos y conserva la versión anterior del código. La actualización incluye las migraciones **0032 a 0039**. Las nuevas copias usan el formato **25** y se mantiene la lectura de formatos anteriores.
2. Tras actualizar, revisa los contratos de ayudantes doctores pendientes de clasificar y sus fechas de inicio. Los periodos sin régimen se omiten del cálculo. Comprueba el centro de referencia y los campus pendientes de EID y EPES.
3. En **Administración → General**, comprueba la fuente de TFT y las reducciones activas. Por defecto se usan los TFT del curso anterior y se habilitan las reducciones de tesis y PIE.
4. Revisa los permisos de fase. El acceso del profesorado a TFT y al histórico de tutorías parte desactivado. Administración conserva el acceso a TFT y tiene habilitada por defecto la consulta histórica de tutorías.

## 0.1.1 — 17 de diciembre de 2026

### Profesorado y tutorías

- El profesorado puede consultar el directorio y las fichas docentes en cualquier fase. La consulta de las tutorías del resto se configura por fase y viene desactivada en Edición de asignaturas y activada en las demás fases iniciales.
- Cada modificación de tutorías conserva el horario anterior con fecha y hora. El selector muestra el horario al cierre del día en Madrid. **Ahora** vuelve a la versión vigente.
- Las fichas muestran los cargos y las categorías por fechas, con los periodos actuales destacados. La categoría se calcula a partir del historial y se impiden los solapamientos. Las bajas de acceso se mantienen por separado.

### Administración y navegación

- Dirección y Secretaría pueden programar y cancelar relevos desde el listado de personal y las fichas. El nuevo titular recibe los permisos en la primera petición del día efectivo, sin dejar vacantes ni duplicar titulares.
- **Administración → Accesos** permite crear cuentas administrativas independientes, cambiar sus contraseñas y eliminarlas. También reúne las credenciales personales. La auditoría identifica la cuenta utilizada.
- La cabecera muestra el correo de la sesión, separa el curso de la navegación, destaca la sección activa y pliega el menú en móvil. Se corrige el desplazamiento horizontal al cambiar de pantalla.

### Instalación, correo y pruebas

- El instalador comprueba el acceso a MySQL antes del mantenimiento, mejora la entrada de contraseñas y resume los servicios, archivos y perfil de correo. La opción `--estado` permite revisar una instalación.
- El proxy identifica la etapa de los fallos SMTP sin registrar contraseñas ni mensajes. La prueba local con SQLite guarda los enlaces en `private/correo-previa/capturas/` sin enviar correo real.
- Se actualizan el manual de despliegue y la copia ficticia. La distribución incluye únicamente los dos SVG utilizados por la web.

### Antes de actualizar desde 0.1

1. Guarda una copia de la base de datos. El asistente aplica las migraciones **0029 a 0031**. La vuelta a la versión anterior requiere restaurar la copia previa.
2. Los antiguos alias con contraseña pasan a ser cuentas administrativas independientes. Se conservan las claves vigentes y se invalidan las sesiones de los titulares. **Revisa quién conoce esas claves** porque un relevo ya no las revoca.
3. Revisa las fechas importadas. Las categorías y los cargos directivos parten de un inicio desconocido. Los demás cargos se sitúan en su curso y los del último curso quedan abiertos. El histórico de tutorías comienza con el horario disponible al actualizar.
4. Las copias nuevas usan el formato **18**. Se pueden restaurar copias anteriores. Las cuentas independientes y sus contraseñas permanecen en la instalación de destino.

## 0.1

Primera versión pública de Gestión de Departamentos.
