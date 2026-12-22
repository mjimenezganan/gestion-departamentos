import csv
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .configuracion_general import configuracion_general
from .cursos import acceso_tft, bloquear_curso, exigir_curso_actual
from .dedicacion import creditos_por_persona, ects_efectivos, horas_tft, limites
from .ediciones import confirmar_estado
from .listados import coincide_busqueda, texto_busqueda
from .models import Persona, Titulacion, Trabajo
from .seguridad import auditar, bloquear_responsabilidades
from .tft_apolo import importar_apolo
from .views import actor_vigente, exigir_admin


class TrabajoForm(forms.ModelForm):
    class Meta:
        model = Trabajo
        fields = ["alumno", "titulo", "titulacion", "ects", "director", "tutor", "codirector", "cotutor", "inicio", "fin"]
        widgets = {"titulo": forms.Textarea(attrs={"rows": 2}), **{
            campo: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}) for campo in ("inicio", "fin")
        }}

    def __init__(self, *args, actor, planes, profesores, **kwargs):
        super().__init__(*args, **kwargs)
        modo = self.instance.modalidad
        if modo == "tesis":
            for k in ("ects", "titulacion", "cotutor"):
                del self.fields[k]
        else:
            del self.fields["inicio"], self.fields["fin"]
            self.fields["ects"].required = True
            self.fields["titulacion"] = forms.ChoiceField(
                label="Titulación", required=modo == "real", choices=[("", "—"), *planes.items()])
        if modo != "upm":
            del self.fields["director"], self.fields["codirector"]
            self.fields["tutor"].required = True
        else:
            self.fields["titulo"].required = True
        for nombre in ("tutor", "cotutor"):
            if nombre in self.fields:
                campo = self.fields[nombre]
                campo.queryset = profesores
                campo.label_from_instance = lambda p: p.get_full_name()
        if not actor.administra:
            self.instance.tutor = actor
            del self.fields["tutor"]

    def clean(self):
        datos = super().clean()
        tutor = datos.get("tutor", self.instance.tutor)
        if tutor and tutor == datos.get("cotutor"):
            self.add_error("cotutor", "Elige a otra persona.")
        if self.instance.modalidad == "upm" and not (datos.get("director") or tutor):
            self.add_error("director", "Indica el nombre original o elige tutor.")
        # Una codirección se registra una sola vez, también si la solicita el segundo docente.
        if datos.get("alumno") and tutor:
            otros = Trabajo.objects.filter(
                curso=self.instance.curso, modalidad=self.instance.modalidad, alumno__iexact=datos["alumno"],
                titulacion=datos.get("titulacion", ""), titulo__iexact=datos.get("titulo", ""),
            ).exclude(pk=self.instance.pk)
            if self.instance.modalidad == "tesis":
                if datos.get("inicio"):
                    otros = otros.exclude(fin__lt=datos["inicio"])
                if datos.get("fin"):
                    otros = otros.exclude(inicio__gt=datos["fin"])
            if otros.filter(Q(tutor=tutor) | Q(cotutor=tutor)).exists():
                raise forms.ValidationError("Ya figura este trabajo para el tutor. Revisa la entrada existente.")
        if self.instance.modalidad == "tesis":
            a, b = limites(self.instance.curso)
            if max(a, datos.get("inicio") or a) > min(b, datos.get("fin") or b):
                raise forms.ValidationError("El periodo debe incluir al menos un día del curso.")
        return datos


def identificador(valor):
    if not valor or not valor.isascii() or not valor.isdigit() or len(valor) > 18:
        raise Http404
    return int(valor)


def profesorado_filtrado(profesores, consulta):
    consulta = consulta.strip()
    if not consulta:
        return profesores
    if consulta.isascii() and consulta.isdigit():  # Enlaces anteriores con el identificador de la ficha.
        return profesores.filter(pk=identificador(consulta))
    terminos = texto_busqueda(consulta).split()
    return [p for p in profesores if coincide_busqueda(p.get_full_name(), terminos)]


