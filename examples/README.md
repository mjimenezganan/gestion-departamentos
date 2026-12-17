# Datos ficticios de aceptación

[backup-prueba-completo.zip](backup-prueba-completo.zip) es una copia de **Todo** con Personal, Administración y los cursos 2025/2026, 2026/2027 y 2027/2028. Se puede subir y restaurar desde **Administración → Backup** en una instancia de pruebas o cargar desde consola en una base recién migrada. La restauración completa sustituye los cursos del destino. Usa una base dedicada al ensayo y correo en modo captura.

| Curso | Fase | Casos para probar |
| --- | --- | --- |
| 2025/2026 | Sólo lectura | Comparar el catálogo y los tribunales históricos. **Sistemas heredados** está presente y el tribunal de **Redes de sistemas** conserva un integrante dado de baja. |
| 2026/2027 | Definición de tribunales | **Observabilidad de servicios** aparece con el tribunal incompleto. **Redes de sistemas** cambia de vocal y tiene una propuesta pendiente. |
| 2027/2028 | Carga docente | **Sistemas heredados** deja de aparecer. **Redes de sistemas** y su equivalente PARS comparten dos uniones que se fusionan entre sí en la semana 5. El grupo de destino se divide en dos subgrupos de 12 horas por alumno. |

Las fichas docentes incluyen la categoría inicial sin fecha de inicio conocida. Dirección y Secretaría tienen nombramientos visibles y el docente de pruebas tiene un cargo de subdirección.

Los grados tienen grupos como `4F1M`, `5S2T-B` y `4F1MPARS`. En el máster, **Proyectos de sistemas** tiene el grupo `1` y excluye `P2S`. Incluye docencia de un colaborador predoctoral aprobado por la UPM. La colaboración posdoctoral y la venia muestran las otras dos etapas de aprobación. Hay tutorías, cargos de Dirección y Secretaría, PTGAS, Comisión Asesora, un docente externo, una cuenta dada de baja y una incidencia. Las cuentas de acceso y el correo de captura se describen en el [manual de la primera versión](../doc/primera-version.md#ensayo-con-la-copia-ficticia).

El ejemplo permite consultar la [API pública](../doc/api-publica.md) en los cursos en **Carga docente** y **Sólo lectura**. El curso en **Definición de tribunales** sirve para comprobar que una fase puede mantener la publicación cerrada.

Para regenerar el ZIP con el entorno virtual del proyecto:

```bash
.venv/bin/python examples/generar_backup_pruebas.py
```

El [generador](generar_backup_pruebas.py) usa una base SQLite en memoria y el mismo exportador que la aplicación. El ZIP registra la fecha de generación. Las fuentes reales se custodian localmente en `datos-privados/`.
