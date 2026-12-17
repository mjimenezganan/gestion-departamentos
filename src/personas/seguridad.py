import json
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from threading import BoundedSemaphore
from urllib.error import URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib.auth import login
from django.db import close_old_connections, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Auditoria, EnlaceAcceso, LimiteAcceso, Persona, Responsabilidad

logger = logging.getLogger(__name__)
correo = ThreadPoolExecutor(max_workers=2, thread_name_prefix="correo")
pendientes = BoundedSemaphore(12)


def origen(request):
    if settings.SECURE_PROXY_SSL_HEADER and request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"}:
        return request.META.get("HTTP_X_REAL_IP") or "proxy"
    return request.META.get("REMOTE_ADDR") or "desconocido"


def admite_intento(ambito, identificador, maximo):
    clave = salted_hmac("dlsiis.limite", f"{ambito}:{identificador}", algorithm="sha256").hexdigest()
    ahora = timezone.now()
    vigente_desde = ahora - timedelta(minutes=15)
    LimiteAcceso.objects.get_or_create(clave=clave, defaults={"inicio": ahora})
    LimiteAcceso.objects.filter(clave=clave, inicio__lte=vigente_desde).update(inicio=ahora, intentos=0)
    return bool(LimiteAcceso.objects.filter(clave=clave, intentos__lt=maximo).update(intentos=F("intentos") + 1))


def huella(token):
    return sha256(token.encode("ascii")).hexdigest()


def solicitar_enlace(email):
    if pendientes.acquire(blocking=False):
        try:
            correo.submit(_enviar_enlace, email)
        except RuntimeError:
            pendientes.release()
            logger.warning("El servicio web no pudo programar la solicitud de acceso.")


def _enviar_enlace(email):
    try:
        close_old_connections()
        token = secrets.token_urlsafe(32)
        digest = huella(token)
        with transaction.atomic():
            persona = Persona.objects.select_for_update().filter(email=email, is_active=True, cuenta_administrativa=False).first()
            if not persona:
                return
            EnlaceAcceso.objects.create(huella=digest, persona=persona, caduca=timezone.now() + timedelta(minutes=30))
        if settings.MAIL_CAPTURE_DIR is not None:
            from correo_local import entregar, mensaje

            try:
                carta = mensaje(settings.BASE_URL, "gestion-docencia.pruebas@upm.es", email, token)
                entregar(carta, {}, settings.MAIL_CAPTURE_DIR)
            except (OSError, ValueError):
                EnlaceAcceso.objects.filter(huella=digest).delete()
                logger.error("No se pudo guardar la captura local del correo de acceso.")
            return
        request = Request(
            settings.MAIL_SERVICE_URL,
            data=json.dumps({"destinatario": email, "token": token}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.MAIL_SERVICE_KEY}"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=8):
                pass
        except (URLError, OSError) as error:
            EnlaceAcceso.objects.filter(huella=digest).delete()
            logger.warning("El servicio local de correo no confirmó una solicitud de acceso (%s).",
                           getattr(error, "code", type(error).__name__))
    except Exception:
        logger.error("No se pudo completar una solicitud de acceso.")
    finally:
        close_old_connections()
        pendientes.release()


@transaction.atomic
def consumir_enlace(token):
    digest = huella(token)
    enlace = EnlaceAcceso.objects.filter(huella=digest).first()
    if enlace is None:
        return None
    persona = Persona.objects.select_for_update().get(pk=enlace.persona_id)
    if persona.is_active and not persona.cuenta_administrativa and EnlaceAcceso.objects.filter(huella=digest, caduca__gt=timezone.now()).delete()[0]:
        return persona
    return None


def iniciar_sesion(request, persona):
    request.session.flush()
    login(request, persona, backend="django.contrib.auth.backends.ModelBackend")
    request.session.set_expiry(timezone.now() + timedelta(seconds=settings.SESSION_COOKIE_AGE))


def bloquear_responsabilidades():
    return {r.tipo: r for r in Responsabilidad.objects.select_for_update().order_by("tipo")}


def auditar(actor, persona, accion, **detalle):
    Auditoria.objects.create(actor=actor, persona=persona, accion=accion, detalle=detalle)


def revocar(persona, *, acceso_local=False):
    Persona.objects.filter(pk=persona.pk).update(revision_sesion=F("revision_sesion") + 1)
    EnlaceAcceso.objects.filter(persona=persona).delete()
    if acceso_local:
        persona.set_unusable_password()
        persona.save(update_fields=["password"])
