from django.contrib import messages
from django.core import signing
from django.shortcuts import render


SAL_EDICION = "personas.formulario-docente"


def identificador_edicion(actor, curso, herramienta, registro=None):
    if actor.administra:
        return ""
    return signing.dumps([actor.pk, curso.pk, herramienta, registro, curso.fase_id], salt=SAL_EDICION)


def fase_del_formulario(request, actor, curso, herramienta, registro=None):
    firma = request.POST.get("edicion", "")
    if actor.administra or not firma:
        return None
    try:
        datos = signing.loads(firma, salt=SAL_EDICION)
    except signing.BadSignature:
        return None
    if datos[:4] == [actor.pk, curso.pk, herramienta, registro]:
        return datos[4]
    return None


def avisar_edicion_interrumpida(request, motivo):
    messages.error(request, f"{motivo} Los cambios que enviaste se han descartado. Tendrás que rehacer tus ediciones.")


def confirmar_estado(request, titulo, mensaje, volver, *, campos=(), curso=None, adicionales=()):
    datos = [(campo, valor) for campo in campos for valor in request.POST.getlist(campo)]
    datos.extend(adicionales)
    if curso is not None:
        datos.extend([("curso_confirmado", curso.pk), ("fase_anterior", curso.fase_id)])
    return render(request, "personas/confirmar_estado.html", {
        "titulo": titulo, "mensaje": mensaje, "volver": volver, "datos": datos,
    })
