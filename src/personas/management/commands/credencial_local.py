from getpass import getpass

from django.contrib.auth import password_validation
from django.core.validators import validate_email
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.historial import aplicar_relevos
from personas.models import Persona
from personas.seguridad import auditar, bloquear_responsabilidades, revocar


class Command(BaseCommand):
    help = "Configura o revoca el acceso local de una persona con permiso administrativo."

    def add_arguments(self, parser):
        parser.add_argument("usuario")
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument("--revocar", action="store_true")
        modo.add_argument("--crear", action="store_true", help="Crear o renovar una cuenta administrativa independiente.")

    def handle(self, *args, **options):
        clave = None
        if not options["revocar"]:
            clave = getpass("Nueva contraseña local: ")
            if not clave or clave != getpass("Repite la contraseña local: "):
                raise CommandError("Las contraseñas deben coincidir.")
        aplicar_relevos()
        with transaction.atomic():
            bloquear_responsabilidades()
            usuario = options["usuario"].strip().lower()
            persona = Persona.objects.select_for_update().filter(username=usuario).first()
            if options["crear"] and (not persona or not persona.cuenta_administrativa):
                try:
                    validate_email(usuario)
                    if len(usuario) > 150 or Persona.objects.filter(Q(email=usuario) | Q(username=usuario)).exists():
                        raise CommandError("El correo está ocupado o es demasiado largo.")
                    persona = Persona(username=usuario, email=usuario, first_name=usuario,
                                      cuenta_administrativa=True, colectivo="")
                except ValidationError as error:
                    raise CommandError("Introduce un correo válido.") from error
            if not persona or not persona.administra:
                raise CommandError("Ese usuario carece de autorización administrativa activa.")
            if clave is None:
                revocar(persona, acceso_local=True)
                auditar(None, persona, "revocar_credencial_local")
            else:
                try:
                    password_validation.validate_password(clave, persona)
                except ValidationError as error:
                    raise CommandError(" ".join(error.messages)) from error
                persona.set_password(clave)
                persona.save()
                revocar(persona)
                auditar(None, persona, "actualizar_credencial_local")
        self.stdout.write(self.style.SUCCESS("Credencial local actualizada."))
