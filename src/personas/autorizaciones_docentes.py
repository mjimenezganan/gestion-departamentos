from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .cursos import asignaturas_activas, bloquear_curso, exigir_curso_actual
from .ediciones import avisar_edicion_interrumpida, confirmar_estado, fase_del_formulario, identificador_edicion
from .grupos_matricula import grupos_computables
from .listados import coincide_busqueda, texto_busqueda, url_con_filtros
from .models import Asignatura, DocenteCurso, SolicitudDocente
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente


HORAS_POR_ECTS = Decimal("12")
# Modalidad: horas máximas por persona y curso, y fracción máxima por asignatura.
LIMITES = {
    DocenteCurso.Tipo.PRE: (Decimal("60"), Decimal("0.30")),
    DocenteCurso.Tipo.POST: (Decimal("80"), Decimal("0.40")),
}
TIPOS = [tipo for tipo in DocenteCurso.Tipo if tipo in (*LIMITES, DocenteCurso.Tipo.VENIA)]
PENDIENTES = (SolicitudDocente.Estado.SOLICITADA, SolicitudDocente.Estado.DEPARTAMENTO)


class SolicitudForm(forms.Form):
    nombre = forms.CharField(label="Nombre completo de la persona beneficiaria", max_length=200)
    tipo = forms.ChoiceField(label="Modalidad", choices=[(tipo.value, tipo.label) for tipo in TIPOS])
    horas = forms.DecimalField(label="Horas solicitadas", min_value=Decimal("0.01"), max_digits=7, decimal_places=2)


