import json
from datetime import time
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.models import Curso, Persona, Tutoria


class Command(BaseCommand):
    help = "Carga horarios iniciales de tutorías desde JSON. Conserva los horarios ya registrados para cada docente."

    def add_arguments(self, parser):
        parser.add_argument("archivo", nargs="?", type=Path,
                            default=settings.ROOT / "datos-privados" / "tutorias-2026-2027-s2.json")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            datos = json.loads(options["archivo"].read_text(encoding="utf-8"))
            inicio, fin = map(int, datos["cursoAcademico"].split("/"))
            if fin != inicio + 1:
                raise ValueError("El curso debe tener el formato AAAA/AAAA.")
            curso = Curso.objects.select_for_update().get(pk=inicio)
            docentes = {
                p.email.casefold(): p for p in Persona.objects.filter(colectivo=Persona.Colectivo.PROFESORADO)
            }
            existentes = set(Tutoria.objects.filter(curso=curso).values_list("persona_id", flat=True))
            horarios = {}
            for fila in datos["horarios"]:
                persona = docentes.get(fila["correoUpm"].strip().casefold())
                if persona is None:
                    raise ValueError(f"No hay ficha de profesorado para el horario de la fila {fila['filaExcel']}.")
                if persona.pk in horarios:
                    raise ValueError(f"El horario de la fila {fila['filaExcel']} está duplicado.")
                horarios[persona.pk] = tramos_horario(curso, persona, fila)
        except Curso.DoesNotExist as error:
            raise CommandError("Crea primero el curso en Administración.") from error
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ValidationError) as error:
            raise CommandError(f"No se pudo cargar el archivo de tutorías. {error}") from error
        nuevos = [tramo for pk, tramos in horarios.items() if pk not in existentes for tramo in tramos]
        Tutoria.objects.bulk_create(nuevos)
        self.stdout.write(self.style.SUCCESS(
            f"Curso {curso}. Docentes incorporados: {len(horarios.keys() - existentes)}. "
            f"Tramos incorporados: {len(nuevos)}. Horarios conservados: {len(horarios.keys() & existentes)}."
        ))


def tramos_horario(curso, persona, fila):
    tramos = []
    for datos in fila["tramos"]:
        inicio, fin = (time.fromisoformat(datos[campo]) for campo in ("inicio", "fin"))
        if any(h.tzinfo or h.second or h.microsecond for h in (inicio, fin)) or inicio >= fin:
            raise ValueError(f"Tramo inválido en la fila {fila['filaExcel']}.")
        tramo = Tutoria(curso=curso, persona=persona, dia=datos["dia"], inicio=inicio, fin=fin)
        tramo.full_clean()
        tramos.append(tramo)
    if not tramos:
        raise ValueError(f"No hay tramos en la fila {fila['filaExcel']}.")
    tramos.sort(key=lambda t: (t.dia, t.inicio))
    if any(a.dia == b.dia and a.fin > b.inicio for a, b in zip(tramos, tramos[1:])):
        raise ValueError(f"Hay tramos solapados en la fila {fila['filaExcel']}.")
    return tramos
