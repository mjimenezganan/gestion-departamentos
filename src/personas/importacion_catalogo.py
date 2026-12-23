from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .apiupm import ApiUPM, ErrorApiUPM, validar_endpoint
from .calculo_docente import validar_carga
from .configuracion_general import configuracion_general
from .cursos import (CAMPOS_ASIGNATURA, CAMPOS_TITULACION, bloquear_curso, crear_catalogo, exigir_curso_actual,
                     datos_catalogo, preparar_tribunales)
from .ediciones import confirmar_estado
from .listados import url_con_filtros
from .models import Asignatura, ConfiguracionApiUPM, Curso, DepartamentoCatalogo, GrupoClase, SolicitudDocente, Titulacion, Tribunal
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


ORIGENES = {"apiupm": "Descargar de ApiUPM", "curso": "Copiar de otro curso"}
TRASLADOS = {"responsabilidad": "Importar responsabilidad de otro curso",
             "ignoradas": "Incorporar titulaciones ignoradas de otro curso"}


class CatalogoModificado(Exception):
    pass


class ImportacionForm(forms.Form):
    version = forms.CharField(widget=forms.HiddenInput, max_length=64)
    anterior = forms.ModelChoiceField(label="Curso de origen", queryset=Curso.objects.none())
    confirmar = forms.BooleanField(label="Confirmo que quiero borrar el catálogo actual y sustituirlo por el catálogo importado.")

    def __init__(self, *args, curso, origen, hay_datos, **kwargs):
        super().__init__(*args, **kwargs)
        if origen == "curso":
            self.fields["anterior"].queryset = Curso.objects.filter(
                titulacion__asignatura__borrada=False,
            ).exclude(pk=curso.pk).distinct()
        else:
            del self.fields["anterior"]
        if not hay_datos:
            del self.fields["confirmar"]


class ApiUPMForm(forms.ModelForm):
    class Meta:
        model = ConfiguracionApiUPM
        fields = ["endpoint"]
        labels = {"endpoint": "Dirección base de ApiUPM"}
        help_texts = {"endpoint": "El curso se toma del selector superior y se envía en formato AAAABB. Los planes se obtienen de ApiUPM."}

    def clean_endpoint(self):
        try:
            return validar_endpoint(self.cleaned_data["endpoint"])
        except ErrorApiUPM as error:
            raise ValidationError(str(error)) from error


class TrasladoCatalogoForm(forms.Form):
    anterior = forms.ModelChoiceField(label="Curso de origen", queryset=Curso.objects.none())
    destino = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, curso, operacion, **kwargs):
        super().__init__(*args, **kwargs)
        cursos = Curso.objects.exclude(pk=curso.pk)
        if operacion == "ignoradas":
            cursos = cursos.filter(titulacion__ignorada=True, titulacion__borrada=False)
        else:
            cursos = cursos.filter(
                Exists(asignaturas_con_responsabilidad().filter(titulacion__curso=OuterRef("pk"))),
            )
        self.fields["anterior"].queryset = cursos.distinct()
        if not cursos.exists():
            self.fields["anterior"].help_text = "Todavía no hay otro curso con datos disponibles para este traslado."