class AltaSolicitudForm(SolicitudForm):
    asignatura = forms.ModelChoiceField(label="Asignatura", queryset=Asignatura.objects.none())
    field_order = ["asignatura", "tipo", "nombre", "horas"]

    def __init__(self, *args, asignaturas, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asignatura"].queryset = asignaturas


def asignaturas_de_autorizaciones(curso, actor):
    """Asignaturas sobre las que el actor puede intervenir, antes de aplicar la fase."""
    fichas = asignaturas_activas(curso).filter(coordinada=True)
    if not actor.administra:
        fichas = fichas.filter(coordinada=True, tribunal__curso=curso, tribunal__coordinador__persona=actor,
                               tribunal__coordinador__activo=True)
    return fichas


def horas_maximas(asignatura):
    return (asignatura.ects or Decimal("0")) * HORAS_POR_ECTS * len(grupos_computables(asignatura))


def validar_limites(form, asignatura, tipo, horas_solicitadas, otras):
    if tipo not in LIMITES:
        return
    limite_curso, porcentaje_asignatura = LIMITES[tipo]
    horas_ya_solicitadas = otras.aggregate(total=Sum("horas", default=Decimal("0")))["total"]
    horas_solicitadas_curso = horas_ya_solicitadas + horas_solicitadas
    horas_maximas_asignatura = horas_maximas(asignatura)
    if horas_solicitadas_curso > limite_curso:
        form.add_error("horas", f"La persona acumularía {horas_solicitadas_curso:g} horas en esta modalidad. "
                                f"El máximo por curso es {limite_curso:g}.")
    if not horas_maximas_asignatura:
        if not asignatura.ects:
            form.add_error("horas", "La asignatura necesita un valor de ECTS superior a cero en el catálogo.")
        if not grupos_computables(asignatura):
            form.add_error("horas", "La asignatura no tiene grupos incluidos en el cómputo. Revisa sus grupos de matrícula.")
    elif horas_solicitadas > horas_maximas_asignatura * porcentaje_asignatura:
        limite_asignatura = horas_maximas_asignatura * porcentaje_asignatura
        form.add_error("horas", f"El máximo en esta asignatura es de {limite_asignatura:g} horas "
                                f"({porcentaje_asignatura:.0%} de {horas_maximas_asignatura:g}).")


def guardar_solicitud(form, asignatura, solicitud, curso, actor):
    nombre = " ".join(form.cleaned_data["nombre"].split())
    tipo = form.cleaned_data["tipo"]
    horas = form.cleaned_data["horas"]
    equivalentes = [docente for docente in DocenteCurso.objects.filter(curso=curso, tipo=tipo)
                    if texto_busqueda(docente.nombre) == texto_busqueda(nombre)]
    existentes = SolicitudDocente.objects.filter(beneficiario__in=equivalentes, vigente=True).exclude(pk=solicitud.pk)
    if existentes.filter(asignatura=asignatura).exists():
        form.add_error("nombre", "Ya existe una solicitud para esta persona, modalidad y asignatura.")
        return False
    validar_limites(form, asignatura, tipo, horas, existentes)
    if form.errors:
        return False
    beneficiario = next((docente for docente in equivalentes if docente.pk == solicitud.beneficiario_id), None)
    if beneficiario is None:
        beneficiario = equivalentes[0] if equivalentes else DocenteCurso.objects.create(
            curso=curso, tipo=tipo, nombre=nombre,
        )
    if solicitud.beneficiario_id != beneficiario.pk or solicitud.horas != horas:
        solicitud.estado = SolicitudDocente.Estado.SOLICITADA
    solicitud.beneficiario = beneficiario
    solicitud.horas = horas
    solicitud.save()
    auditar(actor, actor, "guardar_solicitud_docente", curso=str(curso), solicitud=solicitud.pk,
            asignatura=asignatura.pk, modalidad=tipo, horas=str(horas))
    return True


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def nueva_colaboracion(request):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return alta_solicitud(request, bloquear_curso(request), actor_vigente(request))
    if request.user.administra:
        parametros = request.GET.copy()
        parametros["alta"] = "1"
        return redirect(reverse("colaboraciones", query=parametros, fragment="alta-solicitud"))
    return alta_solicitud(request, exigir_curso_actual(request), request.user)


def formulario_alta(request, curso, actor, periodos, datos=None):
    activas = asignaturas_de_autorizaciones(curso, actor)
    admitidas = [ficha.pk for ficha in activas.only("pk", "imparticion") if periodos.intersection(ficha.periodos)]
    asignaturas = activas.filter(pk__in=admitidas).select_related("titulacion")
    return AltaSolicitudForm(datos, asignaturas=asignaturas,
                            initial={"asignatura": request.GET.get("asignatura")})


def alta_solicitud(request, curso, actor):
    herramienta = "nueva_colaboracion"
    parametros = request.GET.copy()
    parametros.pop("alta", None)
    volver = reverse("colaboraciones", query=parametros)
    periodos = set(curso.fase.periodos_autorizaciones(actor, editar=True))
    es_post = request.method == "POST"
    if not periodos:
        if es_post and fase_del_formulario(request, actor, curso, herramienta) is not None:
            avisar_edicion_interrumpida(request, "La fase ya no admite nuevas solicitudes.")
            return redirect(volver)
        raise PermissionDenied
    form = formulario_alta(request, curso, actor, periodos, datos=request.POST if es_post else None)
    if es_post and form.is_valid():
        asignatura = form.cleaned_data["asignatura"]
        solicitud = SolicitudDocente(asignatura=asignatura, autor=actor)
        if guardar_solicitud(form, asignatura, solicitud, curso, actor):
            messages.success(request, "Solicitud guardada.")
            if actor.administra:
                return redirect(volver)
            return redirect(url_con_filtros(request, "autorizaciones_asignatura", pk=asignatura.pk))
    if actor.administra:
        return listado_colaboraciones(request, curso, actor, form=form, volver_alta=volver)
    return render(request, "personas/nueva_colaboracion.html", {
        "form": form if es_post or form.fields["asignatura"].queryset.exists() else None, "volver": volver,
        "edicion": identificador_edicion(actor, curso, herramienta), "curso_actual": curso,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def colaboraciones(request):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return alta_solicitud(request, bloquear_curso(request), actor_vigente(request))
    return listado_colaboraciones(request, exigir_curso_actual(request), request.user)


def listado_colaboraciones(request, curso, actor, form=None, revision_lote=None, volver_alta=None):
    periodos = curso.fase.periodos_autorizaciones(actor)
    if not periodos:
        raise PermissionDenied
    editables = set(curso.fase.periodos_autorizaciones(actor, editar=True))
    semestre = request.GET.get("semestre", "")
    if semestre in {"1S", "2S"}:
        # Las anuales o indeterminadas aparecen en cada semestre habilitado.
        periodos = (semestre, "A", "I") if semestre in periodos else ()
    else:
        semestre = ""
    consulta = request.GET.get("q", "")
    terminos = texto_busqueda(consulta).split()
    vigentes = SolicitudDocente.objects.filter(vigente=True).select_related("beneficiario").order_by("beneficiario__nombre", "pk")
    asignaturas = Asignatura.objects.filter(titulacion__curso=curso).filter(
        Exists(vigentes.filter(asignatura_id=OuterRef("pk"))),
    ).select_related("titulacion").prefetch_related(Prefetch("solicitudes_docentes", queryset=vigentes, to_attr="solicitudes_visibles"))
    filas = []
    pendientes = []
    for ficha in asignaturas:
        if not set(ficha.periodos).intersection(periodos) or not coincide_busqueda(
            f"{ficha} {ficha.titulacion.nombre} " + " ".join(str(s.beneficiario) for s in ficha.solicitudes_visibles), terminos,
        ):
            continue
        ficha.nombres_solicitantes = "; ".join(str(solicitud.beneficiario) for solicitud in ficha.solicitudes_visibles)
        por_resolver = [solicitud for solicitud in ficha.solicitudes_visibles if solicitud.estado in PENDIENTES]
        ficha.pendientes_departamento = sum(solicitud.estado == SolicitudDocente.Estado.SOLICITADA for solicitud in por_resolver)
        ficha.pendientes_upm = len(por_resolver) - ficha.pendientes_departamento
        if actor.administra and (not semestre or semestre in editables) and editables.intersection(ficha.periodos) and not (
            ficha.borrada or ficha.titulacion.borrada or ficha.titulacion.ignorada
        ):
            pendientes.extend(por_resolver)
        filas.append(ficha)
    if actor.administra and editables and form is None:
        form = formulario_alta(request, curso, actor, editables)
        if not form.fields["asignatura"].queryset.exists():
            form = None
    return render(request, "personas/autorizaciones_docentes.html", {
        "filas": filas, "semestre": semestre, "q": consulta, "puede_anadir": bool(editables),
        "pendientes": pendientes, "form": form, "revision_lote": revision_lote,
        "abrir_alta": bool(form and (form.is_bound or request.GET.get("alta"))),
        "volver": volver_alta or reverse("colaboraciones", query={k: v for k, v in request.GET.items() if k != "alta"}),
        "titulo": "Colaboraciones docentes y Venias docendi",
    })


def tramitar_estado(solicitud, destino):
    estado = SolicitudDocente.Estado
    transiciones = {
        estado.SOLICITADA: {estado.DEPARTAMENTO, estado.DENEGADA},
        estado.DEPARTAMENTO: {estado.UPM, estado.SOLICITADA, estado.DENEGADA},
        estado.UPM: {estado.DEPARTAMENTO},
    }
    if destino not in transiciones.get(solicitud.estado, ()):
        return False
    solicitud.estado = destino
    solicitud.save(update_fields=["estado"])
    return True


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def autorizaciones_asignatura(request, pk, solicitud_pk=None):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return ficha_autorizaciones(request, bloquear_curso(request), actor_vigente(request), pk, solicitud_pk)
    return ficha_autorizaciones(request, exigir_curso_actual(request), request.user, pk, solicitud_pk)


def ficha_autorizaciones(request, curso, actor, pk, solicitud_pk):
    volver = url_con_filtros(request, "colaboraciones")
    herramienta = "autorizaciones_docentes"
    editable = curso.fase.periodos_autorizaciones(actor, editar=True)
    visible = curso.fase.periodos_autorizaciones(actor)
    propias = asignaturas_de_autorizaciones(curso, actor)
    registradas = SolicitudDocente.objects.filter(asignatura_id=OuterRef("pk"), vigente=True)
    asignatura = Asignatura.objects.filter(titulacion__curso=curso, pk=pk).filter(
        Q(pk__in=propias) | Exists(registradas),
    ).select_related("titulacion").first()
    firma = fase_del_formulario(request, actor, curso, herramienta, pk) if request.method == "POST" else None
    if asignatura is None or not set(asignatura.periodos).intersection(visible):
        if firma is not None:
            avisar_edicion_interrumpida(request, "Han cambiado la disponibilidad de la asignatura o tus permisos.")
            return redirect(volver)
        raise PermissionDenied
    puede_editar = bool(set(asignatura.periodos).intersection(editable)) and propias.filter(pk=pk).exists()
    solicitudes = asignatura.solicitudes_docentes.filter(vigente=True).select_related("beneficiario", "autor").order_by("beneficiario__nombre")
    solicitud = (get_object_or_404(solicitudes, pk=solicitud_pk) if solicitud_pk else
                 SolicitudDocente(asignatura=asignatura, autor=actor))
    es_autor = solicitud.autor_id == actor.pk
    puede_modificar = puede_editar and (actor.administra or es_autor)
    ficha = url_con_filtros(request, "autorizaciones_asignatura", pk=pk)
    formulario = None
    if request.method == "POST":
        if not puede_editar:
            if firma is not None:
                avisar_edicion_interrumpida(request, "La fase o la coordinación de la asignatura han cambiado.")
                return redirect(ficha)
            raise PermissionDenied
        accion = request.POST.get("accion")
        if accion == "estado" and actor.administra and solicitud.pk:
            anterior = solicitud.estado
            retiradas = {SolicitudDocente.Estado.DEPARTAMENTO: SolicitudDocente.Estado.SOLICITADA,
                         SolicitudDocente.Estado.UPM: SolicitudDocente.Estado.DEPARTAMENTO}
            destino = request.POST.get("estado")
            if destino == retiradas.get(anterior) and tramitar_estado(solicitud, destino):
                auditar(actor, actor, "estado_solicitud_docente", curso=str(curso), solicitud=solicitud.pk,
                        asignatura=pk, anterior=anterior, estado=solicitud.estado)
                messages.success(request, "Estado actualizado.")
            else:
                messages.error(request, "El estado ha cambiado o la transición no está disponible.")
            return redirect(ficha)
        elif accion == "borrar" and puede_modificar and solicitud.pk:
            if request.POST.get("confirmar") != "1":
                return confirmar_estado(request, "Borrar solicitud", f"¿Quieres borrar la solicitud de {solicitud.beneficiario}?",
                                        ficha, campos=("accion", "edicion"))
            auditar(actor, actor, "borrar_solicitud_docente", curso=str(curso), solicitud=solicitud.pk, asignatura=pk)
            solicitud.delete()
            messages.success(request, "Solicitud borrada.")
            return redirect(ficha)
        elif accion == "guardar" and puede_modificar:
            formulario = SolicitudForm(request.POST)
            if formulario.is_valid() and guardar_solicitud(formulario, asignatura, solicitud, curso, actor):
                messages.success(request, "Solicitud guardada.")
                return redirect(ficha)
        else:
            raise PermissionDenied

    if solicitud.pk and puede_modificar and formulario is None:
        inicial = {"nombre": solicitud.beneficiario.nombre, "tipo": solicitud.beneficiario.tipo, "horas": solicitud.horas}
        formulario = SolicitudForm(initial=inicial)
    return render(request, "personas/autorizaciones_asignatura.html", {
        "asignatura": asignatura, "solicitudes": solicitudes if not solicitud_pk else (),
        "solicitud": solicitud if solicitud.pk else None, "form": formulario, "numero_grupos": len(grupos_computables(asignatura)),
        "maximo": horas_maximas(asignatura),
        "titulo": "Colaboraciones docentes y Venias docendi", "volver": ficha if solicitud_pk else volver,
        "puede_tramitar": actor.administra and puede_editar and solicitud.pk,
        "puede_anadir": bool(editable),
        "preseleccionar": puede_editar,
        "edicion": identificador_edicion(actor, curso, herramienta, pk),
    })
