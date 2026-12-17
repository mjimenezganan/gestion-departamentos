from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .autorizaciones_docentes import PENDIENTES, asignaturas_de_autorizaciones, listado_colaboraciones, tramitar_estado
from .cursos import bloquear_curso
from .listados import url_con_filtros
from .models import SolicitudDocente
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


SAL_LOTE = "personas.resolver-lote-autorizaciones"
Estado = SolicitudDocente.Estado
ACCIONES = {
    Estado.DEPARTAMENTO: ("Aprobar por el Departamento", (Estado.SOLICITADA,)),
    Estado.UPM: ("Aprobar por la UPM", (Estado.DEPARTAMENTO,)),
    Estado.DENEGADA: ("Denegar solicitudes", PENDIENTES),
}


def solicitudes_del_lote(curso, actor):
    asignaturas = asignaturas_de_autorizaciones(curso, actor)
    return SolicitudDocente.objects.filter(asignatura__in=asignaturas, estado__in=PENDIENTES).select_related(
        "asignatura__titulacion", "beneficiario",
    ).order_by("asignatura__nombre", "asignatura__titulacion__codigo", "beneficiario__nombre", "pk")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def tramitar_colaboraciones(request):
    exigir_admin(request.user)
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            exigir_admin(actor)
            return resolver_lote(request, curso, actor)

    return redirect(url_con_filtros(request, "colaboraciones") + "#solicitudes-pendientes")


def resolver_lote(request, curso, actor):
    volver = url_con_filtros(request, "colaboraciones") + "#solicitudes-pendientes"
    token = request.POST.get("confirmacion_lote")
    if token:
        try:
            revision = signing.loads(token, salt=SAL_LOTE, max_age=1800)
        except signing.BadSignature:
            messages.error(request, "La confirmación ha caducado o no es válida. Revisa las solicitudes.")
            return redirect(volver)
        if revision[:3] != [actor.pk, curso.pk, curso.fase_id]:
            messages.error(request, "El curso, la fase o la cuenta ha cambiado. Revisa el lote.")
            return redirect(volver)
        destino, ids = revision[3:5]
    else:
        destino = request.POST.get("destino")
        seleccion = request.POST.getlist("solicitudes")
        if not seleccion or any(not pk.isascii() or not pk.isdecimal() or len(pk) > 19 for pk in seleccion):
            messages.error(request, "Selecciona al menos una solicitud pendiente.")
            return redirect(volver)
        ids = sorted(set(map(int, seleccion)))
        if ids[0] < 1 or ids[-1] > 2**63 - 1:
            messages.error(request, "La selección de solicitudes no es válida.")
            return redirect(volver)
    if destino not in ACCIONES:
        messages.error(request, "Elige cómo resolver las solicitudes seleccionadas.")
        return redirect(volver)

    titulo, estados = ACCIONES[destino]
    editable = set(curso.fase.periodos_autorizaciones(actor, editar=True))
    solicitudes = list(solicitudes_del_lote(curso, actor).filter(pk__in=ids))
    if len(solicitudes) != len(ids) or any(
        not editable.intersection(solicitud.asignatura.periodos) or solicitud.estado not in estados
        for solicitud in solicitudes
    ):
        messages.error(request, "Alguna solicitud ya no está disponible para esta acción. Comprueba su estado y el semestre.")
        return redirect(volver)

    estado = [[s.pk, s.estado, s.asignatura_id, s.beneficiario_id, str(s.horas)] for s in solicitudes]
    datos = [actor.pk, curso.pk, curso.fase_id, destino, ids, estado]
    if not token:
        firma = signing.dumps(datos, salt=SAL_LOTE, compress=True)
        return listado_colaboraciones(request, curso, actor, revision_lote={
            "titulo": titulo, "solicitudes": solicitudes, "firma": firma, "volver": volver,
        })
    if datos != revision:
        messages.error(request, "Las solicitudes han cambiado. Revisa de nuevo el lote.")
        return redirect(volver)

    for solicitud in solicitudes:
        anterior = solicitud.estado
        tramitar_estado(solicitud, destino)
        auditar(actor, actor, "estado_solicitud_docente", curso=str(curso), solicitud=solicitud.pk,
                asignatura=solicitud.asignatura_id, anterior=anterior, estado=destino)
    resultado = "denegadas" if destino == Estado.DENEGADA else "aprobadas"
    messages.success(request, f"Solicitudes {resultado} · {len(solicitudes)}")
    return redirect(volver)
