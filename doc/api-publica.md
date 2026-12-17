# API pública de Gestión de Docencia

La API acepta consultas GET bajo `/api/v1`. La documentación web en `/api/v1/docs` organiza las rutas en paneles desplegables y muestra parámetros, estados y ejemplos JSON. El [contrato OpenAPI](../src/personas/api_publica.openapi.json) se puede descargar desde esa página o en `/api/v1/openapi.json`. En el despliegue, ambas rutas llevan el prefijo `/gestion`. [Especificación OpenAPI](https://spec.openapis.org/oas/v3.1.1.html)

En el desarrollo local con la configuración por defecto, abre `http://127.0.0.1:8000/api/v1/docs`. En cualquier otra instancia, añade `/api/v1/docs` al valor de `DLSIIS_BASE_URL`. El endpoint base `/api/v1/` devuelve en JSON las rutas principales de la instancia. Ambos enlaces están en **Administración → Fases → Publicación en la API** y están disponibles aunque todavía no se publique ningún curso. Después de actualizar código, aplica las migraciones, reinicia el proceso web y ejecuta `collectstatic` si Apache sirve los estáticos.

## Cursos y rutas

Todas las consultas admiten `?curso=202627` para 2026/2027. Si se omite, se usa el curso más reciente cuya fase tiene activada la publicación. Las rutas comparten ese curso por defecto. Para consultar otro curso publicado, indica su código. Una consulta explícita a un curso con el permiso desactivado devuelve 404.

El campo `curso` de cada respuesta correcta contiene el curso que se consultó efectivamente. Por ejemplo, si el curso en preparación es 2027/2028 y el último que terminó es 2026/2027, una consulta sin parámetro devuelve `"curso": "202627"`.

| Ruta bajo `/api/v1` | Contenido |
| --- | --- |
| `/profesores` | Profesorado del Departamento registrado en el curso. En el curso más reciente disponible para la API se incluyen solo las cuentas activas. En años anteriores se aplica la adscripción activa del curso consultado. |
| `/profesores/{id_profesor}` | Nombre, apellidos y tutorías semanales. El ID es la parte de la cuenta institucional anterior a `@upm.es`, por ejemplo `docente.pruebas`. |
| `/profesores/{id_profesor}/asignaturas` | Asignaturas en las que el profesor tiene docencia registrada. Admite `?titulacion=10DE`. |
| `/asignaturas` | Asignaturas en las que participa el Departamento, también cuando coordina otro. Admite `?titulacion=10DE`. |
| `/asignaturas/{id_asignatura}` | Código, nombre, titulación, ECTS, curso del plan, impartición, idiomas y tipo. El ID combina plan y asignatura, por ejemplo `10DE:DE101`. |
| `/asignaturas/{id_asignatura}/profesores` | Profesorado del Departamento con docencia registrada en esa asignatura. |
| `/titulaciones` y `/titulaciones/{id_titulacion}` | Titulaciones con al menos una asignatura incluida en el catálogo público. Cada ficha incluye sus asignaturas. |
| `/titulaciones/{id_titulacion}/asignaturas` | Asignaturas del Departamento de esa titulación. |
| `/titulaciones/{id_titulacion}/profesores` | Profesorado que imparte en esa titulación, una vez por persona. |
| `/titulaciones/profesores` | Profesorado que imparte en las titulaciones publicadas, una vez por persona. Admite `?titulacion=10DE`. |

Los listados del catálogo omiten las asignaturas dadas de baja o con el reporte deshabilitado y las titulaciones ignoradas o dadas de baja. Las relaciones de docencia usan las horas registradas en grupos principales y subgrupos, incluidas las clases compartidas por una unión o una fusión. El profesorado externo, las colaboraciones, las venias y las designaciones de tribunales quedan fuera del listado público de profesorado.

En tutorías, `dia` usa 1 para lunes y 5 para viernes. `inicio` y `fin` son horas locales con formato `HH:MM`. Si el profesor carece de tramos, su ficha devuelve una lista vacía.

## Publicación y prueba

Dirección y Secretaría disponen de **Administración → Fases → Publicación en la API**. La casilla **Publicar curso en la API** se puede activar y desactivar en cada fase y se aplica a todos los cursos que estén en ella. Controla toda la API de datos. Por defecto está desmarcada en **Edición de asignaturas** y **Definición de tribunales**, y marcada en **Carga docente** y **Sólo lectura**.

La API responde con 400 cuando el parámetro de curso es inválido y con 404 cuando el curso o el recurso son inexistentes o están sin publicar. Una colección publicada sin registros devuelve una lista vacía. Los datos se pueden consultar sin sesión.

En el [backup ficticio](../examples/README.md), **Carga docente** y **Sólo lectura** publican todos los conjuntos. **Definición de tribunales** deja la API cerrada. Esto permite probar las respuestas públicas con 2027/2028 y 2025/2026 y comprobar el cierre con 2026/2027.
