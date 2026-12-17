from django.contrib import messages
from django.contrib.auth import authenticate, logout, password_validation
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from gestion.middleware import MODO_PROFESOR, aplicar_modo_profesor

from . import forms, seguridad
from .calculo_docente import clase_completa, clases_del_curso
from .cursos import (acceso_catalogo, acceso_tribunales, bloquear_curso, curso_actual,
                     incluir_tribunales_sin_designar, registrar_docente, tribunal_incompleto,
                     tribunales_del_curso, tribunales_proponibles, tribunales_visibles, volver_tras_modo_profesor)
from .ediciones import confirmar_estado
from .grupos_matricula import claves_grupos_computables
from .horarios import duracion, total_minutos
from .listados import ordenar, url_con_filtros
from .models import Asignatura, CargoAnual, DocenteCurso, Incidencia, Persona, Responsabilidad, Tutoria


@never_cache
@require_http_methods(["GET", "POST"])
def acceso(request):
    form = forms.SolicitudAcceso(request.POST if request.method == "POST" else None)
    if form.is_valid():
        email = form.cleaned_data["email"]
        if (seguridad.admite_intento("correo-origen", seguridad.origen(request), 40)
                and seguridad.admite_intento("correo-email", email, 4)):
            seguridad.solicitar_enlace(email)
        return render(request, "personas/acceso.html", {"enviado": True})
    return render(request, "personas/acceso.html", {"form": form})


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request):
    form = forms.ConfirmacionAcceso(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if seguridad.admite_intento("confirmar", seguridad.origen(request), 60) and form.is_valid():
            persona = seguridad.consumir_enlace(form.cleaned_data["token"])
            if persona:
                seguridad.iniciar_sesion(request, persona)
                return redirect("inicio")
        return render(request, "personas/confirmar.html", {"invalido": True}, status=400)
    return render(request, "personas/confirmar.html", {"form": form})


@never_cache
@require_http_methods(["GET", "POST"])
def acceso_local(request):
    form = forms.AccesoLocal(request.POST if request.method == "POST" else None)
    if form.is_valid():
        username = form.cleaned_data["usuario"].strip().lower()
        if (seguridad.admite_intento("local-origen", seguridad.origen(request), 30)
                and seguridad.admite_intento("local-usuario", username, 6)):
            alias = Responsabilidad.tipo_de_correo(username)
            clave = form.cleaned_data["contrasena"]
            if alias:
                cargo = Responsabilidad.objects.select_related("titular").get(pk=alias)
                persona = cargo.titular if check_password(clave, cargo.clave) else None
            else:
                persona = authenticate(request, username=username, password=clave)
            if persona and persona.administra:
                seguridad.iniciar_sesion(request, persona)
                seguridad.auditar(persona, persona, "acceso_local", responsabilidad=alias)
                return redirect("inicio")
        form.add_error(None, "No se pudo iniciar sesión. Revisa las credenciales o inténtalo más tarde.")
    return render(request, "personas/acceso_local.html", {"form": form})


@require_POST
def salir(request):
    logout(request)
    return redirect("acceso")


@never_cache
@login_required
def inicio(request):
    actor = request.user
    resumen = {"total_incidencias": Incidencia.objects.count()} if actor.administra else {}
    curso = curso_actual(request)
    if curso is None:
        return render(request, "personas/inicio.html", resumen)
    tribunales = tribunales_del_curso(curso)
    muestra_tribunales = acceso_tribunales(actor, curso)
    if muestra_tribunales:
        visibles = list(tribunales_visibles(actor, tribunales).select_related("ficha_asignatura__titulacion"))
        if actor.administra:
            incluir_tribunales_sin_designar(curso, visibles)
            resumen["sin_coordinador"] = sum(tribunal.coordinador_id is None for tribunal in visibles)
        incompletos = [tribunal for tribunal in visibles if tribunal_incompleto(tribunal)]
        resumen["incompletos"] = len(incompletos)
        if not actor.administra:
            resumen["mis_tribunales_incompletos"] = incompletos

    if not actor.administra and actor.is_active and actor.colectivo == Persona.Colectivo.PROFESORADO:
        tramos = list(Tutoria.objects.filter(curso=curso, persona=actor))
        total = total_minutos(tramos)
        previsto = actor.horas_tutorias * 60
        resumen.update(tutorias_definidas=bool(tramos), tutorias_completas=total == previsto,
                       tutorias_registradas=duracion(total), tutorias_previstas=duracion(previsto))

    asignaturas_coordinadas = tribunales.filter(coordinador__persona=actor, coordinador__activo=True).filter(
        Q(ficha_asignatura__isnull=True) | Q(ficha_asignatura__coordinada=True),
    ).select_related("ficha_asignatura") if curso.fase.ver_asignaturas and not actor.administra else tribunales.none()
    periodos_editables = curso.fase.periodos_editables_docencia(actor)
    carga_coordinada = []
    coordinadas = list(asignaturas_coordinadas)
    clases = {(m.asignatura_id, m.periodo, m.codigo): c for c in clases_del_curso(curso)
              for m in c.matriculas.all()} if coordinadas else {}
    for tribunal in coordinadas:
        ficha = tribunal.ficha_asignatura
        if ficha and not ficha.reporte_docencia_habilitado:
            continue
        periodos = ficha.periodos if ficha else ["I"]
        claves = list(claves_grupos_computables(ficha)) if ficha else []
        pendiente = not claves or not all(clases.get((ficha.pk, p, k)) and clase_completa(clases[ficha.pk, p, k])
                                           for p, k in claves)
        carga_coordinada.append((ficha, ficha.nombre if ficha else tribunal.asignatura, [
            etiqueta for periodo, etiqueta in Asignatura.PERIODOS if periodo in periodos and periodo in periodos_editables
        ], pendiente))
    return render(request, "personas/inicio.html", {
        "acceso_catalogo": acceso_catalogo(actor, curso), "acceso_tribunales": muestra_tribunales,
        "puede_proponer": not actor.administra and tribunales_proponibles(actor, curso, tribunales).exists(),
        "carga_coordinada": carga_coordinada,
        "periodos_editables_docencia": [
            etiqueta for periodo, etiqueta in Asignatura.PERIODOS if periodo in periodos_editables
        ], **resumen,
    })


@never_cache
@login_required
def mi_ficha(request):
    cargos = CargoAnual.objects.filter(persona=request.user, curso=curso_actual(request)).select_related("cargo")
    return render(request, "personas/perfil.html", {"cargos": cargos})


@login_required
@require_POST
def cambiar_modo_profesor(request):
    actor = actor_vigente(request)
    if not actor.ocupa_cargo_directivo:
        raise PermissionDenied
    if request.POST.get("activar") == "1":
        request.session[MODO_PROFESOR] = True
    else:
        request.session.pop(MODO_PROFESOR, None)
    aplicar_modo_profesor(request, actor)
    return redirect(volver_tras_modo_profesor(request, curso_actual(request), actor))


def exigir_admin(actor, *, direccion=False):
    if not (actor.dirige if direccion else actor.administra):
        raise PermissionDenied


def actor_vigente(request):
    actor = Persona.objects.get(pk=request.user.pk)
    if actor.get_session_auth_hash() != request.user.get_session_auth_hash():
        raise PermissionDenied
    aplicar_modo_profesor(request, actor)
    return actor


@never_cache
@login_required
def directorio(request):
    exigir_admin(request.user)
    consulta = request.GET.get("q", "").strip()[:120]
    colectivo = request.GET.get("colectivo", "")
    estado = request.GET.get("estado", "todos")
    titulares = Responsabilidad.objects.select_related("titular").order_by("tipo")
    asignaciones = CargoAnual.objects.filter(curso=curso_actual(request)).select_related("cargo").order_by("cargo__nombre")
    personas = Persona.objects.select_related("area", "categoria").prefetch_related(
        Prefetch("cargoanual_set", queryset=asignaciones, to_attr="cargos_del_curso"), "responsabilidades",
    )
    for termino in consulta.split():
        personas = personas.filter(Q(first_name__icontains=termino) | Q(last_name__icontains=termino)
                                   | Q(email__icontains=termino))
    if colectivo in Persona.Colectivo.values:
        personas = personas.filter(colectivo=colectivo)
    if estado in {"activas", "bajas"}:
        personas = personas.filter(is_active=estado == "activas")
    personas, orden = ordenar(request, personas, [
        ("apellidos", "Apellidos", "last_name"), ("nombre", "Nombre", "first_name"),
        ("colectivo", "Colectivo", "colectivo"), ("categoria", "Categoría", "categoria__nombre"),
        ("area", "Área de conocimiento", "area__nombre"), ("acceso", "Acceso", "is_active"),
    ], inicial="apellidos", segundo_inicial="nombre")
    return render(request, "personas/directorio.html", {
        "personas": personas, "q": consulta, "colectivo": colectivo, "estado": estado,
        "titulares": titulares, **orden,
    })


def puede_editar(actor, persona):
    exigir_admin(actor)
    if persona and (persona.dirige or persona.es_ptgas_autorizado) and not actor.dirige:
        raise PermissionDenied


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def editar(request, pk=None):
    persona = get_object_or_404(Persona, pk=pk) if pk else None
    puede_editar(request.user, persona)
    volver = url_con_filtros(request, "directorio")
    if request.method == "POST":
        with transaction.atomic():
            seguridad.bloquear_responsabilidades()
            curso = bloquear_curso(request) if curso_actual(request) else None
            actor = actor_vigente(request)
            persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk) if pk else None
            puede_editar(actor, persona)
            form = forms.PersonaForm(request.POST, instance=persona, curso=curso)
            if form.is_valid():
                ficha = form.save(commit=False)
                if persona and persona.responsabilidades.exists() and (
                    not ficha.is_active or ficha.colectivo != Persona.Colectivo.PROFESORADO
                ):
                    form.add_error(None, "Traspasa primero la responsabilidad a otra persona activa del profesorado.")
                elif persona and persona.ptgas_autorizado and ficha.colectivo != Persona.Colectivo.PTGAS:
                    form.add_error("colectivo", "Retira antes la autorización de PTGAS.")
                else:
                    if persona and "is_active" in form.changed_data and request.POST.get("confirmar") != "1":
                        accion = "habilitar" if ficha.is_active else "dar de baja"
                        return confirmar_estado(
                            request, "Cambiar el estado de acceso", f"¿Quieres {accion} el acceso de {ficha.get_full_name()}?",
                            volver, campos=form.fields,
                        )
                    if persona is None:
                        ficha.username = ficha.email
                        ficha.set_unusable_password()
                    try:
                        with transaction.atomic():
                            ficha.save()
                            if curso and curso.fase.editar_cargos:
                                cargos = list(form.cleaned_data["cargos_anuales"])
                                asignaciones = CargoAnual.objects.filter(curso=curso, persona=ficha)
                                asignaciones.exclude(cargo__in=cargos).delete()
                                existentes = set(asignaciones.values_list("cargo_id", flat=True))
                                CargoAnual.objects.bulk_create([
                                    CargoAnual(curso=curso, persona=ficha, cargo=cargo) for cargo in cargos if cargo.pk not in existentes
                                ])
                            if curso and curso.fase.editar_tribunales:
                                if ficha.is_active:
                                    registrar_docente(curso, ficha)
                                DocenteCurso.objects.filter(persona=ficha, curso=curso).update(nombre=ficha.get_full_name())
                    except IntegrityError:
                        form.add_error("email", "Ya existe una cuenta con ese correo o usuario.")
                    else:
                        if persona and ({"email", "is_active", "colectivo"} & set(form.changed_data)):
                            seguridad.revocar(ficha, acceso_local=not ficha.is_active)
                        seguridad.auditar(actor, ficha, "editar_persona" if persona else "alta_persona",
                                          campos=form.changed_data)
                        messages.success(request, "Ficha guardada.")
                        return redirect(volver)
    else:
        form = forms.PersonaForm(instance=persona, curso=curso_actual(request))
    return render(request, "personas/editar.html", {"form": form, "persona": persona})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def traspasar(request, tipo):
    exigir_admin(request.user, direccion=True)
    responsabilidad = get_object_or_404(Responsabilidad.objects.select_related("titular"), pk=tipo)
    form = forms.TraspasoForm(request.POST if request.method == "POST" else None, initial={"titular": responsabilidad.titular})
    if request.method == "POST":
        with transaction.atomic():
            responsabilidades = seguridad.bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor, direccion=True)
            if form.is_valid():
                responsabilidad = responsabilidades[tipo]
                nuevo = Persona.objects.select_for_update().get(pk=form.cleaned_data["titular"].pk)
                anterior = responsabilidad.titular
                try:
                    password_validation.validate_password(form.cleaned_data["clave"], nuevo)
                    if check_password(form.cleaned_data["clave"], responsabilidad.clave):
                        raise ValidationError("La clave de cargo debe ser nueva.")
                except ValidationError as error:
                    form.add_error("clave", error)
                else:
                    responsabilidad.titular = nuevo
                    responsabilidad.clave = make_password(form.cleaned_data["clave"])
                    responsabilidad.save(update_fields=["titular", "clave"])
                    if anterior and anterior != nuevo:
                        seguridad.revocar(anterior, acceso_local=not anterior.administra)
                    seguridad.revocar(nuevo)
                    accion = "traspasar_responsabilidad" if anterior != nuevo else "renovar_clave_del_cargo"
                    seguridad.auditar(actor, nuevo, accion, cargo=responsabilidad.tipo,
                                      titular_anterior=anterior.pk if anterior else None)
                    messages.success(request, "Responsabilidad actualizada. Las sesiones afectadas se han revocado.")
                    return redirect(url_con_filtros(request, "directorio"))
    return render(request, "personas/traspasar.html", {"form": form, "responsabilidad": responsabilidad})


