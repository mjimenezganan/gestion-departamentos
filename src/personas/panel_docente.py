"""Balance del profesorado interno activo en el curso seleccionado."""
from collections import defaultdict
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch, Sum
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .configuracion_general import configuracion_general
from .cursos import exigir_curso_actual
from .dedicacion import SEMANAS_CURSO, clases_por_persona, dedicacion
from .listados import coincide_busqueda, texto_busqueda
from .mead_catalogo import TESIS
from .models import (Cargo, Curso, DocenteCurso, GrupoDepartamento, HorasDeClase, Nombramiento,
                     PeriodoCategoria, Persona, Trabajo, UnidadDocente)
from .views import exigir_admin


def profesorado(curso):
    personas = Persona.objects.filter(
        colectivo=Persona.Colectivo.PROFESORADO, docentecurso__curso=curso,
        docentecurso__tipo=DocenteCurso.Tipo.INTERNO, docentecurso__activo=True,
    )
    if not Curso.objects.filter(pk__gt=curso.pk).exists():
        personas = personas.filter(is_active=True)
    return personas.order_by("last_name", "first_name", "pk").prefetch_related(
        Prefetch("periodocategoria_set", queryset=PeriodoCategoria.objects.select_related("categoria")),
        Prefetch("nombramiento_set", queryset=Nombramiento.objects.select_related("cargo")),
    )


def cobertura(carga, capacidad_anual):
    """Los cuatro conceptos comparten denominador, también en la vista semanal."""
    if capacidad_anual <= 0:
        return None
    primero, segundo = carga["bloques"][:2]
    horas = (primero["total"], segundo["total"], carga["sin_semestre"], carga["horas_tft"], carga["total"])
    return [h * 100 / capacidad_anual for h in horas]


def balance(curso, general, semanal=False):
    personas = list(profesorado(curso))
    ids = {p.pk for p in personas}
    clases = clases_por_persona(curso, ids)
    regla = Cargo.objects.filter(pk=TESIS).first()
    trabajos = defaultdict(list)
    for t in Trabajo.objects.filter(curso=curso, modalidad__in=["tesis", general.modalidad_tft]):
        for pk in {t.tutor_id, t.cotutor_id} & ids:
            trabajos[pk].append(t)

    factor = 1 if semanal else SEMANAS_CURSO
    divisor = SEMANAS_CURSO if semanal else 1
    filas = []
    totales = defaultdict(Decimal)
    for p in personas:
        ficha = dedicacion(p, curso, general, p.periodocategoria_set.all(), p.nombramiento_set.all(),
                           trabajos=trabajos[p.pk], clases=clases[p.pk], regla_tesis=regla)
        carga = ficha["carga"]
        valores = dict(
            maxima=ficha["bruto"] * factor, descuentos=ficha["gestion"] * factor,
            disponible=max(Decimal(0), ficha["capacidad"]) * factor,
            presenciales=sum(b["base"] for b in carga["bloques"]) / divisor,
            computadas=sum(b["total"] for b in carga["bloques"]) / divisor,
            tft=carga["horas_tft"] / divisor, total=carga["total"] / divisor,
            **{k: v * factor for k, v in ficha["reducciones"].items()},
        )
        for campo, valor in valores.items():
            totales[campo] += valor
        avisos = ficha["avisos"]
        if ficha["capacidad"] < 0:
            avisos.append("Las reducciones superan el máximo. Se reparte con capacidad cero.")
        filas.append(dict(persona=p, avisos=avisos, cobertura=cobertura(carga, ficha["anual"]), **valores))

    ocupacion = totales["total"] / totales["disponible"] if totales["disponible"] else None
    comun = (totales["total"] + totales["descuentos"]) / len(filas) if filas else None
    for fila in filas:
        fila["proporcional"] = ocupacion * fila["disponible"] if ocupacion is not None else None
        fila["igual"] = comun - fila["descuentos"]
        objetivo = fila[general.reparto_docente]
        fila["objetivo"] = objetivo
        fila["diferencia"] = fila["total"] - objetivo if objetivo is not None else None

    otras = (HorasDeClase.objects.filter(clase__curso=curso, docente__curso=curso)
             .exclude(docente__persona_id__in=ids).aggregate(horas=Sum("horas", default=0))["horas"])
    return dict(filas=filas, totales=dict(totales), cantidad=len(filas), otras=otras / divisor,
                ocupacion=ocupacion * 100 if ocupacion is not None else None, comun=comun,
                media=totales["total"] / len(filas) if filas else None,
                incidencias=sum(bool(f["avisos"]) for f in filas))


def resumen_medio(nombre, filas):
    campos = ("maxima", "descuentos", "disponible", "presenciales", "computadas", "tft", "total",
              "objetivo", "diferencia")
    medias = {}
    for campo in campos:
        valores = [f[campo] for f in filas]
        medias[campo] = sum(valores) / len(filas) if filas and None not in valores else None
    disponible = medias["disponible"]
    ocupacion = medias["total"] * 100 / disponible if disponible else None
    return dict(nombre=nombre, cantidad=len(filas), ocupacion=ocupacion, **medias)


def filtrar_adscripciones(params, datos):
    departamento = datos["filas"]
    comparacion = [resumen_medio("Departamento", departamento)]
    filtros = []
    for campo, etiqueta, modelo in (("unidad_docente", "Unidad docente", UnidadDocente),
                                    ("grupo", "Grupo", GrupoDepartamento)):
        opciones = {str(v.pk): v.nombre for v in modelo.objects.all()}
        opciones["sin"] = "Sin asignar"
        valor = params.get(campo, "")
        filtros.append(dict(campo=campo, etiqueta=etiqueta, opciones=opciones, valor=valor))
        if not valor:
            continue
        miembros = [f for f in departamento
                    if str(getattr(f["persona"], campo + "_id") or "sin") == valor]
        comparacion.append(resumen_medio(f"{etiqueta} · {opciones.get(valor, 'Sin coincidencias')}", miembros))
        ids = {f["persona"].pk for f in miembros}
        datos["filas"] = [f for f in datos["filas"] if f["persona"].pk in ids]
    if len(comparacion) == 3:
        comparacion.append(resumen_medio("Unidad y grupo seleccionados", datos["filas"]))
    datos.update(filtros_adscripcion=filtros, comparacion=comparacion)


@never_cache
@login_required
@require_safe
def panel_docente(request):
    exigir_admin(request.user)
    curso = exigir_curso_actual(request)
    general = configuracion_general()
    semanal = request.GET.get("unidad") == "semana"
    datos = balance(curso, general, semanal)
    filtrar_adscripciones(request.GET, datos)
    terminos = texto_busqueda(request.GET.get("q", "")).split()
    if terminos:
        datos["filas"] = [f for f in datos["filas"] if coincide_busqueda(f["persona"].get_full_name(), terminos)]
    orden = request.GET.get("orden")
    if orden in ("mas", "menos") and (datos["ocupacion"] is not None or general.reparto_docente == "igual"):
        datos["filas"].sort(key=lambda f: f["diferencia"], reverse=orden == "mas")
    return render(request, "personas/panel_docente.html", {
        **datos, "semanal": semanal, "unidad": "h/semana" if semanal else "h/curso",
        "general": general, "semanas": SEMANAS_CURSO,
    })
