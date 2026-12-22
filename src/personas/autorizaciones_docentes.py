from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Sum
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


def permisos_solicitud(solicitud, actor, editables):
    ficha = solicitud.asignatura
    habilitada = (ficha.coordinada and not ficha.borrada and not ficha.titulacion.borrada
                  and not ficha.titulacion.ignorada and bool(editables.intersection(ficha.periodos)))
    pendiente = solicitud.estado == SolicitudDocente.Estado.SOLICITADA
    modificar = habilitada and pendiente and (actor.administra or solicitud.autor_id == actor.pk)
    borrar = modificar or (habilitada and actor.administra and solicitud.estado in (
        SolicitudDocente.Estado.DEPARTAMENTO, SolicitudDocente.Estado.UPM,
    ))
    return modificar, borrar


def tabla_solicitudes(request, solicitudes, aprobadas, editables, periodos, actor):
    prefijo = "aprobadas_" if aprobadas else ""
    filtros = {campo: request.GET.get(prefijo + campo, "").strip()
               for campo in ("q", "titulacion", "interesado", "semestre")}
    asignatura = texto_busqueda(filtros["q"]).split()
    interesado = texto_busqueda(filtros["interesado"]).split()
    if filtros["semestre"] not in ("1S", "2S"):
        filtros["semestre"] = ""
    semestre = filtros["semestre"]
    if semestre:
        periodos = {semestre, "A", "I"} if semestre in periodos else set()
        if semestre not in editables:
            editables = set()
    planes = {}
    filas = []
    for solicitud in solicitudes:
        ficha = solicitud.asignatura
        plan = ficha.titulacion
        planes[plan.codigo] = plan.nombre
        if filtros["titulacion"] and filtros["titulacion"] != plan.codigo:
            continue
        if not periodos.intersection(ficha.periodos):
            continue
        if not coincide_busqueda(f"{ficha.codigo} {ficha.nombre}", asignatura):
            continue
        if not coincide_busqueda(str(solicitud.beneficiario), interesado):
            continue
        solicitud.modificable, solicitud.borrable = permisos_solicitud(solicitud, actor, editables)
        filas.append(solicitud)
    acciones = any(s.borrable for s in filas)
    return {
        **filtros, "filas": filas, "planes": sorted(planes.items()), "prefijo": prefijo,
        "id": "aprobadas" if aprobadas else "pendientes", "aprobadas": aprobadas,
        "titulo": "Solicitudes aprobadas" if aprobadas else "Solicitudes pendientes",
        "acciones": acciones, "tramitar": acciones and actor.administra and not aprobadas,
    }


def solicitudes_vigentes(curso):
    return SolicitudDocente.objects.filter(asignatura__titulacion__curso=curso, vigente=True).select_related(
        "asignatura__titulacion", "beneficiario",
    ).order_by("asignatura__nombre", "asignatura__titulacion__codigo", "beneficiario__nombre", "pk")


def listado_colaboraciones(request, curso, actor, form=None, revision_lote=None, volver_alta=None):
    periodos = set(curso.fase.periodos_autorizaciones(actor))
    if not periodos:
        raise PermissionDenied
    editables = set(curso.fase.periodos_autorizaciones(actor, editar=True))
    vigentes = solicitudes_vigentes(curso)
    pendientes, aprobadas = [], []
    for solicitud in vigentes:
        if periodos.intersection(solicitud.asignatura.periodos):
            if solicitud.estado == SolicitudDocente.Estado.UPM:
                aprobadas.append(solicitud)
            elif solicitud.estado in PENDIENTES:
                pendientes.append(solicitud)
    tablas = [tabla_solicitudes(request, pendientes, False, editables, periodos, actor),
              tabla_solicitudes(request, aprobadas, True, editables, periodos, actor)]
    if actor.administra and editables and form is None:
        form = formulario_alta(request, curso, actor, editables)
        if not form.fields["asignatura"].queryset.exists():
            form = None
    return render(request, "personas/autorizaciones_docentes.html", {
        "tablas": tablas, "puede_anadir": bool(editables) and (not actor.administra or form is not None),
        "form": form, "revision_lote": revision_lote,
        "abrir_alta": bool(form and (form.is_bound or request.GET.get("alta"))),
        "volver": volver_alta or reverse("colaboraciones", query={k: v for k, v in request.GET.items() if k != "alta"}),
        "titulo": "Colaboraciones docentes y Venias docendi",
    })


def borrar_solicitud(solicitud, actor, curso):
    auditar(actor, actor, "borrar_solicitud_docente", curso=str(curso), solicitud=solicitud.pk,
            asignatura=solicitud.asignatura_id, estado=solicitud.estado, horas=str(solicitud.horas))
    solicitud.delete()


def tramitar_estado(solicitud, destino):
    estado = SolicitudDocente.Estado
    transiciones = {
        estado.SOLICITADA: {estado.DEPARTAMENTO, estado.DENEGADA},
        estado.DEPARTAMENTO: {estado.UPM, estado.DENEGADA},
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
    if solicitud.pk:
        puede_modificar, puede_borrar = permisos_solicitud(solicitud, actor, set(editable))
    else:
        puede_modificar, puede_borrar = puede_editar, False
        for fila in solicitudes:
            fila.modificable, fila.borrable = permisos_solicitud(fila, actor, set(editable))
    ficha = url_con_filtros(request, "autorizaciones_asignatura", pk=pk)
    formulario = None
    if request.method == "POST":
        if not (puede_modificar or puede_borrar):
            if firma is not None:
                avisar_edicion_interrumpida(request, "La fase, el estado de la solicitud o tus permisos han cambiado.")
                return redirect(ficha)
            raise PermissionDenied
        accion = request.POST.get("accion")
        if accion == "borrar" and puede_borrar:
            if request.POST.get("confirmar") != "1":
                return confirmar_estado(request, "Borrar solicitud", f"¿Quieres borrar la solicitud de {solicitud.beneficiario}?",
                                        ficha, campos=("accion", "edicion"))
            borrar_solicitud(solicitud, actor, curso)
            messages.success(request, "Solicitud borrada.")
            return redirect(ficha if puede_editar else volver)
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
        "puede_tramitar": actor.administra and puede_borrar and solicitud.estado in PENDIENTES,
        "puede_borrar": puede_borrar,
        "acciones": not solicitud_pk and any(f.borrable for f in solicitudes),
        "puede_anadir": bool(editable),
        "preseleccionar": puede_editar,
        "edicion": identificador_edicion(actor, curso, herramienta, pk),
    })
