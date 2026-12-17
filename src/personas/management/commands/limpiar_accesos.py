from datetime import timedelta

from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from personas.models import EnlaceAcceso, LimiteAcceso


class Command(BaseCommand):
    help = "Elimina sesiones, enlaces de acceso y contadores caducados."

    def add_arguments(self, parser):
        parser.add_argument("--tras-restaurar", action="store_true", help="Invalida todas las sesiones y enlaces.")

    def handle(self, *args, **options):
        if options["tras_restaurar"]:
            with transaction.atomic():
                Session.objects.all().delete()
                EnlaceAcceso.objects.all().delete()
            self.stdout.write("Sesiones y enlaces de acceso invalidados.")
            return
        ahora = timezone.now()
        EnlaceAcceso.objects.filter(caduca__lte=ahora).delete()
        LimiteAcceso.objects.filter(inicio__lt=ahora - timedelta(days=1)).delete()
        call_command("clearsessions")
