import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.models import Asignatura, Curso, Titulacion


class Command(BaseCommand):
    help = "Añade las titulaciones y asignaturas de un catálogo inicial sin modificar los registros existentes."

    def add_arguments(self, parser):
        parser.add_argument("archivo", nargs="?", type=Path,
                            default=settings.ROOT / "datos-privados" / "catalogo-docente-2026-2027.json")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            datos = json.loads(options["archivo"].read_text(encoding="utf-8"))
            datos = datos.get("catalogo", datos)
            curso = Curso.objects.select_for_update().get(pk=int(datos["cursoAcademico"].split("/")[0]))
            if datos["cursoAcademico"] != str(curso):
                raise ValueError("El curso del archivo debe tener el formato AAAA/AAAA.")
            if not curso.fase.editar_asignaturas:
                raise ValueError("La fase del curso no permite editar el catálogo.")
            titulos = 0
            asignaturas = 0
            for fila in datos["titulaciones"]:
                if not Titulacion.objects.filter(curso=curso, codigo=fila["codigo"]).exists():
                    titulo = Titulacion(curso=curso, **fila)
                    titulo.full_clean()
                    titulo.save()
                    titulos += 1
            por_codigo = {titulo.codigo: titulo for titulo in Titulacion.objects.filter(curso=curso)}
            for fila in datos["asignaturas"]:
                codigo_titulo = fila.pop("titulacion")
                titulo = por_codigo[codigo_titulo]
                if not Asignatura.objects.filter(titulacion=titulo, codigo=fila["codigo"]).exists():
                    asignatura = Asignatura(titulacion=titulo, **fila)
                    asignatura.full_clean()
                    asignatura.save()
                    asignaturas += 1
        except (OSError, ValueError, KeyError, TypeError, ValidationError, Curso.DoesNotExist) as error:
            raise CommandError(f"No se pudo cargar el catálogo. {error}") from error
        self.stdout.write(self.style.SUCCESS(f"Curso {curso}. Titulaciones nuevas: {titulos}. Asignaturas nuevas: {asignaturas}."))
