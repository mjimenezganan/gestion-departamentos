# Historial de cambios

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
