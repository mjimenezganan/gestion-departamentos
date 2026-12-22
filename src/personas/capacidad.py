from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .mead_catalogo import AYUDANTE_DOCTOR, TESIS
from .models import Cargo, Categoria, PeriodoCategoria
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


class MaximoForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["maximo", "tras_dos"]


class TutoriasForm(forms.ModelForm):
    tutorias = forms.IntegerField(min_value=0, max_value=168)

    class Meta:
        model = Categoria
        fields = ["tutorias"]


class ReduccionForm(forms.ModelForm):
    class Meta:
        model = Cargo
        fields = ["reduccion", "limite"]


class NuevoCargoForm(ReduccionForm):
    class Meta(ReduccionForm.Meta):
        fields = ["codigo", "nombre", "reduccion", "limite"]
        labels = {"codigo": "Código único (letras, números, guiones)"}


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def capacidad(request):
    exigir_admin(request.user)
    nuevo = NuevoCargoForm()
    if request.method == "POST":
        bloquear_responsabilidades()
        actor = actor_vigente(request)
        exigir_admin(actor)
        if "figura" in request.POST:
            valor = get_object_or_404(Categoria.objects.exclude(nombre=AYUDANTE_DOCTOR), pk=request.POST["figura"])
            form = MaximoForm(request.POST, instance=valor)
        elif "categoria" in request.POST:
            valor = get_object_or_404(Categoria, pk=request.POST["categoria"])
            form = TutoriasForm(request.POST, instance=valor)
        elif "cargo" in request.POST:
            valor = get_object_or_404(Cargo, pk=request.POST["cargo"])
            form = ReduccionForm(request.POST, instance=valor)
        else:
            nuevo = form = NuevoCargoForm(request.POST)
        if form.is_valid():
            valor = form.save()
            auditar(actor, actor, "configurar_capacidad", valor=str(valor), campos=form.changed_data)
            messages.success(request, f"Guardado · {valor}")
            if isinstance(form, TutoriasForm):
                return redirect(reverse("capacidad", fragment="tutorias"))
            return redirect("capacidad")
        messages.error(request, form.errors.as_text())
    return render(request, "personas/capacidad.html", {
        "pestana_admin": "capacidad", "categorias": Categoria.objects.all(), "figuras": Categoria.objects.exclude(nombre=AYUDANTE_DOCTOR),
        "pendientes": PeriodoCategoria.objects.filter(categoria__nombre=AYUDANTE_DOCTOR).select_related(
            "persona").order_by("persona__last_name", "persona__first_name", "inicio"),
        "cargos": Cargo.objects.exclude(pk=TESIS), "tesis": Cargo.objects.get(pk=TESIS), "nuevo": nuevo,
    })
