import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.models import Curso, DocenteCurso


class Command(BaseCommand):
    help = "Carga el listado de docentes externos y solicitantes del curso indicado en el JSON."

    def add_arguments(self, parser):
        parser.add_argument("archivo", nargs="?", type=Path)
        parser.add_argument("--solo-adscripciones", action="store_true", help="Completa las fichas externas existentes.")

    @transaction.atomic
    def handle(self, *args, **options):
        ruta = options["archivo"] or settings.ROOT / "datos-privados" / "personas-coordinadores-tribunales-2026-2027.json"
        data = json.loads(ruta.read_text(encoding="utf-8"))
        inicio, fin = (int(x) for x in data["cursoAcademico"].split("/"))
        if fin != inicio + 1:
            raise CommandError("Curso académico inválido.")
        try:
            curso = Curso.objects.select_for_update().get(pk=inicio)
        except Curso.DoesNotExist as error:
            raise CommandError("Crea primero el curso en la Administración.") from error
        if not options["solo_adscripciones"]:
            incorporados = self.incorporar_personas(curso, data)
            self.stdout.write(self.style.SUCCESS(
                f"Docentes externos y solicitantes incorporados a {curso}: {incorporados}.",
            ))
        if archivo := data.get("adscripcionesExternas"):
            adscripciones = json.loads(ruta.with_name(archivo).read_text(encoding="utf-8"))
            actualizadas = self.completar_adscripciones(curso, adscripciones)
            self.stdout.write(self.style.SUCCESS(f"Fichas externas completadas en {curso}: {actualizadas}."))

    def incorporar_personas(self, curso, data):
        tipos = {label: key for key, label in DocenteCurso.Tipo.choices}
        incorporados = 0
        for registro in data["personasAdicionales"]:
            tipo = tipos[registro.get("tipoDocencia", "Docente externo")]
            departamento = data["departamentos"][registro["departamento"]] if tipo == DocenteCurso.Tipo.EXTERNO else ""
            existente = DocenteCurso.objects.filter(curso=curso, tipo=tipo, nombre__iexact=registro["nombreCompleto"]).exists()
            if not existente:
                DocenteCurso.objects.create(curso=curso, tipo=tipo, nombre=registro["nombreCompleto"], departamento=departamento)
                incorporados += 1
        return incorporados

    def completar_adscripciones(self, curso, adscripciones):
        externos = DocenteCurso.objects.filter(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO)
        actualizadas = 0
        for datos in adscripciones:
            for docente in externos.filter(nombre__iexact=datos["nombre"]):
                campos = {}
                if docente.escuela_id is None:
                    campos["escuela_id"] = datos["escuela"]
                if docente.departamento_upm_id is None:
                    campos["departamento_upm_id"] = datos["departamento"]
                if campos:
                    externos.filter(pk=docente.pk).update(**campos)
                    actualizadas += 1
        return actualizadas
