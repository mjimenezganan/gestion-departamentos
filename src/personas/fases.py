from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import BooleanField
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .copias import TODO, Alcance, ErrorCopia, crear_copias
from .cursos import bloquear_curso, preparar_tribunales, volver_a_herramienta
from .ediciones import confirmar_estado
from .fases_por_defecto import FASES_POR_DEFECTO
from .models import Curso, FaseCurso, Persona
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


PERMISOS = {
    "TFTs y tesis": (
        ("Acceso a TFTs", "El profesorado solo ve sus trabajos y puede solicitar los del curso en modo real. "
         "Las tutorías de tesis se gestionan desde Administración.", "ver_tft", True),
    ),
    "Asignaturas y Titulaciones": (
        ("Ver catálogo", "", "ver_asignaturas", True),
        ("Editar catálogo", "Añadir, modificar, borrar o restaurar.", False, "editar_asignaturas"),
        ("Importar asignaturas", "Sustituye el catálogo del curso.", False, "importar_asignaturas"),
    ),
    "Coordinadores y Tribunales": (
        ("Ver coordinadores y tribunales", "", "ver_tribunales", True),
        ("Cambios en tribunales", "El profesorado propone cambios en sus tribunales. Administración puede editar y resolver propuestas.",
         "proponer_tribunales", "editar_tribunales"),
        ("Copiar tribunales", "Permite importar tribunales y preparar los del curso anterior. Con permiso de edición de tribunales también permite importar profesores responsables.",
         False, "copiar_tribunales"),
    ),

    "Horarios de tutorías": (
        ("Consultar todos los horarios", "El horario propio siempre está disponible.", "ver_tutorias", True),
        ("Consultar por fecha", "Sin fecha se muestra el último horario guardado.",
         "historial_tutorias", "historial_tutorias_admin"),
        ("Editar tutorías", "El profesorado solo puede editar sus propios horarios.", "editar_tutorias", "administrar_tutorias"),
    ),
    "Colaboraciones y Venias": (
        ("Ver autorizaciones · S1", "", "ver_autorizaciones_s1", True),
        ("Ver autorizaciones · S2", "", "ver_autorizaciones_s2", True),
        ("Editar autorizaciones · S1", "La edición incluye la consulta.", "editar_autorizaciones_s1", "administrar_autorizaciones_s1"),
        ("Editar autorizaciones · S2", "Las asignaturas anuales o indeterminadas se incluyen en ambos semestres.",
         "editar_autorizaciones_s2", "administrar_autorizaciones_s2"),
    ),
    "Carga docente": (
        ("Editar carga docente · S1", "El profesorado solo podrá editar las asignaturas que coordina.",
         "editar_docencia_s1", "administrar_docencia_s1"),
        ("Editar carga docente · S2", "Las asignaturas anuales o indeterminadas se incluyen en ambos semestres.",
         "editar_docencia_s2", "administrar_docencia_s2"),
    ),
}

CAMPOS = [campo for permisos in PERMISOS.values()
          for _, _, docente, admin in permisos for campo in (docente, admin) if isinstance(campo, str)]


