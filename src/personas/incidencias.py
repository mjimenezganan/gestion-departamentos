from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .ediciones import confirmar_estado
from .models import Incidencia
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


class IncidenciaForm(forms.ModelForm):
    class Meta:
        model = Incidencia
        fields = ["titulo", "texto"]
        widgets = {"texto": forms.Textarea(attrs={"rows": 7})}


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def enviar_incidencia(request):
    if not request.user.is_active:
        raise PermissionDenied
    form = IncidenciaForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        autor = actor_vigente(request)
        if not autor.is_active:
            raise PermissionDenied
        incidencia = form.save(commit=False)
        incidencia.autor = autor
        incidencia.autor_nombre = autor.get_full_name() or autor.username
        incidencia.save()
        messages.success(request, "Incidencia enviada a Administración.")
        return redirect("inicio")
    return render(request, "personas/enviar_incidencia.html", {"form": form})


@never_cache
@login_required
@require_safe
def buzon(request):
    exigir_admin(request.user)
    return render(request, "personas/incidencias.html", {
        "incidencias": Incidencia.objects.all(), "pestana_admin": "incidencias",
    })


@never_cache
@login_required
@require_safe
def detalle(request, pk):
    exigir_admin(request.user)
    incidencia = get_object_or_404(Incidencia, pk=pk)
    return render(request, "personas/incidencias.html", {
        "incidencia": incidencia, "pestana_admin": "incidencias",
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def borrar(request, pk):
    exigir_admin(request.user)
    if request.method == "POST" and request.POST.get("confirmar") == "1":
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor)
            incidencia = get_object_or_404(Incidencia.objects.select_for_update(), pk=pk)
            incidencia.delete()
            auditar(actor, actor, "borrar_incidencia", incidencia=pk)
        messages.success(request, "Incidencia borrada.")
        return redirect("incidencias")
    incidencia = get_object_or_404(Incidencia, pk=pk)
    return confirmar_estado(request, "Borrar incidencia", f"¿Quieres borrar «{incidencia.titulo}»?",
                            reverse("incidencia", args=[pk]))
