"""Servicio de envío de enlaces de acceso a destinatarios autorizados."""

import argparse
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from contextlib import closing
from email.message import EmailMessage
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from gestion.url_publica import descomponer_url_publica

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("correo_local")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
BUZON = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.I)


class ErrorDirectorioCorreo(Exception):
    pass


class ErrorEntregaSMTP(Exception):
    """Diagnóstico sin respuestas del proveedor ni datos del mensaje."""

    def __init__(self, etapa, error):
        detalle = type(error).__name__
        if isinstance(error, smtplib.SMTPResponseException):
            detalle += f", código {error.smtp_code}"
        elif isinstance(error, smtplib.SMTPRecipientsRefused):
            # Solo hay un destinatario. Las claves del diccionario son direcciones.
            for codigo, _ in error.recipients.values():
                detalle += f", código {codigo}"
        if isinstance(error, TimeoutError) or isinstance(error.__context__, TimeoutError):
            detalle += ", tiempo de espera agotado"
        elif isinstance(error, ssl.SSLCertVerificationError):
            detalle += ", verificación del certificado fallida"
        consejo = {
            "conexión": "Revisa el servidor, el puerto y la conectividad.",
            "conexión TLS directa": "Revisa el servidor, el puerto y el certificado.",
            "negociación STARTTLS": "Revisa el puerto, el modo TLS y el certificado.",
            "autenticación": "Revisa el usuario y la contraseña de aplicación.",
            "entrega": "Revisa el remitente, el destinatario y las restricciones del proveedor.",
            "cierre": "El servidor ya aceptó el mensaje. Comprueba la recepción antes de reintentar.",
        }
        super().__init__(f"Fallo SMTP en fase de {etapa} ({detalle}). {consejo[etapa]}")


def descontar_cuota(database, destinatario, maximo_global, maximo_destino):
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS envios (fecha INTEGER NOT NULL, destinatario TEXT NOT NULL)")
        ahora = int(time.time())
        conn.execute("DELETE FROM envios WHERE fecha <= ?", (ahora - 3600,))
        total, destino = conn.execute(
            "SELECT COUNT(*), COUNT(CASE WHEN destinatario = ? THEN 1 END) FROM envios", (destinatario,),
        ).fetchone()
        if total >= maximo_global or destino >= maximo_destino:
            return False
        conn.execute("INSERT INTO envios VALUES (?, ?)", (ahora, destinatario))
        return True


def mensaje(origen, remitente, destino, token):
    email = EmailMessage()
    email["From"] = remitente
    email["To"] = destino
    email["Subject"] = "Acceso a Gestión de Docencia del DLSIIS"
    enlace = f"{origen}/acceso/confirmar/#token={token}"
    email.set_content(
        "Abre este enlace para acceder. Caduca en 30 minutos y se puede usar una sola vez.\n\n"
        f"{enlace}\n\n"
        "Si no solicitaste el acceso, puedes ignorar este mensaje.\n",
        cte="7bit" if enlace.isascii() else "8bit",
    )
    email.add_alternative(
        '<p>Este enlace caduca en 30 minutos y puede utilizarse una sola vez.</p>'
        f'<p><a href="{escape(enlace)}">Iniciar sesión en Gestión de Docencia</a></p>'
        '<p>Si no solicitaste el acceso, puedes ignorar este mensaje.</p>',
        subtype="html",
    )
    return email


def buzones(config, campo):
    valores = config[campo]
    if not isinstance(valores, list) or not all(isinstance(x, str) and BUZON.fullmatch(x) for x in valores):
        raise ValueError("Destinatarios inválidos")
    return {x.lower() for x in valores}


def cuenta_activa(mysql, correo):
    try:
        import MySQLdb
    except ImportError as error:
        raise ErrorDirectorioCorreo("Falta mysqlclient para consultar las cuentas activas.") from error
    try:
        conexion = MySQLdb.connect(
            host="localhost", user=mysql["usuario"], passwd=mysql["contrasena"], db=mysql["base"],
            connect_timeout=3, read_timeout=3, charset="utf8mb4",
        )
        with closing(conexion), closing(conexion.cursor()) as consulta:
            consulta.execute("SELECT 1 FROM cuentas_activas WHERE email = %s LIMIT 1", (correo,))
            return consulta.fetchone() is not None
    except MySQLdb.Error as error:
        raise ErrorDirectorioCorreo("El proxy no pudo consultar las cuentas activas en MySQL.") from error


def resolver_destino(config, solicitado):
    if "cuentasMySQL" in config:
        if {"destinatariosPermitidos", "destinoPruebas", "cuentasPruebaPermitidas"}.intersection(config):
            raise ValueError("La consulta MySQL y el perfil manual de destinatarios son excluyentes.")
        if not BUZON.fullmatch(solicitado) or not solicitado.endswith("@upm.es"):
            return None
        return solicitado if cuenta_activa(config["cuentasMySQL"], solicitado) else None
    permitidos = buzones(config, "destinatariosPermitidos")
    if "destinoPruebas" not in config:
        return solicitado if solicitado in permitidos else None
    destino = config["destinoPruebas"].lower()
    if config.get("entorno") != "pruebas" or permitidos != {destino}:
        raise ValueError("Redirección de pruebas inválida")
    return destino if solicitado in buzones(config, "cuentasPruebaPermitidas") else None


