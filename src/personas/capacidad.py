from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .ediciones import confirmar_estado
from .mead_catalogo import AYUDANTE_DOCTOR, TESIS, maximos_iniciales
from .models import Cargo, Categoria, PeriodoCategoria
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


class FiguraForm(forms.ModelForm):
    tutorias = forms.IntegerField(label="Tutorías", min_value=0, max_value=168)

    class Meta:
        model = Categoria
        fields = ["maximo", "tras_dos", "tutorias"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.nombre == AYUDANTE_DOCTOR:
            # El máximo depende de clasificar cada contrato como LOU o LOSU.
            self.fields["maximo"].disabled = self.fields["tras_dos"].disabled = True


class NuevaFiguraForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nombre"]
        labels = {"nombre": "Nombre de la figura"}
        widgets = {"nombre": forms.TextInput(attrs={"id": "id_nombre_figura"})}

    def save(self, commit=True):
        self.instance.maximo, self.instance.tras_dos = maximos_iniciales(self.instance.nombre)
        return super().save(commit=commit)


def borrar_figura(request, actor):
    figura = get_object_or_404(Categoria.objects.select_for_update(), pk=request.POST["borrar_figura"])
    volver = reverse("capacidad", fragment="figuras")
    if request.POST.get("confirmar") != "1":
        return confirmar_estado(request, "Eliminar figura de profesorado", f"¿Quieres eliminar «{figura}»?",
                                volver, campos=("borrar_figura",))
    try:
        figura.delete()
    except ProtectedError:
        messages.error(request, f"No se puede eliminar «{figura}». Tiene contratos actuales o históricos asociados.")
    else:
        auditar(actor, actor, "borrar_valor", catalogo="categorias", valor=str(figura))
        messages.success(request, f"Figura eliminada · {figura}")
    return redirect(volver)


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
    nueva = NuevaFiguraForm()
    if request.method == "POST":
        bloquear_responsabilidades()
        actor = actor_vigente(request)
        exigir_admin(actor)
        if "borrar_figura" in request.POST:
            return borrar_figura(request, actor)
        if "nueva_figura" in request.POST:
            nueva = form = NuevaFiguraForm(request.POST)
        elif "figura" in request.POST:
            valor = get_object_or_404(Categoria, pk=request.POST["figura"])
            form = FiguraForm(request.POST, instance=valor)
        elif "cargo" in request.POST:
            valor = get_object_or_404(Cargo, pk=request.POST["cargo"])
            form = ReduccionForm(request.POST, instance=valor)
        else:
            nuevo = form = NuevoCargoForm(request.POST)
        if form.is_valid():
            valor = form.save()
            auditar(actor, actor, "configurar_capacidad", valor=str(valor), campos=form.changed_data)
            messages.success(request, f"Guardado · {valor}")
            if isinstance(valor, Categoria):
                return redirect(reverse("capacidad", fragment="figuras"))
            return redirect("capacidad")
        messages.error(request, form.errors.as_text())
    return render(request, "personas/capacidad.html", {
        "pestana_admin": "capacidad", "figuras": Categoria.objects.all(),
        "nueva": nueva, "sin_regimen": AYUDANTE_DOCTOR,
        "pendientes": PeriodoCategoria.objects.filter(categoria__nombre=AYUDANTE_DOCTOR).select_related(
            "persona").order_by("persona__last_name", "persona__first_name", "inicio"),
        "cargos": Cargo.objects.exclude(pk=TESIS), "tesis": Cargo.objects.get(pk=TESIS), "nuevo": nuevo,
    })
