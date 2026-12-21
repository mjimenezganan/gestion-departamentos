# Seguridad del servicio de Gestión de Docencia del DLSIIS

**Informe técnico · 21 de diciembre de 2026 · Revisión del código `9eb528a`**

## Resumen ejecutivo

El diseño concentra la entrada web en Apache mediante HTTPS. La aplicación Django y el proxy de correo se ejecutan con usuarios distintos y escuchan únicamente en la interfaz local. El navegador recibe páginas generadas por Django y nunca necesita credenciales de MySQL ni de correo. El proxy de correo solo admite solicitudes de envío de enlaces de acceso, comprueba los destinatarios y mantiene las credenciales SMTP separadas de la web.

El Departamento confirma que **MySQL escucha solo en localhost y comparte instancia con otros servicios departamentales**. Esto restringe el acceso directo desde la red. Dentro del servidor, el aislamiento depende de los permisos de cada cuenta y de la separación de los datos. Una avería, una actualización o una saturación de MySQL puede afectar a varios servicios.

El informe distingue el código revisado, la configuración que instala el proyecto y los datos comunicados sobre el servidor. No se ha inspeccionado la máquina de producción. Para acreditar el estado efectivo del servicio faltan, en particular, las evidencias de parches instalados, permisos reales de MySQL, configuración HTTPS y recuperación de copias.

## 1. Arquitectura y límites de acceso

```text
Navegador de la persona usuaria
    │ HTTPS
    ▼
Apache · proxy inverso del Departamento
    ├── /gestion/static/  →  CSS, JavaScript e imágenes
    └── /gestion/         →  Gunicorn + Django · 127.0.0.1:8001
                              ├── MySQL local → datos de Gestión
                              └── POST local autenticado
                                    ▼
                              Proxy de correo · 127.0.0.1:8765
                                ├── MySQL local → vista de cuentas activas
                                └── SMTP con TLS → servidor de correo
```

Las dos consultas MySQL llegan a la misma instancia. La configuración de Apache publica la web y los recursos estáticos. El proxy de correo carece de ruta pública. Las conexiones HTTP internas viajan por la interfaz local sin TLS, por lo que la seguridad del propio servidor y de los demás procesos que aloja forma parte del modelo de confianza.

### Entrada HTTPS y proxy inverso

El VirtualHost de Apache gestiona el certificado y termina la conexión HTTPS. El fragmento de Gestión conserva el nombre del servidor solicitado y sobrescribe las cabeceras que comunican a Django el protocolo y la dirección del cliente. Esto permite aplicar los límites de acceso por origen sin aceptar directamente el valor que envíe el navegador. La aplicación solo usa la cabecera de dirección real si la conexión llega desde la interfaz local y está habilitado el modo proxy.

Apache sirve directamente los estáticos recopilados en un directorio dedicado, con el listado de directorios desactivado y sin admitir cambios mediante archivos `.htaccess`. El resto de peticiones de Gestión pasa a Gunicorn, configurado con dos procesos de trabajo. Los archivos de configuración, las copias y el código Python quedan fuera del directorio de estáticos.

En producción, Django desactiva la depuración, limita los nombres de servidor aceptados al configurado, redirige a HTTPS y exige una URL pública HTTPS y una clave de aplicación de al menos 50 caracteres. La confianza en la cabecera de protocolo requiere mantener Gunicorn aislado y conservar la sobrescritura de cabeceras en Apache.

Fuentes del proyecto · [Apache](plantillas-servidor/dlsiis-gestion.inc) · [Unidad web](plantillas-servidor/dlsiis-gestion.service) · [Configuración Django](../src/gestion/settings.py)

### Interfaz web y autorización

Django construye el HTML en el servidor mediante plantillas con escape automático por defecto. Los estilos y scripts se sirven desde el propio sitio. JavaScript mejora los formularios y actualiza listados mediante peticiones al servidor. Por ejemplo, al filtrar una tabla, el navegador solicita de nuevo la vista y sustituye los resultados con el HTML recibido.

