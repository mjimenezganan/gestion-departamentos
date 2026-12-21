"""Borrado explícito de una ficha personal en todos los cursos."""
from django import forms
from django.contrib import messages
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.decorators import login_required
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import models as m
from .cambios_tribunal import PAPELES
from .historial import retirar_mandatos
from .listados import url_con_filtros
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


class ConfirmarBorrado(forms.Form):
    nombre = forms.CharField(label="Nombre completo", widget=forms.TextInput(attrs={"autocomplete": "off"}))

    def __init__(self, persona, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.esperado = persona.get_full_name() or persona.email

    def clean_nombre(self):
        if self.cleaned_data["nombre"] != self.esperado:
            raise forms.ValidationError("El nombre no coincide. Escríbelo exactamente como aparece arriba.")
        return self.esperado


def retirar_tribunales(persona, docentes):
    for papel in PAPELES:
        m.Tribunal.objects.filter(**{f"{papel}_id__in": docentes}).update(**{papel: None})
    # El histórico almacena también referencias a docentes dentro de su JSON.
    cambios = m.CambioTribunal.objects.filter(Q(autor=persona) | Q(revisor=persona))
    ids = set(cambios.values_list("pk", flat=True))
    for pk, datos in m.CambioTribunal.objects.values_list("pk", "cambios").iterator():
        if any(cambio[lado]["id"] in docentes for cambio in datos.values() for lado in ("anterior", "nuevo")):
            ids.add(pk)
    m.Auditoria.objects.filter(detalle__propuesta__in=ids).delete()
    m.CambioTribunal.objects.filter(pk__in=ids).delete()


def retirar_trabajos(persona):
    trabajos = m.Trabajo.objects.filter(Q(tutor=persona) | Q(cotutor=persona))
    # Una codirección conserva la mitad del otro docente, aun sin asociación local.
    for trabajo in trabajos:
        otra_direccion = trabajo.cotutor_id or trabajo.codirector not in ("", "Sin asociar")
        if trabajo.tutor_id == persona.pk and otra_direccion:
            trabajo.tutor = None
            trabajo.director = ""
            trabajo.save(update_fields=["tutor", "director"])
        elif trabajo.cotutor_id == persona.pk and (trabajo.tutor_id or trabajo.director):
            trabajo.cotutor = None
            trabajo.codirector = "Sin asociar"
            trabajo.save(update_fields=["cotutor", "codirector"])
        else:
            trabajo.delete()


def eliminar_datos(persona, roles):
    retirar_mandatos(persona, roles)
    docentes = set(m.DocenteCurso.objects.filter(persona=persona).values_list("pk", flat=True))
    retirar_tribunales(persona, docentes)
    retirar_trabajos(persona)
    m.SolicitudDocente.objects.filter(Q(autor=persona) | Q(beneficiario_id__in=docentes)).delete()
    m.MiembroComision.objects.filter(docente_id__in=docentes).delete()
    m.HorasDeClase.objects.filter(docente_id__in=docentes).delete()
    m.Incidencia.objects.filter(autor=persona).delete()
    m.Auditoria.objects.filter(Q(actor=persona) | Q(persona=persona) | Q(detalle__titular_anterior=persona.pk)).delete()
    for modelo in (m.DocenteCurso, m.CargoAnual, m.Nombramiento, m.PeriodoCategoria, m.Tutoria, m.VersionHorario):
        modelo.objects.filter(persona=persona).delete()
    sesiones = [s.pk for s in Session.objects.iterator() if s.get_decoded().get(SESSION_KEY) == str(persona.pk)]
    Session.objects.filter(pk__in=sesiones).delete()
    persona.delete()


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def eliminar_persona(request, pk):
    exigir_admin(request.user, direccion=True)
    if pk == request.user.pk:
        raise PermissionDenied
    post = request.method == "POST"
    if post:
        roles = bloquear_responsabilidades()
        actor = actor_vigente(request)
        exigir_admin(actor, direccion=True)
    personas = m.Persona.objects.filter(cuenta_administrativa=False)
    persona = get_object_or_404(personas.select_for_update() if post else personas, pk=pk)
    form = ConfirmarBorrado(persona, request.POST if post else None)
    if form.is_valid():
        eliminar_datos(persona, roles)
        auditar(actor, actor, "eliminar_persona", ficha=pk)
        messages.success(request, "Ficha y datos personales eliminados en todos los cursos.")
        return redirect(url_con_filtros(request, "directorio"))
    return render(request, "personas/eliminar_persona.html", {
        "persona": persona, "form": form, "hoy": timezone.localdate(),
        "mandatos": persona.nombramiento_set.filter(mandato=True).select_related("cargo"),
    })
