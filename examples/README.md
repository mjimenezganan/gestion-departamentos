# Datos ficticios de aceptación

La [copia completa de prueba](backup-prueba-completo.zip) incluye Personal, Administración y tres cursos. Todos los datos son ficticios. El formato 28 requiere una instalación con la migración `0044_reparto_docente` aplicada.

**Restaurar una copia de Todo sustituye los cursos del destino.** Utiliza una instancia de pruebas con correo en modo captura. Puedes subir el ZIP en **Administración → Backup** o cargarlo en una base recién migrada. El [manual](../doc/primera-version.md#ensayo-con-la-copia-ficticia) explica ambos procedimientos y las cuentas de prueba. El ZIP no contiene contraseñas.

## Por dónde empezar

| Curso | Fase | Casos para probar |
| --- | --- | --- |
| 2025/2026 | Sólo lectura | Compara el tribunal de Redes de sistemas, que conserva a un docente de baja, con el del curso siguiente. Dirección tiene la responsabilidad de la previsión de DE401. |
| 2026/2027 | Definición de tribunales | Revisa la propuesta de cambio de vocal en DE101, el tribunal sin suplente de DE103 y las solicitudes de colaboración y venia. Puedes importar el profesor responsable de DE401 desde 2025/2026. |
| 2027/2028 | Carga docente | Edita grupos, aulas y horas. El grupo de tarde de DE103 sigue sin carga. Sistemas heredados (DE102), con reporte deshabilitado en los cursos anteriores, ya no figura en el catálogo. |

## TFT, tesis y capacidad docente

La copia activa **Datos reales del curso actual**. Al cambiar de curso se muestran los trabajos de ese curso. En cada uno hay cuatro TFG de 12 ECTS y un TFM de 24 ECTS.

| Trabajo | Estado | ECTS computados para Docente de Pruebas |
| --- | --- | ---: |
| Monitor de redes | Finalizado | 12 |
| Intérprete de expresiones | Aprobado, codirigido con Dirección | 6 |
| Pruebas de aplicaciones web | Pendiente de aprobación | 0 |
| Mapa de servicios | No presentado, a cargo de Secretaría | 0 |
| Planificación de sistemas distribuidos | TFM finalizado, codirigido con Secretaría | 12 |

En **Mi ficha** de `docente.pruebas@upm.es` puedes comprobar los **30 ECTS y 1,25 h semanales**. Administración puede revisar dos tutorías doctorales que empiezan en septiembre y diciembre. Si cambias la fuente de TFT en **Administración → General**, aparecen dos registros de Apolo del curso anterior, uno de ellos pendiente de asociar.

En 2026/2027, Docente de Pruebas cumple 24 meses de contrato LOU el 1 de enero de 2027 y su máximo pasa de 6 a 8 h semanales. Tiene una subdirección y coordina un PIE. Secretaría participa en un PIE con financiación externa. Dirección y Secretaría tienen mandatos de acceso.

## Asignaturas y horas declaradas

- **Redes de sistemas (DE101) y PARS (DE201)** comparten dos uniones de grupos de matrícula. En la semana 5 se fusionan en el aula LAB-DE03 de ETSISI, fuera del campus de referencia. El destino registra 42 h comunes y dos subgrupos de 12 h, uno con profesorado externo. El origen tiene 12 h anteriores a la fusión.
- **Proyectos de sistemas (DE301)** tiene 30 h de Secretaría, 12 h del profesor predoctoral y 12 h de un colaborador predoctoral aprobado por la UPM. El grupo P2S está excluido. Una colaboración posdoctoral espera aprobación de la UPM y una venia espera aprobación del Departamento.
- **Observabilidad de servicios (DE103)** tiene dos grupos desde 2026/2027. El de mañana tiene 48 h de Dirección y 6 h de una venia aprobada tras una primera solicitud denegada.
- **Computación interdisciplinar (DE401)** la coordina D520. El Departamento asume el 50 % de 6 ECTS. Los dos grupos de ETSISI tienen 18 h cada uno. En 2026/2027, las 18 h de Docente de Pruebas computan como 27 por el cambio de centro y campus.
- **Fundamentos de electrónica (DE402)** corresponde a D540. La responsabilidad local es cero. Permite probar el filtro de asignaturas sin horas asignables.

## Personal, tutorías y API

Las fichas incluyen despachos, unidades docentes, grupos y unidades de gasto. Docente de Pruebas pertenece a Programación y al grupo Compiladores, con gasto en Ingeniería de Software. El profesor predoctoral tiene 4 h de tutoría previstas y 2 h de máximo docente.

En 2026/2027, filtra los horarios por exceso (Dirección, 7 h), defecto (Secretaría, 5 h) o cero horas (Predoctoral). Docente de Pruebas tiene 6 h. Con permisos de Administración, consulta el 4 de octubre de 2026 y compara los tramos con los registrados el día 5.

También hay una Comisión Asesora, PTGAS autorizado y una incidencia. La [API pública](../doc/api-publica.md) publica los cursos en Carga docente y Sólo lectura. El curso en Definición de tribunales permanece cerrado a la API.

## Regenerar y comprobar

Desde la raíz del proyecto, ejecuta el [generador](generar_backup_pruebas.py) y las pruebas de restauración y API.

```bash
.venv/bin/python examples/generar_backup_pruebas.py
.venv/bin/python src/manage.py test personas.tests.CargaInicial personas.test_api_publica
```

El generador utiliza SQLite en memoria y el exportador de la aplicación. Valida las horas de todos los grupos antes de exportar. Los documentos de datos son reproducibles y el manifiesto registra la fecha de generación.
