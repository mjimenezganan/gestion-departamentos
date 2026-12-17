from getpass import getpass

from django.contrib.auth import password_validation
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.models import Persona, Responsabilidad
from personas.seguridad import auditar, bloquear_responsabilidades, revocar


class Command(BaseCommand):
    help = "Configura o revoca el acceso local de una persona con permiso administrativo."

    def add_arguments(self, parser):
        parser.add_argument("usuario")
        parser.add_argument("--revocar", action="store_true")

    def handle(self, *args, **options):
        clave = None
        if not options["revocar"]:
            clave = getpass("Nueva contraseña local: ")
            if not clave or clave != getpass("Repite la contraseña local: "):
                raise CommandError("Las contraseñas deben coincidir.")
        with transaction.atomic():
            cargos = bloquear_responsabilidades()
            usuario = options["usuario"].strip().lower()
            tipo = Responsabilidad.tipo_de_correo(usuario)
            cargo = cargos.get(tipo) if tipo else None
            personas = Persona.objects.select_for_update()
            persona = personas.filter(pk=cargo.titular_id).first() if cargo else personas.filter(username=usuario).first()
            if not persona or not persona.administra:
                raise CommandError("Ese usuario carece de autorización administrativa activa.")
            if clave is None:
                if cargo:
                    cargo.clave = make_password(None)
                    cargo.save(update_fields=["clave"])
                revocar(persona, acceso_local=cargo is None)
                auditar(None, persona, "revocar_credencial_local")
            else:
                try:
                    password_validation.validate_password(clave, persona)
                except ValidationError as error:
                    raise CommandError(" ".join(error.messages)) from error
                if cargo:
                    cargo.clave = make_password(clave)
                    cargo.save(update_fields=["clave"])
                else:
                    persona.set_password(clave)
                    persona.save(update_fields=["password"])
                revocar(persona)
                auditar(None, persona, "actualizar_credencial_local")
        self.stdout.write(self.style.SUCCESS("Credencial local actualizada."))