def filtrar(request, trabajos, actor, profesores):
    if not actor.administra:
        trabajos = trabajos.filter(Q(tutor=actor) | Q(cotutor=actor))
    elif request.GET.get("profesor"):
        ids = [p.pk for p in profesorado_filtrado(profesores, request.GET["profesor"])]
        trabajos = trabajos.filter(Q(tutor_id__in=ids) | Q(cotutor_id__in=ids))
    if actor.administra and request.GET.get("pendientes"):
        trabajos = trabajos.filter(Q(tutor=None) | (Q(cotutor=None) & ~Q(codirector="")))
    if request.GET.get("plan"):
        trabajos = trabajos.filter(titulacion=request.GET["plan"])
    if texto := request.GET.get("q", "").strip():
        trabajos = trabajos.filter(Q(alumno__icontains=texto) | Q(titulo__icontains=texto)
                                   | Q(director__icontains=texto) | Q(codirector__icontains=texto))
    if estado := ESTADOS.get(request.GET.get("estado")):
        trabajos = trabajos.filter(~Q(modalidad="real") | estado[1])
    return trabajos


ESTADOS = {
    "pendiente": ("Pendiente de aprobación", Q(aprobado=False, no_presentado=False)),
    "aprobado": ("Pendiente de finalización", Q(aprobado=True, finalizado=False, no_presentado=False)),
    "finalizado": ("Finalizado", Q(finalizado=True)),
    "ausente": ("No presentado", Q(no_presentado=True)),
}


def revisar_lote(request, actor, curso, filas, volver, accion):
    exigir_admin(actor)
    finalizar = accion == "finalizar"
    seleccion = filas.filter(ESTADOS["aprobado" if finalizar else "pendiente"][1])
    firma = request.POST.get("confirmacion_lote")
    if firma:
        try:
            revision = signing.loads(firma, salt="lote-tft", max_age=1800)
        except signing.BadSignature:
            messages.error(request, "Confirmación caducada o inválida. Revisa de nuevo la selección.")
            return redirect(volver)
        ids = revision["ids"]
    elif "todos" in request.POST:
        ids = list(seleccion.values_list("pk", flat=True))
    else:
        ids = [identificador(v) for v in request.POST.getlist("seleccion")]
    lote = list(seleccion.filter(pk__in=ids).order_by("pk"))
    if not ids or len(lote) != len(ids):
        messages.warning(request, "Selecciona trabajos de la misma fase pendientes de "
                         + ("finalización." if finalizar else "aprobación."))
        return redirect(volver)
    contenido = [(t.pk, t.alumno, t.titulo, t.titulacion, t.ects, t.tutor_id, t.cotutor_id) for t in lote]
    actual = dict(actor=actor.pk, curso=curso.pk, fase=curso.fase_id, accion=accion, ids=ids,
                  huella=sha256(repr(contenido).encode()).hexdigest())
    if not firma:
        return render(request, "personas/revisar_tft.html", {
            "modo": "real", "accion": accion, "volver": volver, "lote": lote,
            "firma": signing.dumps(actual, salt="lote-tft", compress=True),
        })
    if actual != revision:
        messages.error(request, "La selección ha cambiado. Revisa de nuevo los trabajos.")
        return redirect(volver)
    seleccion.filter(pk__in=ids).update(**({"finalizado": True} if finalizar else {"aprobado": True}))
    auditar(actor, actor, "estado_tft", curso=str(curso), estado=accion, trabajos=ids)
    messages.success(request, f"{len(ids)} trabajos " + ("finalizados." if finalizar else "aprobados."))
    return redirect(volver)