@login_required
@require_POST
@transaction.atomic
def ptgas(request, pk):
    seguridad.bloquear_responsabilidades()
    actor = actor_vigente(request)
    exigir_admin(actor, direccion=True)
    persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk, colectivo=Persona.Colectivo.PTGAS)
    autorizada = request.POST.get("accion") == "autorizar"
    if request.POST.get("accion") not in {"autorizar", "retirar"} or not persona.is_active:
        raise PermissionDenied
    volver = url_con_filtros(request, "editar", pk=pk)
    if persona.ptgas_autorizado != autorizada:
        if request.POST.get("confirmar") != "1":
            accion = "autorizar" if autorizada else "retirar"
            return confirmar_estado(request, "Cambiar permisos de PTGAS",
                                    f"¿Quieres {accion} los permisos de PTGAS de {persona.get_full_name()}?",
                                    volver, campos=("accion",))
        persona.ptgas_autorizado = autorizada
        if not autorizada:
            persona.ptgas_gestiona_fases = False
        persona.save(update_fields=["ptgas_autorizado", "ptgas_gestiona_fases"])
        seguridad.revocar(persona, acceso_local=not autorizada)
        seguridad.auditar(actor, persona, "autorizar_ptgas" if autorizada else "revocar_ptgas")
        messages.success(request, "Permisos de PTGAS actualizados.")
    return redirect(volver)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def credencial(request, pk):
    exigir_admin(request.user, direccion=True)
    persona = get_object_or_404(Persona, pk=pk)
    if not persona.administra:
        raise PermissionDenied
    volver = url_con_filtros(request, "editar", pk=pk)
    form = forms.CredencialForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        with transaction.atomic():
            seguridad.bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor, direccion=True)
            persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk)
            if not persona.administra:
                raise PermissionDenied
            if request.POST.get("accion") == "revocar":
                if request.POST.get("confirmar") != "1":
                    return confirmar_estado(request, "Revocar acceso por contraseña",
                                            f"¿Quieres revocar el acceso por contraseña de {persona.get_full_name()}?",
                                            volver, campos=("accion",))
                seguridad.revocar(persona, acceso_local=True)
                seguridad.auditar(actor, persona, "revocar_credencial_local")
                messages.success(request, "Acceso por contraseña revocado.")
                return redirect(volver)
            if form.is_valid():
                try:
                    password_validation.validate_password(form.cleaned_data["clave"], persona)
                except ValidationError as error:
                    form.add_error("clave", error)
                else:
                    persona.set_password(form.cleaned_data["clave"])
                    persona.save(update_fields=["password"])
                    seguridad.revocar(persona)
                    seguridad.auditar(actor, persona, "actualizar_credencial_local")
                    messages.success(request, "Acceso por contraseña actualizado.")
                    return redirect(volver)
    return render(request, "personas/credencial.html", {"form": form, "persona": persona})