def entregar(email, smtp, capturas):
    if capturas is not None:
        capturas.mkdir(mode=0o700, parents=True, exist_ok=True)
        nombre = capturas / f"{time.time_ns()}-{secrets.token_hex(4)}.eml"
        with os.fdopen(os.open(nombre, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as archivo:
            archivo.write(email.as_bytes())
        return
    etapa = "conexión"
    try:
        contexto = ssl.create_default_context()
        if smtp["tls"] == "tls":
            etapa = "conexión TLS directa"
            cliente = smtplib.SMTP_SSL(smtp["servidor"], smtp["puerto"], timeout=6, context=contexto)
        else:
            cliente = smtplib.SMTP(smtp["servidor"], smtp["puerto"], timeout=6)
        with cliente:
            if smtp["tls"] == "starttls":
                etapa = "negociación STARTTLS"
                cliente.starttls(context=contexto)
            if smtp.get("usuario"):
                etapa = "autenticación"
                cliente.login(smtp["usuario"], smtp["contrasena"])
            etapa = "entrega"
            cliente.send_message(email)
            etapa = "cierre"
    except OSError as error:  # Incluye SMTPException y SSLError.
        raise ErrorEntregaSMTP(etapa, error) from error


class Solicitud(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self, *_):
        pass

    def responder(self, estado):
        self.send_response(estado)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_POST(self):
        if self.path != "/acceso":
            self.responder(404)
            return
        autenticacion = self.headers.get("Authorization", "").encode("utf-8")
        if not secrets.compare_digest(autenticacion, self.server.clave):
            logger.warning("Correo local rechazado: la clave compartida no coincide.")
            self.responder(403)
            return
        try:
            longitud = int(self.headers.get("Content-Length", "0"))
            if not 0 < longitud <= 1024 or self.headers.get_content_type() != "application/json":
                self.responder(400)
                return
            data = json.loads(self.rfile.read(longitud))
        except (ValueError, OSError):
            self.responder(400)
            return
        if (not isinstance(data, dict) or set(data) != {"destinatario", "token"}
                or not isinstance(data["destinatario"], str) or not isinstance(data["token"], str)
                or not TOKEN.fullmatch(data["token"])):
            self.responder(400)
            return
        etapa = "leer el JSON de correo"
        try:
            config = json.loads(self.server.configuracion.read_text(encoding="utf-8"))
            etapa = "validar el remitente SMTP"
            smtp = config["smtp"]
            if not BUZON.fullmatch(smtp["remitente"]):
                raise ValueError("Remitente inválido")
            etapa = "validar el perfil de destinatarios"
            destino = resolver_destino(config, data["destinatario"].lower())
            if destino is None:
                logger.warning("Correo local rechazado: la cuenta no está autorizada en este perfil.")
                self.responder(403)
                return
            if self.server.capturas is None:
                if config.get("envioHabilitado") is not True:
                    logger.warning("Correo SMTP desactivado. Revisa envioHabilitado.")
                    self.responder(503)
                    return
                if smtp.get("verificarCertificado") is not True or smtp.get("tls") not in {"tls", "starttls"}:
                    logger.warning("Configuración TLS inválida. Revisa smtp.verificarCertificado y smtp.tls.")
                    self.responder(503)
                    return
            etapa = "comprobar las cuotas de envío"
            global_max = int(config.get("maximoPorHora", 50))
            destino_max = int(config.get("maximoPorDestinatarioPorHora", 4))
            if not descontar_cuota(self.server.database, destino, global_max, destino_max):
                logger.warning("Solicitud de correo bloqueada por cuota de envío.")
                self.responder(429)
                return
            etapa = "guardar la captura" if self.server.capturas is not None else "preparar el envío SMTP"
            entregar(mensaje(self.server.origen, smtp["remitente"], destino, data["token"]), smtp, self.server.capturas)
        except (ErrorDirectorioCorreo, ErrorEntregaSMTP) as error:
            logger.warning("%s", error)
            self.responder(503)
            return
        except json.JSONDecodeError as error:
            logger.warning("JSON de correo inválido en línea %d, columna %d.", error.lineno, error.colno)
            self.responder(503)
            return
        except (ValueError, TypeError, AttributeError, KeyError, OSError, OverflowError, sqlite3.Error) as error:
            logger.warning("Error al %s (%s). Revisa la configuración del proxy.", etapa, type(error).__name__)
            self.responder(503)
            return
        logger.info("Correo de acceso %s.", "guardado en captura" if self.server.capturas is not None else "aceptado por SMTP")
        self.responder(204)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--datos", required=True, type=Path)
    parser.add_argument("--capturas", type=Path)
    parser.add_argument("--puerto", type=int, default=8765)
    opciones = parser.parse_args()
    os.umask(0o077)
    clave = os.getenv("DLSIIS_MAIL_KEY", "")
    origen = os.getenv("DLSIIS_BASE_URL", "").rstrip("/")
    try:
        url = descomponer_url_publica(origen)
    except ValueError as error:
        parser.error(str(error))
    local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"} and opciones.capturas is not None
    if len(clave) < (16 if local else 32) or (url.scheme != "https" and not local):
        parser.error("Configura una URL HTTPS y una clave privada de correo. La captura local admite HTTP en localhost.")
    opciones.datos.mkdir(mode=0o700, parents=True, exist_ok=True)
    with HTTPServer(("127.0.0.1", opciones.puerto), Solicitud) as server:
        server.clave = f"Bearer {clave}".encode()
        server.origen = origen
        server.configuracion = opciones.config
        server.database = opciones.datos / "cuotas.sqlite3"
        server.capturas = opciones.capturas
        server.serve_forever()


if __name__ == "__main__":
    main()
