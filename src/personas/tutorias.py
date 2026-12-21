from datetime import date, datetime, time, timedelta
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .cursos import bloquear_curso, exigir_curso_actual
from .ediciones import avisar_edicion_interrumpida, fase_del_formulario, identificador_edicion
from .horarios import duracion, total_minutos
from .listados import coincide_busqueda, texto_busqueda
from .models import Curso, Persona, Tutoria, VersionHorario
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente


def serializar_tramos(tramos):
    return [[t.dia, t.inicio.isoformat(), t.fin.isoformat()] for t in tramos]


def recuperar_tramos(datos):
    return [Tutoria(dia=dia, inicio=time.fromisoformat(inicio), fin=time.fromisoformat(fin))
            for dia, inicio, fin in datos]


def horarios_en_fecha(curso, fecha):
    # Cada cambio conserva el estado anterior. El primer cambio posterior
    # al día consultado contiene el horario que cerró ese día en Madrid.
    if not fecha:
        return {}
    limite = timezone.make_aware(datetime.combine(fecha + timedelta(days=1), time.min))
    horarios = {}
    for version in VersionHorario.objects.filter(curso=curso, cambio__gte=limite).order_by("cambio", "pk"):
        if version.persona_id not in horarios:
            horarios[version.persona_id] = recuperar_tramos(version.tramos)
    return horarios


def version_horario(tutorias, curso, profesor):
    datos = [(t.pk, t.dia, t.inicio.isoformat(), t.fin.isoformat()) for t in tutorias]
    return sha256(repr((curso.pk, profesor.pk, datos)).encode("utf-8")).hexdigest()


class TutoriaForm(forms.ModelForm):
    class Meta:
        model = Tutoria
        fields = ["dia", "inicio", "fin"]
        widgets = {
            campo: forms.TimeInput(format="%H:%M", attrs={"type": "time"})
            for campo in ("inicio", "fin")
        }

    def clean_fin(self):
        fin = self.cleaned_data["fin"]
        inicio = self.cleaned_data.get("inicio")
        if inicio is not None and (inicio.second or inicio.microsecond or fin.second or fin.microsecond):
            raise ValidationError("Introduce las horas con precisión de minutos.")
        if inicio is not None and fin <= inicio:
            raise ValidationError("La hora de fin debe ser posterior a la de inicio.")
        return fin


class HorarioFormSet(forms.BaseFormSet):
    def __init__(self, *args, profesor, administra, **kwargs):
        self.objetivo = profesor.horas_tutorias * 60
        self.administra = administra
        self.total = None
        self.tramos = []
        super().__init__(*args, **kwargs)

    def clean(self):
        if any(self.errors):
            return
        self.tramos = sorted(
            (form.save(commit=False) for form in self.forms if form.cleaned_data and not self._should_delete_form(form)),
            key=lambda tramo: (tramo.dia, tramo.inicio),
        )
        self.total = total_minutos(self.tramos)
        if any(a.dia == b.dia and a.fin > b.inicio for a, b in zip(self.tramos, self.tramos[1:])):
            raise ValidationError("Hay tutorías que se solapan. Revisa los horarios de ese día.")
        if not self.administra and self.total != self.objetivo:
            raise ValidationError(f"El horario suma {duracion(self.total)}. Debe sumar {duracion(self.objetivo)} semanales.")


Horario = forms.formset_factory(
    TutoriaForm, formset=HorarioFormSet, extra=0, can_delete=True, max_num=100, validate_max=True,
)


class ImportarHorarioForm(forms.Form):
    origen = forms.ModelChoiceField(label="Curso de origen", queryset=Curso.objects.none())

    def __init__(self, *args, curso, profesor, **kwargs):
        super().__init__(*args, **kwargs)
        cursos = Tutoria.objects.filter(persona=profesor).values("curso_id")
        self.fields["origen"].queryset = Curso.objects.filter(pk__in=cursos).exclude(pk=curso.pk)


def preparar_horario(tramos, profesor, actor):
    inicial = [{campo: getattr(t, campo) for campo in TutoriaForm.Meta.fields} for t in tramos]
    return Horario(initial=inicial, profesor=profesor, administra=actor.administra, prefix="horario")


