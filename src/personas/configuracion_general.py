from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import ConfiguracionGeneral
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


def configuracion_general():
    return ConfiguracionGeneral.objects.filter(pk=1).first() or ConfiguracionGeneral(pk=1)


def contexto_departamento(request):
    return {"departamento_propio": configuracion_general()}


class GeneralForm(forms.ModelForm):
    class Meta:
        model = ConfiguracionGeneral
        fields = ["nombre_departamento", "siglas_departamento", "codigo_departamento",
                  "centro_referencia", "max_grupos_master", "max_grupos_grado",
                  "considerar_tft", "modalidad_tft", "reparto_docente", "considerar_tesis",
                  "considerar_coordinacion_pie", "considerar_participacion_pie"]
        widgets = {"modalidad_tft": forms.RadioSelect}
        help_texts = {
            "codigo_departamento": "Código que identifica al Departamento en ApiUPM, por ejemplo, D470.",
        }

    def clean_codigo_departamento(self):
        return self.cleaned_data["codigo_departamento"].upper()


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def configurar_general(request):
    exigir_admin(request.user)
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor)
            general = configuracion_general()
            datos = request.POST.copy()
            datos.setdefault("reparto_docente", general.reparto_docente)
            if "considerar_tft" not in datos:
                # Con el selector oculto se mantiene la última fuente guardada.
                datos["modalidad_tft"] = general.modalidad_tft
            form = GeneralForm(datos, instance=general)
            if form.is_valid():
                form.save()
                auditar(actor, actor, "configurar_departamento", campos=form.changed_data)
                messages.success(request, "Configuración general guardada.")
                return redirect("configurar_general")
    else:
        form = GeneralForm(instance=configuracion_general())
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Identidad del Departamento, grupos y dedicación docente", "pestana_admin": "general",
        "descripcion": "El código se aplica al catálogo y a las próximas descargas de ApiUPM. "
                       "Las coordinaciones y los porcentajes ya registrados se conservan.",
    })
