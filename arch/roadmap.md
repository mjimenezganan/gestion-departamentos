# Roadmap de Gestión de Docencia del DLSIIS

La primera versión reúne el registro de personal, el catálogo, las fases, los tribunales, las tutorías y la previsión de docencia. La aplicación se prepara para el despliegue. El [alcance funcional](alcance-funcional.md) recoge los requisitos acordados.

## 1. Personal, cargos y autenticación

**Implementado y comprobado en la vista previa local**

- Carga inicial de personal con nombre y apellidos separados, correo institucional, área y categoría cuando corresponde. El PTGAS indicado recibe permisos desde la carga inicial.
- Panel **Personal del Departamento** para administración y **Mi ficha** para el profesorado. Listados completos, ordenación y filtros automáticos. La búsqueda espera un segundo desde la última edición y conserva el foco. La baja de acceso conserva la ficha y su historial.
- Campo de despacho editable e importable en la ficha del profesorado.
- Administración de categorías y áreas, con borrado protegido cuando se usan en una ficha. Cargos ordinarios por curso, asociados a la columna `CARGOS` del Excel y a los anexos I y II del modelo. La coordinación de PIE queda para las reducciones docentes.
- Acceso por enlace de un solo uso, acceso administrativo local, sesiones revocables persistentes y traspaso de los accesos de Dirección y Secretaría a sus nuevos titulares con auditoría nominativa. Hay pruebas automatizadas de caducidad, uso único, protección CSRF, revocación y permisos. El servicio local de correo está implementado para los enlaces de acceso, con configuración SMTP privada y captura de mensajes en desarrollo. [Manual de la primera versión](../doc/primera-version.md)
- El proxy de correo puede consultar las cuentas UPM activas en MySQL con un usuario de solo lectura. Las altas y bajas se administran desde Personal del Departamento. [Configuración del correo](../doc/despliegue-servidor.md#servicio-local-de-correo)
- **Modo profesor** para que Dirección y Secretaría puedan usar la aplicación con los permisos del profesorado sin cambiar de identidad ni de cargo. Las pruebas comprueban los permisos desde el menú y mediante peticiones directas a las acciones administrativas, también al intentar cambiar autorizaciones con una cuenta sin permiso para ello.
- Interfaz de fondo blanco y azules con el logotipo de corchetes rectos para Gestión de Docencia y el símbolo condensado como favicon. Las tres versiones están disponibles en SVG y PNG. [Logotipos](../logo/)
- Escala tipográfica compartida para títulos, tablas, formularios y acciones, a partir del listado de Personal del Departamento. Botones, filtros y cabeceras de tabla con estilos comunes.
- Cabecera, fases y título visibles al desplazarse. Los filtros y las cabeceras de columna permanecen visibles mientras se recorren las filas dentro de cada tabla.
- Los menús de Personal y Docencia se cierran al usar una opción, abrir el otro menú, pulsar fuera o presionar Escape.
- Buzón general de **Incidencias** con acceso desde el sobre de la cabecera. Administración tiene contador en **Inicio** y puede leer y borrar las incidencias desde su pestaña. Junto al sobre, un icono de salida cierra la sesión.

## 2. Coordinadores, tribunales y autorizaciones docentes

**Implementado**

- Carga de tribunales históricos, comisiones y sus integrantes desde los archivos de cada instalación. La [copia ficticia](../examples/README.md) permite ensayar la comparación entre cursos.
- Dos pestañas para tribunales y Comisión. Los tribunales parten de las asignaturas coordinadas, la presidencia corresponde a profesorado interno y la edición de la Comisión se reserva a Administración.
- Filtros de titulación, título, integrantes, asignaturas sin coordinador y tribunales incompletos. Un único selector de ordenación, comparación con el curso anterior y resaltado de asignaturas y puestos que cambian.
- La ficha de tribunal mantiene el título de la herramienta y muestra la asignatura en la cabecera. Los cargos se editan en dos columnas si hay espacio. La ficha incluye el historial de propuestas y designaciones del curso y de hasta los dos cursos anteriores. La importación, el vaciado y el guardado se agrupan en iconos en la parte superior de la edición.
- Botón para copiar las designaciones de otra asignatura del mismo curso. El selector se abre al pulsarlo y permite elegir la titulación y la asignatura por nombre. Los puestos se cargan en el formulario para revisarlos antes de guardar o proponer el cambio.
- Propuestas de cambio por integrantes del tribunal del curso durante **Definición de tribunales**. Cada propuesta muestra las designaciones anteriores y nuevas. El profesorado consulta únicamente sus tribunales, también en Modo profesor. Administración asigna la coordinación inicial, resuelve las propuestas y puede vaciar un tribunal con confirmación e historial.

- Solicitudes de cambio de tribunales. El listado muestra la última solicitud pendiente de cada puesto y la ficha conserva todas con su autor. Administración puede revisar y aceptar las últimas desde una ficha o en bloque desde Tribunales, y rechazar solicitudes pendientes desde la ficha, el historial o en bloque desde la revisión de los tribunales seleccionados.

- **Colaboraciones y Venias** como herramienta de Docencia. Registra solicitudes por asignatura con límites por persona, curso y modalidad. Administración añade solicitudes y aprueba o deniega por lotes desde la misma pantalla. El recuento por asignatura muestra los nombres de solicitantes al pasar el ratón o enfocar. Se conserva la denegación y se admite una nueva solicitud para la misma persona y asignatura. Los listados señalan las pendientes de aprobación UPM. El profesorado consulta todas las solicitudes de los semestres habilitados y **Añadir solicitud** limita el selector a las asignaturas que coordina.
- **Descargar Excel** en Tribunales exporta las designaciones vigentes del curso con una pestaña filtrable y los cambios interanuales en naranja. Incluye los datos académicos y los cuatro puestos, con los mismos permisos de consulta que el listado. Ordena por nombre de titulación y de asignatura. Cada nombre de titulación tiene un fondo pastel estable entre descargas.

## 3. Apertura de curso y propuestas de cambios

**Implementado**

- Inicio con las acciones disponibles según la persona y la fase, menús **Personal** y **Docencia**, selector común y vista previa del nombre durante el alta de un curso.
- Resumen en **Inicio** del curso seleccionado. Administración ve los recuentos de tribunales incompletos y asignaturas sin coordinador. El profesorado ve sus tribunales incompletos y el estado de sus horas de tutoría.
- Borrado definitivo por curso desde **Administración**, con aviso, confirmación por escrito y registro de quién lo ejecutó.
- Fases iniciales **Edición de asignaturas**, **Definición de tribunales**, **Carga docente** y **Sólo lectura**, con permisos configurables por Dirección y Secretaría. También pueden añadir fases, cambiar su orden y delegar al PTGAS el cambio de fase desde las flechas de la cabecera.
- Configuración global de fases, separada de la fase activa de cada curso.
- Pestañas de Administración con permisos configurables por fase, descripciones flotantes y restauración de la configuración por defecto.
- Matriz por fase con permisos de **Profesorado** y **Administración**. Distingue las acciones siempre permitidas, las configurables y las que quedan fuera del ámbito de cada colectivo. Por defecto, el profesorado puede presentar propuestas en **Definición de tribunales** para los tribunales de los que forma parte.
- La búsqueda, los filtros y la ordenación se conservan al abrir una ficha y al volver al listado. Los cambios de fase, las bajas y restauraciones del catálogo y otros cambios explícitos de estado piden confirmación. Tanto al confirmar como al cancelar se vuelve a la herramienta de origen con sus filtros. Las pruebas cubren el regreso a los listados de personal, asignaturas y tribunales y el rechazo de una confirmación obsoleta de cambio de fase.
- Permisos de fase agrupados por herramienta. La edición de Carga docente y la consulta y edición de Colaboraciones y Venias se configuran para S1 y S2. La impartición anual o indeterminada entra en ambos semestres.
- Al crear un curso se copian los cargos, los externos activos y el catálogo activo. La primera fase que habilite la copia, por defecto **Edición de asignaturas**, traslada los tribunales compatibles una vez. Administración también puede sustituir las designaciones importando desde otro curso cuando la fase lo autoriza. Las colaboraciones, las venias y la Comisión se registran para el nuevo curso y se conservan los datos históricos.
- Gestión de titulaciones y asignaturas por curso, con responsabilidad, coordinación, impartición y grupos por período. Administración puede corregir el catálogo en **Edición de asignaturas** y **Definición de tribunales**.
- Importación desde ApiUPM y copia de otro curso, con confirmación de sustitución en **Edición de asignaturas**.
- Filtros de titulación y coordinación, tipos y departamentos editables, y grupos de matrícula en la ficha. Administración puede marcar grupos excluidos. El listado cuenta los incluidos, muestra sus códigos y períodos y avisa cuando faltan grupos o se superan los umbrales configurables por nivel de titulación. Las colaboraciones usan ese mismo recuento. Traslado independiente entre cursos de porcentajes de responsabilidad y marcas de titulaciones ignoradas.
- Búsqueda en **Asignaturas y Titulaciones** por código o nombre sin distinguir tildes ni mayúsculas.
- Columna de departamento responsable con los nombres desplegables y columna de ECTS con el reparto del DLSIIS en una sola línea, en formato `4,5/9 (50%)` cuando corresponde.
- **Administración → General** permite configurar el nombre, las siglas y el código del Departamento. El código identifica al departamento propio en el catálogo y se usa en ApiUPM. La configuración viaja con el bloque de Administración de Backup.
- Las asignaturas de ApiUPM sin responsable quedan de baja y se pueden restaurar. Tutorías y propuestas de tribunales avisan cuando una edición abierta queda invalidada por un cambio de fase o una baja.

## 4. Previsión de docencia y encuestas

**Implementado**

- **Docentes externos** en **Carga docente**. Consulta por curso para el profesorado y alta si tiene edición de docencia habilitada. Administración mantiene las fichas, y los catálogos de escuelas y departamentos se gestionan en **Valores de formularios**. Las fichas registran ambos datos y se incluyen en las copias. Catálogo inicial de 58 departamentos de ApiUPM.
- **Carga docente** guarda horas por docente, clase y subgrupo con historial. Un grupo compartido se edita desde cualquiera de las asignaturas coordinadas que lo integran. La consulta muestra el reparto por grupo de matrícula y los porcentajes de colaboradores, venias y externos. La ficha compara las horas declaradas por departamento con los porcentajes de responsabilidad del catálogo. Los porcentajes externos pueden editarse en el catálogo y van incluidos en las copias del curso.
- **Horas de docencia** abre todos los grupos de la asignatura en bloques compactos. La asignatura se guarda de una vez. Cada grupo permite activar el desdoble, elegir entre dos y cinco subgrupos y anotar las horas de cada docente en una sola fila. La cabecera muestra horas medias por alumno en grupo principal, subgrupos y horas presenciales por ECTS, con avisos por diferencias. Los filtros de Carga docente se muestran en una fila y las filas de Aulas tienen los controles alineados.
- Administración puede deshabilitar y reactivar el reporte de docencia por asignatura. La docencia queda en consulta y se muestra el coordinador en las filas con avisos. Al alternar **Modo profesor**, se conserva la herramienta o pestaña accesible con los permisos resultantes.
- Cada grupo de clase permite importar la docencia guardada de otro grupo de la asignatura o buscar el origen por curso, titulación, asignatura y grupo. El selector muestra los orígenes accesibles aunque aún estén sin horas e indica el curso y el total de horas guardadas de cada grupo. Importar y borrar se aplican al guardar y se someten a los permisos y las validaciones de docencia. El filtro **Horas/ECTS** incluye las asignaturas completadas.
- **Aulas y fusiones de grupos** abre por defecto y reúne la declaración de aulas y las uniones desde la semana 1. Las uniones tienen nombre y numeración por curso. Sus grupos de matrícula quedan debajo de la clase compartida. Al marcar una clase, Administración ve todas las de su coordinación. Las clases de periodos incompatibles aparecen en gris y quedan fuera de la selección.
- La misma pestaña permite fusionar durante el semestre desmarcando **Desde el inicio de las clases**. Admite dos o más clases de la misma coordinación y semestre de la semana 2 a la 15, con una clase de destino y un aula común que se registra de forma independiente. En fusiones se pueden combinar clases anuales e indeterminadas. Las clases fusionadas quedan fuera de nuevas fusiones. Se valida el tramo previo de cada clase que se traslada, las 12 h/ECTS y las horas de colaboración o venia por asignatura.
- Las uniones desde el inicio se pueden seleccionar de nuevo. Una nueva unión reúne todas sus matrículas. Una fusión durante el semestre conserva las clases anteriores y muestra las matrículas de sus uniones en un tercer nivel.
- **Horas de docencia** muestra las horas declaradas por ECTS y alumno, con un intervalo si difieren entre grupos o subgrupos. Resalta la falta de datos y muestra bajo las horas los desvíos respecto a los límites. Ofrece a Administración filtros de ausencia de horas y de valores inferiores a 8 o superiores a 12 h/ECTS por alumno. El Excel para preparar la carga en Apolo y la vista por titulación y asignatura comparten el reparto por grupo de matrícula, modalidad y tipo de hora. El Excel alterna blanco y gris por asignatura y usa el mismo color pastel por titulación que la exportación de tribunales. La integración con Apolo queda pendiente de validar con sus formatos.
- Deshacer una agrupación pide confirmación y conserva la docencia. En una unión desde el inicio se copia la declaración a cada grupo si respeta los límites. En una fusión durante el semestre se mantienen las horas de cada clase y se avisa de las posibles horas pendientes de las clases que se trasladaban. **Sólo lectura** bloquea cualquier cambio en Carga docente, incluida Administración.
- **Cotejo con Apolo** permite a Administración adjuntar juntos CSV de grado y máster o una descarga parcial. Filtra los grupos por asignatura, titulación y error. Explica los avisos al filtrarlos, admite ignorar en bloque las asignaturas visibles sin matrícula y presenta las diferencias de docencia en bloques plegables por asignatura. Permite ignorar asignaturas sin matrícula y titulaciones completas si el cotejo acredita la ausencia de matrícula en todas sus asignaturas. Contrasta los grupos y las horas totales por docente contra el catálogo y el reparto local, señala las asignaturas que Apolo incluye en otro plan y distingue las autorizaciones pendientes.
- Inicio indica las asignaturas coordinadas con carga pendiente. Las copias del curso incluyen grupos de clase, fusiones, desdobles y horas.

- El Departamento ha completado el catálogo y los porcentajes de responsabilidad y ha probado desdobles con datos reales. La copia de Todo preparada por el Departamento será el punto de partida de producción.
- El Excel de horas de docencia sirve de listado de profesorado por asignatura y grupo para las encuestas.

**Pendiente**

- Investigar cómo subir automáticamente la docencia a Apolo. El envío debe admitir solo las colaboraciones o venias aprobadas por la UPM.

## 5. Carga docente y evolución del registro de personal

**Pendiente**

- Calcular el índice de docencia por profesor y curso. Revisar la figura y su fecha de alta cuando proceda, el máximo semanal, las reducciones, PIE, los cargos y los demás ajustes definidos por el Modelo de Estimación de la Actividad de los Departamentos. El PDF está en `datos-privados/`; queda por organizar la normativa del módulo y concretar las reglas de cálculo.
- Incorporar unidades docentes, pertenencia opcional a grupos y unidades de gasto. Concretar las relaciones de estas últimas con el profesorado y las unidades docentes.
- Ampliar el registro de cargos y actividades con altas, bajas, fechas efectivas e historial consultable. Permitir cargos de representación propios del Departamento sin efecto sobre la carga docente.

## 6. Horarios de tutorías

**Implementado**

- Listado administrativo de horarios presenciales del profesorado en activo, con acceso a la edición por persona cuando la fase lo autoriza. Las bajas se retiran de la herramienta y conservan sus horarios registrados. **Sólo lectura** conserva la consulta.
- Edición del horario semanal por tramos y guardado conjunto. El profesorado ve el total y solo puede guardarlo si completa 6 horas, o 4 en la categoría Ayudante. Administración puede guardar totales distintos con aviso.
- Carga del horario de la misma persona desde otro curso, con revisión y guardado mediante el formulario habitual.
- Importación inicial de tramos de tutoría por curso que conserva los horarios ya registrados.

**Pendiente**

- Integrar la API pública de tutorías en la web del Departamento cuando esté definida esa parte de la web.

## Futuro · Seguimiento de Carga docente y cotejo con Apolo

- Está resuelto el seguimiento mediante el filtro **Horas/ECTS**, la exclusión de asignaturas del reporte, el cotejo con Apolo y el informe A/B por grupo y docente. El catálogo incorpora los grupos PARS y las exclusiones revisadas.
- Queda en estudio cómo contabilizar las asignaturas anuales e indeterminadas en el seguimiento por semestre.

## API pública del Departamento

- **Implementado** — API de consulta por curso con profesorado, tutorías, titulaciones, asignaturas y relaciones a partir de la docencia registrada. Incluye identificadores públicos, filtro por titulación y documentación web con ejemplos obtenidos del contrato OpenAPI. [API pública](../doc/api-publica.md)
- **Implementado** — Un único permiso de publicación editable por fase. La API solo admite GET y elige por defecto el último curso publicado. La publicación está activada inicialmente en Carga docente y Sólo lectura. Las pruebas cubren cambios de fase, acceso directo, restauración de la configuración y exclusiones del catálogo.
- **Pendiente** — Validar las rutas en el servidor bajo el prefijo de despliegue y conectarlas a la web del Departamento para publicar los horarios de tutorías.

## Reutilización por otros departamentos

- **Implementado** — La identidad del Departamento se configura por instalación en **Administración → General** y viaja con la copia de Administración. Su código se usa en ApiUPM y para identificar las asignaturas propias.

## Futuro · Recordatorios

- Enviar recordatorios por correo sobre datos pendientes, como aulas, carga docente y tutorías. Incorporar el envío manual por Administración y el automático, con criterios por curso y fase. Definir destinatarios, calendario y plantillas al concretar la herramienta.

## Despliegue en el servidor

- Validar el contenedor con Python 3.12 y MySQL 8.0.46 y hacer pruebas de aceptación en el servidor. [Guía de despliegue y actualizaciones](../doc/despliegue-servidor.md)
- Modificar los scripts de copia y de restauración del servidor para incluir la base MySQL de Gestión de Docencia. Ensayar la restauración en una base aislada.
- **Preparado** — Copia completa ficticia y reproducible para aceptación, con tres cursos consecutivos, personal y casos de cada herramienta. La primera carga de producción se hará con el ZIP de Todo que entregue el Departamento. [Datos de prueba](../examples/README.md)

## Copias temporales de la aplicación

- **Implementado** — **Administración → Backup** crea y restaura ZIP de los bloques marcados. Personal, Administración, todos los cursos o cursos concretos se pueden combinar o guardar por separado. La configuración de Administración, incluidas las fases y los permisos, se guarda y restaura desde esa pestaña. El alcance se ve en el nombre y en el listado. La carpeta `backup/` se organiza por fecha y admite un enlace simbólico en su raíz. Antes de cambiar de fase se guardan una copia global y otra del curso. [Guía de copias](../doc/copias-de-la-aplicacion.md)
- **Verificado** — Los ZIP que incluyen un curso recuperan aulas, matrículas, nombres y contador de uniones, fusiones con varias clases, semanas, horas y desdobles, y el historial del curso. Los filtros y la selección momentánea de la tabla son estados de interfaz.
- **Pendiente** — Ampliar y versionar las copias cuando se incorpore el índice de docencia. Verificar de nuevo el ciclo de exportación y restauración con los nuevos modelos en la instancia de aceptación.

- **Implementado** — El listado de Backup admite filtros por contenido y fechas. Dirección y Secretaría pueden descargar ZIP, subir copias compatibles y borrar una selección individual o todas las copias del listado filtrado tras confirmar.

## Material disponible

- **Aceptación** — Copia ficticia y generador en [examples/](../examples/README.md).
- **Departamento** — Excel, PDF, CSV y JSON de referencia en `datos-privados/`. La copia real de Todo se trasladará por un canal privado durante el despliegue.