def profesorado_activo():
    return Persona.objects.filter(colectivo=Persona.Colectivo.PROFESORADO, is_active=True).prefetch_related("periodocategoria_set__categoria")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def tutorias(request, pk=None, listado=False):
    curso = exigir_curso_actual(request)
    actor = request.user
    consulta = actor.administra or (actor.colectivo == Persona.Colectivo.PROFESORADO and curso.fase.ver_tutorias)
    if (listado or pk is not None) and not consulta:
        raise PermissionDenied
    permite_fecha = curso.fase.historial_tutorias_admin if actor.administra else curso.fase.historial_tutorias
    fecha = None
    if request.GET.get("fecha") and request.method != "GET":
        raise PermissionDenied
    if permite_fecha and request.GET.get("fecha"):
        try:
            fecha = date.fromisoformat(request.GET["fecha"])
        except ValueError:
            raise PermissionDenied
        if fecha > timezone.localdate():
            raise PermissionDenied
    historico = horarios_en_fecha(curso, fecha)
    q = request.GET.get("q", "").strip()
    horas = request.GET.get("horas", "")
    contexto = {"fecha": fecha, "hoy": timezone.localdate(), "consulta": consulta,
                "permite_fecha": permite_fecha, "q": q, "horas": horas}
    if listado or (actor.administra and pk is None):
        if request.method == "POST":
            raise PermissionDenied
        docentes = profesorado_activo().prefetch_related(Prefetch(
            "tutoria_set", queryset=Tutoria.objects.filter(curso=curso), to_attr="tutorias_del_curso",
        ))
        terminos = texto_busqueda(q).split()
        filas = []
        for docente in docentes:
            if terminos and not coincide_busqueda(docente.get_full_name(), terminos):
                continue
            docente.tutorias_del_curso = historico.get(docente.pk, docente.tutorias_del_curso)
            total = total_minutos(docente.tutorias_del_curso)
            previstas = docente.horas_tutorias_en(fecha or timezone.localdate())
            diferencia = total - previstas * 60
            if (horas == "cero" and total != 0 or horas == "menos" and diferencia >= 0
                    or horas == "mas" and diferencia <= 0 or horas == "distintas" and diferencia == 0):
                continue
            filas.append((docente, previstas, duracion(total), diferencia != 0))
        return render(request, "personas/tutorias_listado.html", {**contexto, "filas": filas})

    if pk is not None and not actor.administra and request.method == "POST":
        raise PermissionDenied
    profesor = titular_horario(actor, pk)
    registros = Tutoria.objects.filter(curso=curso, persona=profesor)
    existentes = historico.get(profesor.pk, list(registros))
    version = version_horario(existentes, curso, profesor)
    objetivo = profesor.horas_tutorias_en(fecha or timezone.localdate()) * 60
    total = total_minutos(existentes)
    formset = None
    formulario_importacion = None
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            if pk is not None and not actor.administra:
                raise PermissionDenied
            if not curso.fase.permite_editar_tutorias(actor):
                fase_anterior = fase_del_formulario(request, actor, curso, "tutorias", pk)
                if fase_anterior is not None:
                    motivo = ("La fase del curso ha cambiado." if fase_anterior != curso.fase_id
                              else "La edición de tutorías se ha cerrado.")
                    avisar_edicion_interrumpida(request, motivo)
                    return redirect("tutorias")
                raise PermissionDenied
            profesor = titular_horario(actor, pk)
            registros = Tutoria.objects.filter(curso=curso, persona=profesor)
            existentes = list(registros)
            version = version_horario(existentes, curso, profesor)
            if request.POST.get("version") != version:
                messages.error(request, "El horario se ha actualizado en otra sesión. Revisa el horario actual antes de volver a guardar.")
                return redirect("editar_tutorias", pk=pk) if pk else redirect("tutorias")
            if request.POST.get("accion") == "importar_tutorias":
                formulario_importacion = ImportarHorarioForm(request.POST, curso=curso, profesor=profesor)
                tramos = existentes
                if formulario_importacion.is_valid():
                    origen = formulario_importacion.cleaned_data["origen"]
                    tramos = list(Tutoria.objects.filter(curso=origen, persona=profesor))
                    messages.info(request, f"Horario de {origen} cargado en el formulario. Revísalo antes de guardar.")
                formset = preparar_horario(tramos, profesor, actor)
                total = total_minutos(tramos)
            else:
                formset = Horario(request.POST, profesor=profesor, administra=actor.administra, prefix="horario")
                valido = formset.is_valid()
                if formset.total is not None:
                    total = formset.total
                if valido:
                    if serializar_tramos(existentes) != serializar_tramos(formset.tramos):
                        VersionHorario.objects.create(curso=curso, persona=profesor, cambio=timezone.now(),
                                                      tramos=serializar_tramos(existentes))
                    registros.delete()
                    for tramo in formset.tramos:
                        tramo.persona, tramo.curso = profesor, curso
                    Tutoria.objects.bulk_create(formset.tramos)
                    auditar(actor, profesor, "guardar_horario_tutorias", curso=str(curso),
                            minutos=total, minutos_previstos=formset.objetivo)
                    if total != formset.objetivo:
                        messages.warning(request, f"Horario guardado con {duracion(total)} de {duracion(formset.objetivo)} semanales previstas.")
                    else:
                        messages.success(request, "Horario de tutorías guardado.")
                    return redirect("editar_tutorias", pk=pk) if pk else redirect("tutorias")
    elif not fecha and (actor.administra or pk is None) and curso.fase.permite_editar_tutorias(actor):
        formset = preparar_horario(existentes, profesor, actor)
    if formset is not None and formulario_importacion is None:
        opciones = ImportarHorarioForm(curso=curso, profesor=profesor)
        if opciones.fields["origen"].queryset.exists():
            formulario_importacion = opciones
    return render(request, "personas/tutorias.html", {
        **contexto, "ultimo_cambio": VersionHorario.objects.filter(curso=curso, persona=profesor).first() if not fecha else None,
        "profesor": profesor, "tutorias": existentes, "formset": formset, "version": version,
        "previstas": objetivo // 60, "objetivo": objetivo, "total": duracion(total), "horario_completo": total == objetivo,
        "form_importacion": formulario_importacion,
        "edicion": identificador_edicion(actor, curso, "tutorias", pk) if formset is not None else "",
    })


def titular_horario(actor, pk):
    if pk is not None:
        return get_object_or_404(profesorado_activo(), pk=pk)
    if not actor.is_active or actor.colectivo != Persona.Colectivo.PROFESORADO:
        raise PermissionDenied
    return actor
