CREATE DATABASE IF NOT EXISTS dlsiis_correo CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW dlsiis_correo.cuentas_activas AS
SELECT email
FROM dlsiis_gestion.personas_persona
WHERE is_active = 1 AND cuenta_administrativa = 0 AND email LIKE '%@upm.es';

CREATE USER 'dlsiis_correo'@'localhost' IDENTIFIED BY 'REEMPLAZAR_CLAVE_MYSQL_DEL_PROXY';
GRANT SELECT ON dlsiis_correo.cuentas_activas TO 'dlsiis_correo'@'localhost';
