# ADR 003. Evaluación de documentos JSON como persistencia operativa

**Estado** — Migración de la persistencia aplazada. La persistencia acordada en el [ADR 002](adr-002-persistencia-y-operacion.md) sigue vigente. La estructura JSON se aplica a los ZIP de la [herramienta Backup](../doc/copias-de-la-aplicacion.md).

## Propuesta

Organizar el contenido en un JSON por herramienta y ámbito. Las pestañas son secciones del mismo documento. El personal y los valores reutilizables se guardan una vez. Los documentos por curso los referencian por identificador estable.

```text
datos/
  personal.json
  administracion.json
  cursos/
    2025-2026/
      administracion.json
      tutorias.json
      asignaturas-y-titulaciones.json
      coordinadores-y-tribunales.json
    2026-2027/
      administracion.json
      tutorias.json
      asignaturas-y-titulaciones.json
      coordinadores-y-tribunales.json
```

- **Personal global** conserva las fichas, colectivos y bajas. **Administración global** mantiene las fases, los catálogos comunes y la titularidad vigente de Dirección y Secretaría. **Administración del curso** guarda su fase activa, los cargos anuales por referencia y el estado de la apertura del curso. La ficha de personal muestra esos cargos al seleccionar el curso.
- **Asignaturas y Titulaciones** agrupa sus dos pestañas con códigos, grupos, responsabilidad, coordinación y bajas. **Coordinadores y Tribunales** agrupa designaciones, propuestas, Comisión y docentes externos. Los tribunales referencian la titulación, la asignatura y las fichas de sus integrantes. Las tutorías referencian al docente. **Carga docente** tendría su propio documento cuando se implemente.
- Usar identificadores estables de personas, códigos académicos que conserven sus ceros iniciales y documentos con versión de esquema y revisión. Una copia de curso incluye los documentos del curso y la información necesaria para resolver sus referencias globales. La importación debe avisar de conflictos de identidad o de catálogo antes de aplicar cambios.
- Mantener fuera de ese árbol los secretos SMTP y de la aplicación y fuera de los archivos de intercambio las credenciales locales, sesiones, enlaces de acceso y límites de intentos. Si se elimina toda base de datos, ese estado técnico también necesita persistencia privada con caducidad y revocación en servidor. La auditoría debe conservar la relación entre cada operación y la persona que la ejecutó. [Sesiones en Django](https://docs.djangoproject.com/en/5.2/topics/http/sessions/)

## Qué cambia respecto a la aplicación actual

El tamaño de los datos favorece documentos pequeños y legibles. El coste está en coordinar las escrituras. Django usa el ORM para autenticación, permisos efectivos, auditoría y consultas. Algunas operaciones dependen de transacciones y bloqueos para mantener consistentes varios registros.

| Operación | Garantía que necesita el diseño JSON |
| --- | --- |
| Guardar tutorías, editar tribunales o cambiar un valor compartido | Conservar las actualizaciones de dos peticiones concurrentes y detectar formularios abiertos con una revisión anterior. |
| Importar el catálogo y volver a vincular tribunales | Publicar catálogo y referencias como una sola revisión. Si falla, recuperar el estado anterior completo. |
| Crear, borrar o restaurar un curso | Mantener juntos el estado del curso, sus documentos y la auditoría. La restauración debe validar referencias y preservar el resto de cursos. |
| Traspasar un cargo o consumir un enlace | Hacer efectivo un solo consumo, actualizar el titular y revocar accesos anteriores incluso entre procesos y tras reiniciar. |

Para JSON operativo, usar almacenamiento local privado fuera del directorio público. Los procesos deben coordinar las escrituras con un bloqueo compartido y comprobar la revisión leída antes de guardar. Mantener en memoria los datos validados es posible si cada proceso comprueba qué revisión está vigente. Cargar una sola vez al arrancar dejaría a distintos procesos de Gunicorn con datos desactualizados.

Escribir primero en un fichero temporal y sustituirlo de forma atómica protege un único documento. Para operaciones que afectan a varios, se puede preparar una generación completa y publicar su manifiesto al final. Los lectores usarían la misma generación durante toda la petición. Hay que prever la recuperación tras cortes, la sincronización a disco, la validación del esquema, las copias coherentes y el registro de auditoría. [Operaciones de sustitución y sincronización de Python](https://docs.python.org/3.12/library/os.html#os.replace)

## Comparación y propuesta de validación

| Opción | Cuándo encaja | Coste para Gestión de Docencia |
| --- | --- | --- |
| **MySQL y paquetes JSON por herramienta** | La prioridad es poder leer, archivar, transportar y restaurar cursos. | Conserva las transacciones, el acceso y el funcionamiento actual. Requiere diseñar la exportación e importación con referencias verificadas. |
| **SQLite local y los mismos paquetes JSON** | La prioridad es evitar operar un servicio MySQL propio y se desplegará una sola instancia en un único servidor. | Reutiliza el ORM y las sesiones. Hay que probar la concurrencia y revisar las operaciones que hoy se apoyan en bloqueos de fila. SQLite admite un escritor a la vez. [Usos de SQLite](https://www.sqlite.org/whentouse.html) |
| **JSON para datos académicos y base local para acceso** | Los JSON deben ser la fuente operativa de cada herramienta y se quiere conservar el sistema de acceso de Django. | Hay dos almacenes. Los cambios que cruzan datos académicos, permisos y auditoría necesitan reglas explícitas de consistencia. |
| **Todo en archivos** | Es requisito eliminar por completo la base de datos. | Implica adaptar acceso, sesiones y permisos además de la persistencia académica, y comprobar consistencia con varios procesos. Uno por herramienta es una buena división para los datos académicos. El estado técnico privado requiere su propio almacenamiento. |

**Recomendación de la evaluación.** Empezar por el formato por herramienta y probar el ciclo de exportar, importar y volver a exportar un curso cerrado en una instancia desechable. Si se necesita que los JSON sean la fuente operativa, ensayar primero **Tutorías** y después una operación que cambie más de un documento, como la sustitución del catálogo con revinculación de tribunales. La decisión de migrar depende de que pasen las pruebas de restauración, concurrencia, caída durante una escritura, revisión desactualizada y revocación de accesos.
