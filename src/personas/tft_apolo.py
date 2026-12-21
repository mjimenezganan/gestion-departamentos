import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from io import StringIO

from django.core.exceptions import ValidationError
from django.db import transaction

from .listados import texto_busqueda
from .models import Persona, Trabajo


def clave_nombre(nombre):
    return " ".join(sorted(texto_busqueda(nombre.replace(",", " ")).split()))


def leer_apolo(texto):
    lector = csv.reader(StringIO(texto.lstrip("\ufeff")), delimiter="\t", strict=True)
    cabecera = next(lector, [])
    if cabecera[:6] != ["Alumno", "Título proyecto", "Director", "Codirector", "Suma", "Créd."]:
        raise ValueError("Incluye la cabecera del TSV exportado desde Apolo.")
    filas = {}
    for fila in lector:
        if not any(fila):
            continue
        try:
            alumno, titulo, director, codirector, suma, ects, _ = [s.strip() for s in fila]
            creditos = Decimal(ects.replace(",", "."))
            if not (alumno and titulo and director and creditos.is_finite() and creditos > 0):
                raise ValueError
            if Decimal(suma.replace(",", ".")) != Decimal("0.5" if codirector else 1):
                raise ValueError
        except (ValueError, InvalidOperation) as error:
            raise ValueError(f"Revisa los nombres, ECTS y reparto de la fila {lector.line_num}.") from error
        clave = texto_busqueda(alumno), texto_busqueda(titulo)
        datos = (alumno, titulo, director, codirector, creditos)
        if clave in filas and filas[clave] != datos:
            raise ValueError(f"Datos contradictorios para el mismo trabajo en la fila {lector.line_num}.")
        filas[clave] = datos
    if not filas:
        raise ValueError("No hay trabajos en el texto.")
    return filas


@transaction.atomic
def importar_apolo(curso, texto):
    candidatos = defaultdict(list)
    for persona in Persona.objects.filter(colectivo="pdi"):
        candidatos[clave_nombre(persona.get_full_name())].append(persona.pk)

    def asociar(nombre):
        opciones = candidatos[clave_nombre(nombre)]
        return opciones[0] if nombre and len(opciones) == 1 else None

    existentes = {(texto_busqueda(t.alumno), texto_busqueda(t.titulo)): t
                  for t in Trabajo.objects.filter(curso=curso, modalidad="upm")}
    nuevos = []
    for clave, (alumno, titulo, director, codirector, ects) in leer_apolo(texto).items():
        if clave in existentes:
            t = existentes[clave]
            if (t.director, t.codirector, t.ects) != (director, codirector, ects):
                raise ValueError(f"Ya existe un trabajo con otros datos para {alumno}. Revisa la fila antes de importar.")
            continue
        t = Trabajo(curso=curso, modalidad="upm", alumno=alumno, titulo=titulo, director=director,
                    codirector=codirector, ects=ects, tutor_id=asociar(director), cotutor_id=asociar(codirector))
        if t.tutor_id == t.cotutor_id:
            t.cotutor_id = None
        try:
            t.full_clean()
        except ValidationError as error:
            raise ValueError(f"Revisa el trabajo de {alumno}. {' '.join(error.messages)}") from error
        nuevos.append(t)
    Trabajo.objects.bulk_create(nuevos)
    return len(nuevos)
