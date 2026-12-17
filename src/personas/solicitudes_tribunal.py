from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .cambios_tribunal import PAPELES, aceptar_solicitudes, rechazar_solicitud, solicitudes_pendientes, ultimas_solicitudes
from .cursos import bloquear_curso, tribunales_del_curso
from .listados import url_con_filtros
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


SAL_RESOLUCION = "personas.resolver-solicitudes-tribunales"


@never_cache
@login_required
@require_POST
@transaction.atomic
def aceptar_cambios_tribunales(request):
    exigir_admin(request.user)
    bloquear_responsabilidades()
    curso = bloquear_curso(request)
    actor = actor_vigente(request)
    exigir_admin(actor)
    volver = url_con_filtros(request, "tribunales")
    token = request.POST.get("confirmacion")
    decision = request.POST.get("decision")
    if token:
        if decision not in {"aceptar", "rechazar"}:
            messages.error(request, "Elige si quieres aceptar o rechazar la selección.")
            return redirect(volver)
        try:
            revision = signing.loads(token, salt=SAL_RESOLUCION, max_age=1800)
        except signing.BadSignature:
            messages.error(request, "La confirmación ha caducado o no es válida. Revisa las solicitudes.")
            return redirect(volver)
        if revision[:3] != [actor.pk, curso.pk, curso.fase_id]:
            messages.error(request, "Ha cambiado el curso, su fase o la cuenta activa. Vuelve a revisar las solicitudes.")
            return redirect(volver)
        individual, seleccion = revision[3:5]
    else:
        identificadores = request.POST.getlist("tribunales")
        if not identificadores or any(not pk.isascii() or not pk.isdecimal() or len(pk) > 19 for pk in identificadores):
            messages.error(request, "Selecciona al menos un tribunal con solicitudes pendientes.")
            return redirect(volver)
        seleccion = sorted(set(map(int, identificadores)))
        if seleccion[0] < 1 or seleccion[-1] > 2**63 - 1:
            messages.error(request, "La selección de tribunales no es válida.")
            return redirect(volver)
        individual = len(seleccion) == 1 and request.POST.get("individual") == "1"
    if not curso.fase.editar_tribunales:
        messages.error(request, "La fase del curso no permite resolver solicitudes de cambio.")
        return redirect(volver)
    tribunales = list(tribunales_del_curso(curso).filter(pk__in=seleccion)
                      .select_related("ficha_asignatura__titulacion").order_by("pk"))
    pendientes = solicitudes_pendientes(seleccion)
    if len(tribunales) != len(seleccion) or any(not pendientes[pk] for pk in seleccion):
        messages.error(request, "Algún tribunal de la selección ya no tiene solicitudes pendientes o no está disponible.")
        return redirect(volver)
    if individual:
        volver = url_con_filtros(request, "editar_tribunal", pk=seleccion[0])

    filas = [(tribunal, pendientes[tribunal.pk], ultimas_solicitudes(pendientes[tribunal.pk])) for tribunal in tribunales]
    estado = [[
        tribunal.pk,
        [getattr(tribunal, f"{papel}_id") for papel in PAPELES],
        [solicitud.pk for solicitud in solicitudes],
        [[papel, pk, detalle["anterior"]["id"], detalle["nuevo"]["id"]] for papel, (pk, detalle) in sorted(ultimas.items())],
    ] for tribunal, solicitudes, ultimas in filas]
    datos = [actor.pk, curso.pk, curso.fase_id, individual, seleccion, estado]
    if not token:
        return render(request, "personas/aceptar_solicitudes_tribunal.html", {
            "filas": filas, "volver": volver, "pestana_tribunales": "tribunales",
            "confirmacion": signing.dumps(datos, salt=SAL_RESOLUCION, compress=True),
            "intencion": request.POST.get("intencion"),
        })
    if datos != revision:
        messages.error(request, "Las designaciones o las solicitudes han cambiado. Vuelve a revisar la selección.")
        return redirect(volver)

    if decision == "rechazar":
        total = 0
        for tribunal, solicitudes, _ in filas:
            for solicitud in solicitudes:
                rechazar_solicitud(solicitud, actor)
                auditar(actor, actor, "resolver_cambio_tribunal", curso=str(curso), tribunal=tribunal.pk,
                        propuesta=solicitud.pk, estado=solicitud.estado)
                total += 1
        messages.success(request, f"Se han rechazado {total} solicitudes." if total > 1 else "Solicitud rechazada.")
        return redirect(volver)

    aplicados = 0
    for tribunal, solicitudes, ultimas in filas:
        nombre = tribunal.ficha_asignatura.nombre if tribunal.ficha_asignatura_id else tribunal.asignatura
        try:
            with transaction.atomic():
                aceptar_solicitudes(tribunal, actor, solicitudes, ultimas)
                auditar(actor, actor, "aceptar_solicitudes_tribunal", curso=str(curso), tribunal=tribunal.pk,
                        solicitudes_por_puesto={papel: pk for papel, (pk, _) in ultimas.items()})
        except ValidationError as error:
            messages.error(request, f"«{nombre}». {error.messages[0]}")
        else:
            aplicados += 1
    if aplicados:
        mensajes = "Se han aplicado las solicitudes del tribunal." if aplicados == 1 else (
            f"Se han aplicado las solicitudes de {aplicados} tribunales."
        )
        messages.success(request, mensajes)
    return redirect(volver)
