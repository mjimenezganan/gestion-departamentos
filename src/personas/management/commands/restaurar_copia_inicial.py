from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from personas.copias import Copia, ErrorCopia, documentos_validados, validar_zip
from personas.models import Auditoria, Curso, FaseCurso, Incidencia, Persona, Titulacion
from personas.restauracion import restaurar
from personas.seguridad import bloquear_responsabilidades


class Command(BaseCommand):
    help = "Restaura una copia de Todo en una instalación recién migrada, antes del primer acceso."

    def add_arguments(self, parser):
        parser.add_argument("archivo", type=Path)

    def handle(self, *args, **options):
        archivo = options["archivo"]
        try:
            with validar_zip(archivo) as (manifiesto, esquema, contenido):
                copia = Copia("", archivo.name, manifiesto)
                if not copia.alcance.completo:
                    raise CommandError("La carga inicial requiere una copia de Todo.")
                documentos = dict(documentos_validados(manifiesto, esquema, contenido))
            with transaction.atomic():
                roles = bloquear_responsabilidades()
                if (any(rol.titular_id for rol in roles.values()) or Persona.objects.exists()
                        or Auditoria.objects.exists() or Incidencia.objects.exists() or Titulacion.objects.exists()
                        or Curso.objects.exclude(pk=2026, fase_id=FaseCurso.EDICION_INICIAL).exists()):
                    raise CommandError("La base ya contiene datos. Restaura la copia desde Administración → Backup.")
                restaurar(copia, documentos, actor=None)
        except ErrorCopia as error:
            raise CommandError(str(error)) from error
        except IntegrityError as error:
            raise CommandError("La copia no respeta la integridad de la base. Se ha cancelado la restauración.") from error
        self.stdout.write(self.style.SUCCESS("Copia inicial restaurada. Configura ahora las credenciales locales."))