| Control | Aplicación práctica |
| --- | --- |
| Permisos | Django comprueba la identidad, el perfil, el curso, la fase y la relación con el registro según la operación. Las comprobaciones también se aplican al solicitar directamente una URL. El modo profesor reduce los permisos efectivos de la sesión. |
| Cambios de datos | Los formularios de modificación utilizan POST y protección CSRF frente a envíos iniciados desde otros sitios. Las operaciones sensibles vuelven a comprobar permisos y estado. En operaciones relacionadas se emplean transacciones y bloqueos para evitar cambios parciales o concurrentes. |
| Contenido del navegador | La política CSP restringe por defecto los recursos y formularios al mismo origen, prohíbe objetos incrustados, impide cambiar la URL base y evita que se enmarque la página. La política de referencia limita el envío de la URL a peticiones del mismo origen. |
| Sesiones | La sesión se renueva al entrar y tiene un vencimiento de siete días. En producción, la cookie de sesión usa Secure, HttpOnly y SameSite=Lax. La cookie CSRF usa Secure. Al publicar bajo /gestion/, ambas tienen nombres propios y se acotan a esa ruta. |
| Publicación | La [API pública](api-publica.md) admite consultas GET. La fase determina qué cursos se publican. Una solicitud explícita de un curso cerrado devuelve 404. Conviene revisar los datos visibles antes de habilitar una fase. |

**Límite del aislamiento web.** Si otras aplicaciones comparten protocolo, dominio y puerto, el navegador las considera del mismo origen aunque estén en rutas distintas. Los nombres y rutas de las cookies evitan colisiones, pero la seguridad de las demás aplicaciones del mismo origen también importa. Si se requiere aislamiento entre ellas, conviene valorar un nombre de servidor exclusivo.

Fuentes del proyecto · [Política del navegador](../src/gestion/middleware.py) · [Filtros de la interfaz](../src/personas/static/personas/listados.js) · [Control de fases](../src/personas/fases.py)

## 2. Proxy de correo y acceso al servicio

El proxy de correo es un proceso Python independiente administrado por systemd. Su función es enviar un mensaje de acceso con formato predefinido. La web conoce una clave compartida con este proceso. Solo el proceso de correo necesita la contraseña SMTP.

1. **Solicitud.** La web responde de forma uniforme a solicitudes de correo válidas para evitar revelar qué cuentas existen. Limita los intentos y tramita el envío en segundo plano con una cola acotada. Comprueba que la persona está activa y excluye las cuentas administrativas independientes.
2. **Creación del enlace.** Django genera un valor aleatorio de 32 bytes. Guarda en la base de datos su huella SHA-256 y una caducidad de 30 minutos. Si el proxy no confirma el envío, la web elimina la huella correspondiente.
3. **Petición interna.** El proxy solo procesa POST a `/acceso` con una clave Bearer que compara en tiempo constante. Exige JSON de hasta 1.024 bytes con dos campos, destinatario y código de acceso. Valida el formato del código. La web no puede elegir el asunto, el cuerpo, el remitente ni el dominio del enlace en esa petición.
4. **Autorización del destino.** En el perfil de producción, el proxy comprueba el dominio UPM y consulta mediante SQL parametrizado una vista que solo devuelve direcciones UPM activas y excluye las cuentas administrativas independientes. Si no puede verificar el directorio, suspende el envío. El perfil de pruebas con redirección es incompatible con la consulta MySQL.
5. **Entrega.** El proxy construye el enlace a partir de la URL HTTPS configurada. El envío real exige habilitación expresa, TLS directo o STARTTLS y verificación del certificado. Los diagnósticos SMTP indican etapa, tipo de error y código cuando existe, omitiendo el texto del proveedor que podría contener datos personales.
6. **Confirmación.** El código viaja tras el signo `#` del enlace, por lo que queda fuera de la petición HTTP inicial y de su ruta en los registros de acceso. El script lo retira de la barra de direcciones y permite confirmarlo por POST con protección CSRF. Django comprueba de nuevo la cuenta y consume el código en una transacción. Un segundo uso falla.