def configuracion_apiupm():
    return ConfiguracionApiUPM.objects.filter(pk=1).first() or ConfiguracionApiUPM(pk=1)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def configurar_apiupm(request):
    exigir_admin(request.user)
    form = ApiUPMForm(request.POST if request.method == "POST" else None, instance=configuracion_apiupm())
    if form.is_valid():
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor)
            form.save()
            auditar(actor, actor, "configurar_apiupm", campos=form.changed_data)
        messages.success(request, "Configuración de ApiUPM guardada.")
        return redirect("valores_formularios")
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Parámetros de ApiUPM", "pestana_admin": "valores",
        "descripcion": "El código del Departamento se configura en Administración → General.",
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def trasladar_valores_catalogo(request, operacion):
    if operacion not in TRASLADOS:
        raise Http404
    exigir_admin(request.user)
    curso = exigir_curso_actual(request)
    if not curso.fase.editar_asignaturas:
        raise PermissionDenied
    form = TrasladoCatalogoForm(request.POST if request.method == "POST" else None, curso=curso,
                                operacion=operacion, initial={"destino": curso.pk})
    tipo = "titulaciones" if operacion == "ignoradas" else "asignaturas"
    volver = url_con_filtros(request, "catalogo_docente_tipo", tipo=tipo)
    if form.is_valid():
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor)
            curso = bloquear_curso(request)
            if not curso.fase.editar_asignaturas or curso.pk != form.cleaned_data["destino"]:
                raise PermissionDenied
            anterior = get_object_or_404(Curso.objects.select_for_update().exclude(pk=curso.pk),
                                         pk=form.cleaned_data["anterior"].pk)
            if operacion == "ignoradas":
                # MySQL no permite actualizar la tabla que se consulta en la subconsulta del UPDATE.
                codigos = list(Titulacion.objects.filter(curso=anterior, ignorada=True, borrada=False)
                               .values_list("codigo", flat=True))
                destino = Titulacion.objects.filter(curso=curso, borrada=False)
                coincidencias = destino.filter(codigo__in=codigos)
                pendientes = coincidencias.filter(ignorada=False)
                if not destino.exists():
                    messages.warning(request, "El catálogo está vacío. Importa primero las titulaciones del curso.")
                    return redirect(volver)
                if request.POST.get("confirmar") != "1" and pendientes.exists():
                    return confirmar_estado(
                        request, "Incorporar titulaciones ignoradas",
                        f"¿Quieres marcar como ignoradas en {curso} las {pendientes.count()} titulaciones "
                        f"pendientes que coinciden con las ignoradas en {anterior}?",
                        volver, campos=form.fields,
                    )
                previas = coincidencias.filter(ignorada=True).count()
                total = pendientes.update(ignorada=True)
                mensajes = (f"Titulaciones que se han marcado como ignoradas: {total}. Ya ignoradas: {previas}. "
                            f"Sin coincidencia en el destino: {len(codigos) - previas - total}.")
            else:
                try:
                    with transaction.atomic():
                        total = copiar_responsabilidades(anterior, curso)
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                    return redirect(volver)
                mensajes = f"Porcentajes de responsabilidad actualizados: {total}."
            auditar(actor, actor, "trasladar_" + operacion + "_catalogo", curso=str(curso), origen=str(anterior), total=total)
        messages.success(request, mensajes)
        return redirect(volver)
    descripcion = (
        "Se marcarán como ignoradas las titulaciones del curso de destino que coincidan por código con las ignoradas del curso de origen."
        if operacion == "ignoradas"
        else "Los porcentajes registrados en el curso de origen sobrescribirán los de las asignaturas activas que coincidan por código de asignatura y plan."
    )
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": TRASLADOS[operacion], "volver": volver, "descripcion": descripcion,
        "boton": "Incorporar ignoradas" if operacion == "ignoradas" else "Sobrescribir responsabilidad",
    })


def asignaturas_con_responsabilidad():
    return Asignatura.objects.filter(borrada=False).filter(
        Q(responsabilidad__isnull=False) | ~Q(responsabilidades_externas={}),
    )


def copiar_responsabilidades(anterior, curso):
    origen = asignaturas_con_responsabilidad().filter(titulacion__curso=anterior)
    valores = {(plan, codigo): (propio, externos) for plan, codigo, propio, externos in origen.values_list(
        "titulacion__codigo", "codigo", "responsabilidad", "responsabilidades_externas",
    )}
    cambios = []
    destino = Asignatura.objects.filter(titulacion__curso=curso, borrada=False).select_related("titulacion")
    for ficha in destino:
        valor = valores.get((ficha.titulacion.codigo, ficha.codigo))
        if valor is None:
            continue
        propio, externos = valor
        externos = {codigo: valor for codigo, valor in externos.items() if codigo in ficha.departamentos_implicados}
        if (ficha.responsabilidad, ficha.responsabilidades_externas) != (propio, externos):
            ficha.responsabilidad = propio
            ficha.responsabilidades_externas = externos
            if not ficha.admite_prevision:
                ficha.coordinador_prevision = None
            cambios.append(ficha)
    total = Asignatura.objects.bulk_update(cambios, ["responsabilidad", "responsabilidades_externas", "coordinador_prevision"])
    clases = set(GrupoClase.objects.filter(matriculas__asignatura__in=[f for f in cambios if not f.coordinada])
                 .values_list("pk", flat=True))
    if clases:
        validar_carga(curso, clases)
    return total