class FaseForm(forms.ModelForm):
    class Meta:
        model = FaseCurso
        fields = ["nombre", "orden", "descripcion", *CAMPOS, "publicar_api"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for herramienta, permisos in PERMISOS.items():
            for accion, _, docente, admin in permisos:
                for campo, colectivo in [(docente, "Profesorado"), (admin, "Administración")]:
                    if isinstance(campo, str):
                        self.fields[campo].widget.attrs["aria-label"] = f"{accion} · {colectivo}"
                        if herramienta == "Carga docente" and self.instance.pk == FaseCurso.SOLO_LECTURA:
                            self.fields[campo].disabled = True

    def permisos(self):
        for herramienta, permisos in PERMISOS.items():
            if herramienta == "Carga docente" and self.instance.pk == FaseCurso.SOLO_LECTURA:
                yield herramienta, [(accion, "En Sólo lectura, la carga docente queda cerrada a cambios.", False, False)
                                    for accion, _, _, _ in permisos]
                continue
            yield herramienta, [
                (accion, detalle, self[docente] if isinstance(docente, str) else docente,
                 self[admin] if isinstance(admin, str) else admin)
                for accion, detalle, docente, admin in permisos
            ]


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def configurar_fases(request, codigo=None, crear=False):
    exigir_admin(request.user, direccion=True)
    fases = FaseCurso.objects.all()
    fase = None if crear else (get_object_or_404(fases, pk=codigo) if codigo else fases.first())
    form = FaseForm(request.POST if request.method == "POST" else None, instance=fase)
    if form.is_valid():
        nueva = form.save(commit=False)
        if fase is None:
            nueva.codigo = slugify(nueva.nombre)[:60]
            if not nueva.codigo:
                form.add_error("nombre", "Incluye letras o números en el nombre.")
        if not form.errors:
            try:
                with transaction.atomic():
                    bloquear_responsabilidades()
                    actor = actor_vigente(request)
                    exigir_admin(actor, direccion=True)
                    if fase:
                        get_object_or_404(FaseCurso, pk=fase.pk)
                    nueva.save(force_insert=fase is None)
                    auditar(actor, actor, "configurar_fase", fase=nueva.codigo, campos=form.changed_data)
            except IntegrityError:
                form.add_error("nombre", "Ya existe una fase con ese nombre o identificador.")
            else:
                messages.success(request, "Fase guardada.")
                return redirect("editar_fase", codigo=nueva.pk)
    ptgas = Persona.objects.filter(is_active=True, colectivo=Persona.Colectivo.PTGAS, ptgas_autorizado=True)
    return render(request, "personas/fases.html", {
        "form": form, "fases": fases, "fase": fase, "ptgas": ptgas, "configurar_fases_global": True,
        "pestana_admin": "fases",
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def restaurar_fases(request):
    exigir_admin(request.user, direccion=True)
    if request.method == "POST" and request.POST.get("confirmar") == "1":
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor, direccion=True)
            adicionales = FaseCurso.objects.exclude(pk__in=FASES_POR_DEFECTO)
            afectados = Curso.objects.filter(fase__in=adicionales)
            cursos = list(afectados.values_list("pk", flat=True))
            if cursos:
                try:
                    crear_copias([TODO, *(Alcance(cursos=(curso,)) for curso in cursos)], motivo="cambio_fase")
                except ErrorCopia as error:
                    messages.error(request, str(error))
                    return redirect("restaurar_fases")
            afectados.update(fase_id=FaseCurso.EDICION_INICIAL)
            adicionales.delete()
            # Libera los nombres que se puedan haber intercambiado entre fases.
            for fase in FaseCurso.objects.all():
                FaseCurso.objects.filter(pk=fase.pk).update(nombre=uuid4().hex)
            permisos = {campo.name: campo.get_default() for campo in FaseCurso._meta.fields if isinstance(campo, BooleanField)}
            for codigo, datos in FASES_POR_DEFECTO.items():
                FaseCurso.objects.update_or_create(pk=codigo, defaults=permisos | datos)
            auditar(actor, actor, "restaurar_fases")
        messages.success(request, "Se han restaurado las fases por defecto.")
        return redirect("configurar_fases")
    return render(request, "personas/restaurar_fases.html", {
        "configurar_fases_global": True, "pestana_admin": "fases",
    })


@require_POST
@login_required
@transaction.atomic
def delegar_fases(request, pk):
    bloquear_responsabilidades()
    actor = actor_vigente(request)
    exigir_admin(actor, direccion=True)
    persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk, is_active=True,
                                colectivo=Persona.Colectivo.PTGAS, ptgas_autorizado=True)
    delegar = request.POST.get("delegar") == "1"
    if persona.ptgas_gestiona_fases != delegar and request.POST.get("confirmar") != "1":
        accion = "Delegar el cambio de fase" if delegar else "Retirar la delegación del cambio de fase"
        return confirmar_estado(request, accion, f"¿Quieres {accion.lower()} para {persona.get_full_name()}?",
                                reverse("configurar_fases"), campos=("delegar",))
    persona.ptgas_gestiona_fases = delegar
    persona.save(update_fields=["ptgas_gestiona_fases"])
    auditar(actor, persona, "delegar_fases", habilitado=persona.ptgas_gestiona_fases)
    return redirect("configurar_fases")


@require_POST
@login_required
@transaction.atomic
def cambiar_fase(request, codigo):
    bloquear_responsabilidades()
    actor = actor_vigente(request)
    if not actor.cambia_fases:
        raise PermissionDenied
    curso = bloquear_curso(request)
    destino = get_object_or_404(FaseCurso, pk=codigo)
    volver = volver_a_herramienta(request, curso, actor)
    confirmado = request.POST.get("confirmar") == "1"
    if confirmado and (request.POST.get("curso_confirmado") != str(curso.pk)
                       or request.POST.get("fase_anterior") != curso.fase_id):
        messages.error(request, "El curso o su fase han cambiado. Revisa la fase actual antes de volver a intentarlo.")
        return redirect(volver)
    fases = list(FaseCurso.objects.values_list("pk", flat=True))
    if abs(fases.index(curso.fase_id) - fases.index(destino.pk)) != 1:
        raise PermissionDenied
    if not confirmado:
        return confirmar_estado(request, "Cambiar la fase del curso",
                                f"¿Quieres pasar {curso} de «{curso.fase}» a «{destino}»?",
                                volver, campos=("volver",), curso=curso)
    try:
        crear_copias([TODO, Alcance(cursos=(curso.pk,))], motivo="cambio_fase")
    except ErrorCopia as error:
        messages.error(request, str(error))
        return redirect(volver)
    previo = curso.fase_id
    curso.fase = destino
    curso.save(update_fields=["fase"])
    copiados = preparar_tribunales(curso, actor)
    auditar(actor, actor, "cambio_de_fase", curso=str(curso), anterior=previo, nueva=destino.pk, tribunales=copiados)
    messages.success(request, f"Fase actualizada a {destino}." + (f" Tribunales copiados: {copiados}." if copiados else ""))
    return redirect(volver_a_herramienta(request, curso, actor))