| Límite | Por origen | Por cuenta o destino |
| --- | ---: | ---: |
| Solicitud de enlace, cada 15 minutos | 40 | 4 |
| Confirmación de enlace, cada 15 minutos | 60 | — |
| Contraseña administrativa, cada 15 minutos | 30 | 6 |
| Correo saliente, por hora | 50 en total para el servicio | 4 |

Los tres primeros límites se aplican en Django. La última fila refleja las cuotas configurables de la plantilla del proxy. El proxy conserva sus contadores en una base SQLite privada, independiente de MySQL. La separación limita el uso del correo y protege la credencial SMTP. El acceso por enlace sigue dependiendo de la seguridad del buzón de la persona destinataria.

El acceso por contraseña se reserva a cuentas con permisos de administración. Django prioriza Argon2 y admite PBKDF2. Los validadores configurados exigen un mínimo de 14 caracteres y comprueban similitud con datos personales, contraseñas comunes y claves exclusivamente numéricas. La aplicación registra acciones relevantes, entre ellas el acceso local y los cambios de fase.

Fuentes del proyecto · [Proxy de correo](../src/correo_local.py) · [Perfil de producción](plantillas-servidor/correo-smtp-produccion.example.json) · [Acceso y límites](../src/personas/views.py) · [Gestión de enlaces](../src/personas/seguridad.py) · [Confirmación en el navegador](../src/personas/static/personas/enlace.js)

## 3. MySQL compartido y separación de credenciales

El instalador prevé una base lógica propia de Gestión dentro del MySQL departamental. La escucha local y las cuentas restringidas a localhost se complementan. La primera limita la conectividad y las segundas determinan qué puede hacer cada servicio.

| Componente | Recursos y permisos previstos |
| --- | --- |
| Web | El usuario Linux `dlsiis-gestion` ejecuta Gunicorn. Su cuenta MySQL recibe permisos de lectura, escritura y cambios de estructura sobre la base de Gestión, incluidos ALTER y DROP para migraciones. |
| Correo | El usuario Linux `dlsiis-correo` ejecuta el proxy. Su cuenta MySQL recibe SELECT sobre la vista `dlsiis_correo.cuentas_activas`. El instalador no le concede lectura general de las tablas de personal o docencia. |
| Configuración | El instalador crea los archivos de entorno con permisos 0600 y el perfil SMTP con 0640, propiedad de root y grupo del proxy. El directorio de cuotas de correo y el de copias de la aplicación usan 0700. |

**Prioridad de revisión.** Comprobar los permisos efectivos de las cuentas ya existentes. Conceder permisos mediante el instalador no elimina privilegios anteriores. Confirmar que las aplicaciones departamentales utilizan credenciales distintas y que ninguna tiene acceso innecesario a esquemas ajenos. Separar en el futuro la cuenta de migraciones de la de ejecución reduciría el impacto de una incidencia en la web. Coordinar las restauraciones para evitar sobrescribir otras bases de la instancia.

Fuentes del proyecto · [Vista y permisos de correo](plantillas-servidor/correo-cuentas-mysql.sql) · [Unidad de correo](plantillas-servidor/dlsiis-correo.service) · [Instalador](../src/operacion/instalar-servidor.sh)

## 4. Versiones, actualizaciones y recuperación

| Componente | Referencia disponible | Alcance de la evidencia |
| --- | --- | --- |
| Ubuntu Server | 24.04 LTS, amd64 | Servidor comunicado en el ADR de operación |
| Apache | 2.4.58-1ubuntu8.21 | Revisión comunicada del paquete Ubuntu |
| MySQL | 8.0.46-0ubuntu0.24.04.6 | Revisión comunicada de la instancia compartida |
| Python | 3.12 | Versión del servidor y del entorno virtual que crea el instalador. Falta confirmar el parche exacto. |
| Django | 5.2 LTS, desde 5.2.8 y anterior a 5.3 | La revisión local comprobada es 5.2.20. Confirmar la instalada en el servidor. |
| Gunicorn | Desde 23 y anterior a 27 | Intervalo admitido por el proyecto |