def cambiar_estado(request, actor, curso, filas, volver, accion):
    datos = request.POST
    if accion in {"aprobar", "finalizar"}:
        return revisar_lote(request, actor, curso, filas, volver, accion)
    else:
        t = get_object_or_404(filas, pk=identificador(datos.get("id")))
        if t.finalizado or (t.bloqueado and not actor.administra):
            raise PermissionDenied
        if datos.get("confirmar") != "1":
            etiqueta = "no presentado" if accion == "ausente" else "presentado"
            return confirmar_estado(request, "Presentación del TFT", f"¿Marcar el trabajo de {t.alumno} como {etiqueta}?",
                                    volver, campos=("accion", "curso", "modo", "id"))
        t.no_presentado = accion == "ausente"
        t.bloqueado = actor.administra and t.no_presentado
        t.save(update_fields=["no_presentado", "bloqueado"])
        ids = [t.pk]
    auditar(actor, actor, "estado_tft", curso=str(curso), estado=accion, trabajos=ids)
    messages.success(request, "Estado actualizado.")
    return redirect(volver)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def trabajos(request):
    post = request.method == "POST"
    if post:
        bloquear_responsabilidades()
    actor = actor_vigente(request) if post else request.user
    curso = bloquear_curso(request) if post else exigir_curso_actual(request)
    if not acceso_tft(actor, curso):
        raise PermissionDenied
    modo = configuracion_general().modalidad_tft
    if request.GET.get("tesis"):
        exigir_admin(actor)
        modo = "tesis"
    if post and (request.POST.get("curso") != str(curso.pk) or request.POST.get("modo") != modo):
        raise PermissionDenied
    profesores = Persona.objects.filter(colectivo="pdi").order_by("last_name", "first_name")
    planes = dict(Titulacion.objects.filter(curso=curso, borrada=False).values_list("codigo", "acronimo"))
    base = Trabajo.objects.filter(curso=curso, modalidad=modo).select_related("tutor", "cotutor")
    for codigo in base.exclude(titulacion="").order_by().values_list("titulacion", flat=True).distinct():
        planes.setdefault(codigo, codigo)
    filas = filtrar(request, base, actor, profesores)
    filtros = request.GET.copy()
    editar = filtros.pop("editar", [""])[0]
    volver = reverse("trabajos", query=filtros)
    accion = request.POST.get("accion")
    form = None
    if post and modo == "real" and accion in {"aprobar", "finalizar", "ausente", "presentado"}:
        return cambiar_estado(request, actor, curso, filas, volver, accion)
    if post and accion == "importar" and modo == "upm":
        exigir_admin(actor)
        try:
            archivo = request.FILES.get("archivo")
            texto = archivo.read().decode("utf-8-sig") if archivo else request.POST.get("texto", "")
            cantidad = importar_apolo(curso, texto)
        except (ValueError, csv.Error) as error:
            messages.error(request, str(error))
        else:
            auditar(actor, actor, "importar_tft", curso=str(curso), cantidad=cantidad)
            messages.success(request, f"{cantidad} trabajos incorporados. Se conservan las asociaciones existentes.")
        return redirect(volver)
    if editar and (not post or accion == "guardar"):
        if not actor.administra and modo != "real":
            raise PermissionDenied
        t = Trabajo(curso=curso, modalidad=modo) if editar == "nuevo" else get_object_or_404(filas, pk=identificador(editar))
        if t.finalizado or (not actor.administra and (t.bloqueado or (t.pk and t.tutor_id != actor.pk))):
            raise PermissionDenied
        form = TrabajoForm(request.POST if post else None, instance=t, actor=actor, planes=planes, profesores=profesores)
        if form.is_valid():
            if not actor.administra:
                t.aprobado = False
            form.save()
            auditar(actor, actor, "guardar_trabajo", curso=str(curso), trabajo=t.pk, modalidad=modo)
            messages.success(request, "Trabajo guardado.")
            return redirect(volver)
    elif post:
        raise PermissionDenied

    resumen = []
    criterios = [("profesor", "Profesor"), ("-profesor", "Profesor (descendente)"),
                 ("ects", "ECTS efectivos"), ("-ects", "ECTS efectivos (descendente)")]
    orden = request.GET.get("orden", "profesor")
    if orden not in dict(criterios):
        orden = "profesor"
    if modo != "tesis":
        # El resumen conserva todos los trabajos del curso, con su propio filtro de profesor.
        totales = creditos_por_persona(base if actor.administra else base.filter(Q(tutor=actor) | Q(cotutor=actor)))
        personas = profesorado_filtrado(profesores, request.GET.get("profesor_resumen", "")) if actor.administra else [actor]
        for persona in personas:
            ects = totales[persona.pk]
            resumen.append((persona, ects, horas_tft(ects)))
        resumen.sort(key=lambda fila: texto_busqueda(f"{fila[0].last_name} {fila[0].first_name}"),
                     reverse=orden == "-profesor")
        if orden.lstrip("-") == "ects":
            resumen.sort(key=lambda fila: ects_efectivos(fila[1]), reverse=orden == "-ects")
    for fila in filas:
        fila.plan = planes.get(fila.titulacion, "—")
        fila.modificable = not fila.finalizado and (
            actor.administra or (modo == "real" and fila.tutor_id == actor.pk and not fila.bloqueado)
        )
    return render(request, "personas/trabajos.html", {
        "modo": modo, "filas": filas, "form": form, "volver": volver, "resumen": resumen,
        "estados": [(k, v[0]) for k, v in ESTADOS.items()], "orden": orden, "criterios_orden": criterios,
        "planes": planes, "anterior": curso.inicio - 1,
    })
