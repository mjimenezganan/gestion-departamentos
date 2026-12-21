from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from django.core.exceptions import ValidationError
from django.db.models import Prefetch

from .models import DocenteCurso, GrupoClase, MatriculaEnClase, SolicitudDocente


SEMANAS = 15
HORAS_POR_ECTS = Decimal("12")
TIPOS_AUTORIZACION = (DocenteCurso.Tipo.PRE, DocenteCurso.Tipo.POST, DocenteCurso.Tipo.VENIA)


def clases_del_curso(curso):
    return GrupoClase.objects.filter(curso=curso).select_related(
        "fusion_saliente__destino",
    ).prefetch_related(
        Prefetch("matriculas", queryset=MatriculaEnClase.objects.select_related("asignatura__titulacion").order_by("asignatura__nombre", "codigo")),
        "horas__docente__persona", "fusiones_entrantes",
    )


def semanas_separadas(clase):
    fusion = getattr(clase, "fusion_saliente", None)
    return fusion.semana - 1 if fusion else SEMANAS


def horas_por_subgrupo(clase):
    totales = defaultdict(Decimal)
    if clase.pk:
        for fila in clase.horas.all():
            totales[fila.subgrupo] += fila.horas
    return totales[0], tuple(totales[i] for i in range(1, clase.subgrupos + 1))


def media_horas(horas):
    return sum(horas, Decimal("0")) / len(horas) if horas else Decimal("0")


def horas_alumno(clase):
    comunes, subgrupos = horas_por_subgrupo(clase)
    return comunes, media_horas(subgrupos)


def maximo_horas_alumno(clase):
    comunes, subgrupos = horas_por_subgrupo(clase)
    return comunes + max(subgrupos, default=Decimal("0"))


def reparto_por_modalidad(clase):
    matriculas = list(clase.matriculas.all())
    if not matriculas:
        return []
    horas = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for fila in clase.horas.all():
        horas[fila.docente][bool(fila.subgrupo)] += fila.horas
    repartidas = [(docente, Fraction(comunes) / len(matriculas), Fraction(pequenas) / len(matriculas))
                  for docente, (comunes, pequenas) in horas.items()]
    return [(matricula, repartidas) for matricula in matriculas]


def reparto_por_matricula(clase):
    return [(matricula, [(docente, comunes + pequenas) for docente, comunes, pequenas in filas])
            for matricula, filas in reparto_por_modalidad(clase)]


def intervalo_horas_alumno(clase, por_id):
    if not clase:
        return Fraction(0), Fraction(0)
    comunes, pequenas = horas_por_subgrupo(clase)
    minimo = Fraction(comunes + min(pequenas, default=Decimal("0")))
    maximo = Fraction(comunes + max(pequenas, default=Decimal("0")))
    saliente = getattr(clase, "fusion_saliente", None)
    if saliente:
        destino = por_id[saliente.destino_id]
        comunes_destino, pequenas_destino = horas_por_subgrupo(destino)
        fraccion = Fraction(SEMANAS - semanas_separadas(clase), SEMANAS)
        minimo += Fraction(comunes_destino + min(pequenas_destino, default=Decimal("0"))) * fraccion
        maximo += Fraction(comunes_destino + max(pequenas_destino, default=Decimal("0"))) * fraccion
    return minimo, maximo


def decimal_de_horas(valor):
    return Decimal(valor.numerator) / Decimal(valor.denominator)


def horas_por_asignatura(clases):
    totales = defaultdict(lambda: defaultdict(Fraction))
    for clase in clases:
        for matricula, reparto in reparto_por_matricula(clase):
            for docente, horas in reparto:
                totales[matricula.asignatura_id][docente] += horas
    return totales


def validar_carga(curso, clases_afectadas):
    clases = list(clases_del_curso(curso))
    por_id = {clase.pk: clase for clase in clases}
    afectadas = set(clases_afectadas)
    for pk in tuple(afectadas):
        clase = por_id[pk]
        afectadas.update(fusion.origen_id for fusion in clase.fusiones_entrantes.all())
        if getattr(clase, "fusion_saliente", None):
            afectadas.add(clase.fusion_saliente.destino_id)
    asignaturas = {}
    for pk in afectadas:
        clase = por_id[pk]
        horas_propias = maximo_horas_alumno(clase)
        matriculas = list(clase.matriculas.all())
        for matricula in matriculas:
            ficha = matricula.asignatura
            asignaturas[ficha.pk] = ficha
            limite = (ficha.ects or Decimal("0")) * HORAS_POR_ECTS
            semanas = semanas_separadas(clase)
            if horas_propias and not ficha.ects:
                raise ValidationError(f"Indica primero los ECTS de «{ficha}» en el catálogo.")
            if horas_propias * SEMANAS > limite * semanas:
                tramo = f" en las {semanas} semanas separadas" if semanas != SEMANAS else ""
                raise ValidationError(
                    f"«{ficha}», grupo {matricula.codigo}, supera el máximo de 12 h/ECTS{tramo}. "
                    f"El alumno tiene {horas_propias.normalize():f} h en ese grupo."
                )
            if semanas != SEMANAS:
                destino = por_id[clase.fusion_saliente.destino_id]
                horas_compartidas = maximo_horas_alumno(destino)
                if horas_propias * SEMANAS + horas_compartidas * (SEMANAS - semanas) > limite * SEMANAS:
                    raise ValidationError(f"El total por alumno tras la fusión de «{ficha}» supera las 12 h/ECTS.")
    autorizadas = {
        (asignatura, docente): horas for asignatura, docente, horas in SolicitudDocente.objects.filter(
            asignatura_id__in=asignaturas, vigente=True,
        ).values_list("asignatura_id", "beneficiario_id", "horas")
    }
    for asignatura, horas_docente in horas_por_asignatura(clases).items():
        if asignatura not in asignaturas:
            continue
        ficha = asignaturas[asignatura]
        if not ficha.coordinada:
            if any(d.tipo != DocenteCurso.Tipo.INTERNO or not d.persona_id or d.curso_id != curso.pk
                   for d in horas_docente):
                raise ValidationError(f"«{ficha}» solo admite profesorado del Departamento.")
            if sum(horas_docente.values()) > ficha.maximo_prevision:
                raise ValidationError(
                    f"«{ficha}» supera las {ficha.maximo_prevision.normalize():f} h de previsión interna "
                    "(12 h por ECTS del Departamento entre todos los grupos y subgrupos)."
                )
        for docente, horas in horas_docente.items():
            if docente.tipo in TIPOS_AUTORIZACION and horas > autorizadas.get((asignatura, docente.pk), 0):
                maximo = autorizadas.get((asignatura, docente.pk), 0)
                raise ValidationError(
                    f"{docente} supera las {maximo} h registradas en su colaboración o venia para «{asignaturas[asignatura]}»."
                )


def clase_completa(clase):
    if not clase.horas.all():
        return False
    _, subgrupos = horas_por_subgrupo(clase)
    return all(subgrupos) and len(set(subgrupos)) <= 1