**Sistema operativo.** La política acordada es mantener al día los paquetes de seguridad de Ubuntu. El instalador actualiza el índice de APT e instala las dependencias necesarias. Esto no acredita una actualización integral ni la ejecución periódica de parches. Revisar la configuración y los registros de [actualizaciones automáticas de Ubuntu](https://ubuntu.com/server/docs/how-to/software/automatic-updates/), los reinicios pendientes y los [avisos de seguridad de MySQL para Ubuntu](https://ubuntu.com/security/notices?package=mysql-8.0). Coordinar cualquier interrupción con los demás servicios.

**Aplicación.** El proyecto utiliza un entorno virtual. El instalador ejecuta `pip install -r requirements.txt`, `pip check` y `manage.py check --deploy`. Una versión ya instalada que satisface el intervalo puede mantenerse. Hay que comprobar expresamente los parches de Django y las demás dependencias, probarlos en aceptación y registrar las versiones resultantes. La [tabla oficial de Django](https://www.djangoproject.com/download/) sitúa el fin del soporte extendido de la rama 5.2 LTS en abril de 2028.

**Continuidad.** El procedimiento activa el mantenimiento, devuelve 503 a peticiones externas y detiene los servicios de Gestión antes de sustituir el código. Conserva el código previo, el inventario de paquetes y un volcado de la base de Gestión si existe. Comprueba la integridad del archivo comprimido antes de continuar. Ante un fallo mantiene el servicio en mantenimiento. Las unidades de systemd prevén reinicio ante fallos de proceso.

Las copias diarias independientes del servidor y los ensayos de recuperación están previstos en el procedimiento operativo. Debe acreditarse su ejecución. Tras restaurar, se deben invalidar sesiones y enlaces anteriores mediante `limpiar_accesos --tras-restaurar` y comprobar las credenciales y los cargos vigentes antes de reabrir el acceso.

Fuentes del proyecto · [Dependencias](../requirements.txt) · [Guía de despliegue](despliegue-servidor.md) · [Copias y restauración](copias-de-la-aplicacion.md)

## 5. Resultado de la revisión y comprobaciones pendientes

Se ejecutaron **119 pruebas automatizadas con resultado satisfactorio** en el entorno local con Python 3.14.5, Django 5.2.20 y SQLite. Incluyen casos de permisos, enlaces de acceso, correo y API. El entorno local carece del controlador MySQL, por lo que la comprobación de despliegue se realizó con ajustes de producción simulados, secretos ficticios y SQLite en memoria. No se probó la integración con el MySQL ni con el Apache del Departamento.

La comprobación de Django produjo **un aviso, security.W004**. Django no configura la duración de HSTS, la política que obliga al navegador a usar HTTPS en visitas posteriores. Apache podría enviar esa cabecera. Debe comprobarse en la respuesta HTTPS pública antes de decidir cambios, dado que la política afecta al nombre de servidor completo y puede repercutir en otras aplicaciones. Véase la [lista oficial de comprobaciones de despliegue](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/).

| Prioridad | Evidencia que debe recabar la administración del servidor |
| --- | --- |
| 1 · Exposición y HTTPS | Direcciones de escucha de los servicios, VirtualHost activo, certificado y renovación, cabeceras HTTPS y ausencia de acceso externo directo a Gunicorn, al proxy de correo y a MySQL. |
| 2 · Actualizaciones | Versiones efectivas del sistema y del entorno virtual, últimos parches aplicados, reinicios pendientes y resultado de la comprobación de Django con la configuración real. |
| 3 · Aislamiento | Permisos efectivos de MySQL y de los archivos privados, perfil de producción del proxy, cuotas activas y revisión de cursos publicados en la API. |
| 4 · Recuperación | Fecha de la última copia externa y del último ensayo de restauración aislada, con comprobación de revocación de accesos. |

Estas comprobaciones permitirán documentar qué controles están activos en producción y cuándo se verificaron por última vez.
