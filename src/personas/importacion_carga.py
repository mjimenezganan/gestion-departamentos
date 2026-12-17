from collections import defaultdict

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.formats import number_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .calculo_docente import clases_del_curso
from .carga_docente import MAX_SUBGRUPOS, docentes_del_grupo, esta_editable, grupos_de_asignatura
from .cursos import acceso_carga_docente, asignaturas_de_carga, exigir_curso_actual
from .grupos_matricula import claves_grupos_computables
from .listados import texto_busqueda
from .models import Curso, DocenteCurso, GrupoClase


def opciones(valores):
    return JsonResponse({"opciones": list(valores)})


def entero_parametro(request, nombre):
    valor = request.GET.get(nombre, "")
    if not valor or len(valor) > 10 or not valor.isascii() or not valor.isdecimal():
        raise Http404
    return int(valor)


@never_cache
@login_required
@require_safe
def importar_grupo(request, pk):
    actor = request.user
    curso = exigir_curso_actual(request)
    if not acceso_carga_docente(actor, curso):
        raise PermissionDenied
    ficha = get_object_or_404(asignaturas_de_carga(curso, actor), pk=pk)
    periodo, codigo = request.GET.get("periodo"), request.GET.get("codigo")
    if (periodo, codigo) not in claves_grupos_computables(ficha):
        raise Http404
    destino = clases_del_curso(curso).filter(
        matriculas__asignatura=ficha, matriculas__periodo=periodo, matriculas__codigo=codigo,
    ).first() or GrupoClase(curso=curso, periodo=periodo)
    if (not ficha.reporte_docencia_habilitado or periodo not in curso.fase.periodos_editables_docencia(actor)
            or (destino.pk and not esta_editable(destino, actor, curso))):
        raise PermissionDenied

    if "curso" not in request.GET:
        cursos = Curso.objects.select_related("fase").order_by("-inicio")
        return opciones((anio.pk, str(anio)) for anio in cursos
                        if acceso_carga_docente(actor, anio))
    origen = get_object_or_404(Curso.objects.select_related("fase"), pk=entero_parametro(request, "curso"))
    if not acceso_carga_docente(actor, origen):
        raise PermissionDenied
    fichas = asignaturas_de_carga(origen, actor)
    if "titulacion" not in request.GET:
        planes = fichas.order_by("titulacion__nombre", "titulacion__codigo").values_list(
            "titulacion_id", "titulacion__codigo", "titulacion__nombre",
        ).distinct()
        return opciones((plan, f"{nombre} · {codigo}") for plan, codigo, nombre in planes)
    fichas = fichas.filter(titulacion_id=entero_parametro(request, "titulacion"))
    if "asignatura" not in request.GET:
        return opciones((materia.pk, f"{materia.nombre} · {materia.codigo}") for materia in fichas)
    materia = get_object_or_404(fichas, pk=entero_parametro(request, "asignatura"))
    clases = clases_del_curso(origen).filter(matriculas__asignatura=materia).distinct()
    grupos = {}
    for semestre, codigo_grupo, clase in grupos_de_asignatura(materia, clases):
        if clase and clase.pk == destino.pk:
            continue
        clave = str(clase.pk) if clase else f"matricula:{semestre}:{codigo_grupo}"
        nombre = clase.nombre_union if clase and clase.nombre_union else f"Grupo {codigo_grupo}"
        filas = clase.horas.all() if clase else ()
        total = sum(fila.horas for fila in filas)
        detalle = f"{number_format(total.normalize())} h guardadas" if total else "Sin horas guardadas"
        grupos[clave] = (clase, f"{nombre} · {semestre} · {origen} · {detalle}", bool(total))
    if "grupo" not in request.GET:
        return opciones((clave, etiqueta, tiene_horas) for clave, (_, etiqueta, tiene_horas) in grupos.items())
    grupo = grupos.get(request.GET["grupo"])
    if not grupo:
        raise Http404
    clase, _, tiene_horas = grupo
    if not tiene_horas:
        return JsonResponse({"error": f"Este grupo de {origen} no tiene horas guardadas para importar."}, status=400)
    return datos_de_importacion(curso, ficha, destino, clase)


def datos_de_importacion(curso, ficha, destino, origen):
    if origen.subgrupos > MAX_SUBGRUPOS and origen.subgrupos != destino.subgrupos:
        return JsonResponse({"error": f"El grupo de origen tiene más de {MAX_SUBGRUPOS} subgrupos."}, status=400)
    fichas = {m.asignatura for m in destino.matriculas.all()} if destino.pk else {ficha}
    ids = {pk for _, opciones_grupo in docentes_del_grupo(curso, fichas, destino) for pk, _ in opciones_grupo}
    docentes_destino = list(DocenteCurso.objects.filter(pk__in=ids))
    filas = defaultdict(dict)
    sin_equivalente = set()
    fuentes = {}
    for docente in {registro.docente for registro in origen.horas.all()}:
        if origen.curso_id == curso.pk:
            candidatos = [docente.pk] if docente.pk in ids else []
        else:
            candidatos = [otro.pk for otro in docentes_destino if mismo_docente(docente, otro)]
        if len(candidatos) != 1 or candidatos[0] in fuentes.values():
            sin_equivalente.add(str(docente))
        else:
            fuentes[docente.pk] = candidatos[0]
    if sin_equivalente:
        nombres = ", ".join(sorted(sin_equivalente))
        return JsonResponse({"error": f"El grupo de destino no tiene una ficha docente disponible e inequívoca para {nombres}."}, status=400)
    for registro in origen.horas.all():
        filas[fuentes[registro.docente_id]][registro.subgrupo] = str(registro.horas)
    return JsonResponse({
        "subgrupos": origen.subgrupos,
        "filas": [{"docente": docente, "horas": horas} for docente, horas in filas.items()],
    })


def mismo_docente(origen, destino):
    if origen.tipo != destino.tipo:
        return False
    if origen.persona_id or destino.persona_id:
        return origen.persona_id == destino.persona_id
    if origen.departamento_upm_id and destino.departamento_upm_id and origen.departamento_upm_id != destino.departamento_upm_id:
        return False
    return texto_busqueda(origen.nombre) == texto_busqueda(destino.nombre)