def estado_catalogo(curso):
    planes = list(Titulacion.objects.filter(curso=curso).order_by("pk").values_list("pk", "borrada", *CAMPOS_TITULACION))
    materias = list(Asignatura.objects.filter(titulacion__curso=curso).order_by("pk").values_list(
        "pk", "titulacion_id", "borrada", *CAMPOS_ASIGNATURA,
    ))
    version = sha256(repr((curso.pk, planes, materias)).encode()).hexdigest()
    return version, len(planes), len(materias)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def importar_catalogo(request, origen):
    if origen not in ORIGENES:
        raise Http404
    curso = exigir_curso_actual(request)
    if not curso.fase.permite_importar_asignaturas(request.user):
        raise PermissionDenied
    version, planes, asignaturas = estado_catalogo(curso)
    form = ImportacionForm(
        request.POST if request.method == "POST" else None, curso=curso, origen=origen,
        hay_datos=bool(planes), initial={"version": version},
    )
    if form.is_valid():
        if form.cleaned_data["version"] != version:
            messages.error(request, "El catálogo ha cambiado. Revisa los datos antes de volver a confirmar.")
            return redirect(url_con_filtros(request, "importar_catalogo", origen=origen))
        try:
            origen_curso = form.cleaned_data.get("anterior")
            datos = nombres_departamentos = None
            departamento = None
            if origen == "apiupm":
                departamento = configuracion_general().codigo_departamento
                api = ApiUPM(configuracion_apiupm(), curso, departamento=departamento)
                datos = api.catalogo()
                try:
                    nombres_departamentos = api.departamentos()
                except ErrorApiUPM:
                    nombres_departamentos = {}
            sustituir_catalogo(request, version, datos, origen_curso, nombres_departamentos, departamento=departamento)
        except CatalogoModificado:
            messages.error(request, "El catálogo ha cambiado durante la importación. Revísalo antes de volver a confirmar.")
            return redirect(url_con_filtros(request, "importar_catalogo", origen=origen))
        except (ErrorApiUPM, ValidationError) as error:
            form.add_error(None, str(error))
        except IntegrityError:
            form.add_error(None, "El catálogo contiene códigos duplicados o datos incompatibles con la base.")
        else:
            messages.success(request, "El catálogo del curso se ha importado.")
            return redirect(url_con_filtros(request, "catalogo_docente"))
    return render(request, "personas/importar_catalogo.html", {
        "form": form, "titulo": ORIGENES[origen], "planes": planes, "asignaturas": asignaturas,
    })


@transaction.atomic
def sustituir_catalogo(request, version, datos, origen_curso, nombres_departamentos=None, *, departamento=None):
    bloquear_responsabilidades()
    curso = bloquear_curso(request)
    actor = actor_vigente(request)
    if not curso.fase.permite_importar_asignaturas(actor):
        raise PermissionDenied
    actual, planes, _ = estado_catalogo(curso)
    if actual != version:
        raise CatalogoModificado
    if departamento is not None and departamento != configuracion_general().codigo_departamento:
        raise ValidationError("El código del Departamento ha cambiado durante la descarga. Vuelve a importar.")
    if SolicitudDocente.objects.filter(asignatura__titulacion__curso=curso).exists():
        raise ValidationError("El catálogo contiene asignaturas con solicitudes docentes. Corrige las fichas individualmente para conservar las solicitudes.")
    if GrupoClase.objects.filter(curso=curso).exists():
        raise ValidationError("El catálogo tiene grupos de clase vinculados. Corrige las fichas individualmente para conservar la previsión.")
    if origen_curso:
        origen_curso = get_object_or_404(Curso.objects.select_for_update().exclude(pk=curso.pk), pk=origen_curso.pk)
        datos = datos_catalogo(origen_curso)
    if not datos or not any(materias for _, materias in datos):
        raise ValidationError("El origen no contiene asignaturas disponibles para importar.")

    if nombres_departamentos is not None:
        codigos = set(nombres_departamentos)
        codigos.update(codigo for _, materias in datos for materia in materias
                       for codigo in materia["departamentos_participantes"])
        for codigo in codigos.difference(DepartamentoCatalogo.objects.values_list("pk", flat=True)):
            DepartamentoCatalogo.objects.get_or_create(codigo=codigo, defaults={"nombre": nombres_departamentos.get(codigo) or codigo})

    previsiones = list(Asignatura.objects.filter(titulacion__curso=curso, coordinador_prevision__isnull=False)
                       .values_list("titulacion__codigo", "codigo", "coordinador_prevision_id"))
    vinculados = Tribunal.objects.filter(curso=curso, ficha_asignatura__isnull=False)
    antiguas = list(vinculados.values_list("pk", "ficha_asignatura__titulacion__codigo", "ficha_asignatura__codigo"))
    vinculados.update(ficha_asignatura=None)
    Asignatura.objects.filter(titulacion__curso=curso).delete()
    Titulacion.objects.filter(curso=curso).delete()
    nuevas = crear_catalogo(curso, datos)
    for plan, codigo, docente in previsiones:
        if (plan, codigo) in nuevas:
            Asignatura.objects.filter(pk=nuevas[plan, codigo], coordinada=False, responsabilidad__gt=0,
                                      ects__gt=0).update(coordinador_prevision_id=docente)
    for pk, plan, ficha in antiguas:
        if (plan, ficha) in nuevas:
            Tribunal.objects.filter(pk=pk).update(ficha_asignatura_id=nuevas[plan, ficha])
    copiados = preparar_tribunales(curso, actor) if not planes else 0
    auditar(actor, actor, "importar_catalogo", curso=str(curso), tribunales=copiados,
            origen=str(origen_curso) if origen_curso else "ApiUPM", asignaturas=len(nuevas))
