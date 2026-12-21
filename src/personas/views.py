from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.urls import reverse
from django.contrib.auth import authenticate, logout, password_validation
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Prefetch, Q, Subquery
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from gestion.middleware import MODO_PROFESOR, aplicar_modo_profesor

from . import forms, historial, seguridad
from .calculo_docente import clase_completa, clases_del_curso
from .cursos import (acceso_catalogo, acceso_tribunales, asignaturas_de_carga, bloquear_curso, curso_actual,
                     incluir_tribunales_sin_designar, registrar_docente, tribunal_incompleto,
                     tribunales_del_curso, tribunales_proponibles, tribunales_visibles, volver_tras_modo_profesor)
from .ediciones import confirmar_estado
from .grupos_matricula import claves_grupos_computables
from .horarios import duracion, total_minutos
from .listados import ordenar, url_con_filtros
from .models import Asignatura, Nombramiento, PeriodoCategoria, DocenteCurso, Incidencia, Persona, Responsabilidad, Tutoria


@never_cache
@require_http_methods(["GET", "POST"])
def acceso(request):
    captura = settings.MAIL_CAPTURE_DIR is not None
    form = forms.SolicitudAcceso(request.POST if request.method == "POST" else None)
    if form.is_valid():
        email = form.cleaned_data["email"]
        if (seguridad.admite_intento("correo-origen", seguridad.origen(request), 40)
                and seguridad.admite_intento("correo-email", email, 4)):
            seguridad.solicitar_enlace(email)
        return render(request, "personas/acceso.html", {"enviado": True, "captura": captura})
    return render(request, "personas/acceso.html", {"form": form, "captura": captura})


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
            persona = authenticate(request, username=username, password=form.cleaned_data["contrasena"])
            if persona and persona.administra:
                seguridad.iniciar_sesion(request, persona)
                seguridad.auditar(persona, persona, "acceso_local")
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
    coordinadas = [(t.ficha_asignatura, t.asignatura) for t in asignaturas_coordinadas]
    if not actor.administra and curso.fase.ver_asignaturas:
        coordinadas.extend((f, f.nombre) for f in asignaturas_de_carga(curso, actor).filter(coordinada=False))
    clases = {(m.asignatura_id, m.periodo, m.codigo): c for c in clases_del_curso(curso)
              for m in c.matriculas.all()} if coordinadas else {}
    for ficha, nombre in coordinadas:
        if ficha and not ficha.reporte_docencia_habilitado:
            continue
        periodos = ficha.periodos if ficha else ["I"]
        claves = list(claves_grupos_computables(ficha)) if ficha else []
        pendiente = not claves or not all(clases.get((ficha.pk, p, k)) and clase_completa(clases[ficha.pk, p, k])
                                           for p, k in claves)
        carga_coordinada.append((ficha, ficha.nombre if ficha else nombre, [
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
    if request.user.cuenta_administrativa:
        return redirect("cuentas")
    return perfil(request, request.user)


@never_cache
@login_required
@require_http_methods(["GET"])
def ficha_docente(request, pk):
    if not request.user.administra and request.user.colectivo != Persona.Colectivo.PROFESORADO:
        raise PermissionDenied
    return perfil(request, get_object_or_404(Persona, pk=pk, colectivo=Persona.Colectivo.PROFESORADO), True)


def perfil(request, persona, directorio=False):
    return render(request, "personas/perfil.html", {"persona": persona, "directorio": directorio,
        **historial_personal(request, persona)})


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
def directorio(request, consulta_docente=False):
    if not consulta_docente or request.user.colectivo != Persona.Colectivo.PROFESORADO:
        exigir_admin(request.user)
    consulta = request.GET.get("q", "").strip()[:120]
    colectivo = request.GET.get("colectivo", "")
    estado = request.GET.get("estado", "todos")
    titulares = Responsabilidad.objects.select_related("titular").order_by("tipo")
    asignaciones = Nombramiento.objects.vigentes().filter(mandato=False).select_related("cargo")
    categoria = PeriodoCategoria.objects.vigentes().filter(persona=OuterRef("pk")).values("categoria__nombre")
    personas = Persona.objects.filter(cuenta_administrativa=False).select_related("area").annotate(nombre_categoria=Subquery(categoria[:1])).prefetch_related(
        Prefetch("nombramiento_set", queryset=asignaciones, to_attr="cargos_vigentes"), "responsabilidades",
        "periodocategoria_set__categoria",
    )
    if consulta_docente:
        personas = personas.filter(colectivo=Persona.Colectivo.PROFESORADO)
    for termino in consulta.split():
        personas = personas.filter(Q(first_name__icontains=termino) | Q(last_name__icontains=termino)
                                   | Q(email__icontains=termino))
    if colectivo in Persona.Colectivo.values:
        personas = personas.filter(colectivo=colectivo)
    if estado in {"activas", "bajas"}:
        personas = personas.filter(is_active=estado == "activas")
    personas, orden = ordenar(request, personas, [
        ("apellidos", "Apellidos", "last_name"), ("nombre", "Nombre", "first_name"),
        ("colectivo", "Colectivo", "colectivo"), ("categoria", "Categoría", "nombre_categoria"),
        ("area", "Área de conocimiento", "area__nombre"), ("acceso", "Acceso", "is_active"),
    ], inicial="apellidos", segundo_inicial="nombre")
    return render(request, "personas/directorio.html", {
        "personas": personas, "q": consulta, "colectivo": colectivo, "estado": estado,
        "titulares": titulares, "consulta_docente": consulta_docente, **orden,
        "relevos": historial.directivos_pendientes().filter(inicio__gt=timezone.localdate()).select_related(
            "cargo", "persona") if request.user.dirige else (),
    })


def puede_editar(actor, persona):
    exigir_admin(actor)
    if persona and not actor.dirige and (
        persona.es_ptgas_autorizado or historial.directivos_pendientes().filter(persona=persona).exists()
    ):
        raise PermissionDenied


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def editar(request, pk=None):
    persona = get_object_or_404(Persona, pk=pk, cuenta_administrativa=False) if pk else None
    puede_editar(request.user, persona)
    volver = url_con_filtros(request, "directorio")
    if request.method == "POST":
        with transaction.atomic():
            seguridad.bloquear_responsabilidades()
            curso = bloquear_curso(request) if curso_actual(request) else None
            actor = actor_vigente(request)
            persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk, cuenta_administrativa=False) if pk else None
            puede_editar(actor, persona)
            form = forms.PersonaForm(request.POST, instance=persona, curso=curso)
            if form.is_valid():
                ficha = form.save(commit=False)
                if persona and historial.directivos_pendientes().filter(persona=persona).exists() and (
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
    return render(request, "personas/editar.html", {
        "form": form, "persona": persona, **(historial_personal(request, persona) if persona else {}),
    })


def historial_personal(request, persona):
    from .configuracion_general import configuracion_general
    from .dedicacion import dedicacion

    datos = {"hoy": timezone.localdate(), "cargos": historial.cargos_con_solapes(persona),
             "figuras": persona.periodocategoria_set.select_related("categoria")}
    curso = curso_actual(request)
    if curso and persona.colectivo == "pdi" and (request.user.administra or persona.pk == request.user.pk):
        datos["dedicacion"] = dedicacion(persona, curso, configuracion_general(),
                                        datos["figuras"], datos["cargos"])
    return datos


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def periodo(request, pk, tipo, registro=None):
    exigir_admin(request.user)
    roles = seguridad.bloquear_responsabilidades()
    actor = actor_vigente(request)
    persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk, colectivo="pdi")
    puede_editar(actor, persona)
    if tipo not in ("cargo", "figura"):
        raise PermissionDenied
    cargo = tipo == "cargo"
    modelo = Nombramiento if cargo else PeriodoCategoria
    fila = get_object_or_404(modelo, pk=registro, persona=persona) if registro else modelo(persona=persona)
    if cargo and fila.directivo and not actor.dirige:
        raise PermissionDenied
    clase = forms.NombramientoForm if cargo else forms.FiguraForm
    extra = {"dirige": actor.dirige} if cargo else {}
    borrar = registro and request.POST.get("accion") == "borrar"
    form = clase(request.POST if request.method == "POST" and not borrar else None, instance=fila, **extra)
    if borrar and cargo and fila.mandato and (not fila.inicio or fila.inicio <= timezone.localdate()):
        raise PermissionDenied
    if borrar and request.POST.get("confirmar") != "1":
        return render(request, "personas/periodo.html", {"persona": persona, "tipo": tipo, "confirmar": True})
    if borrar or form.is_valid():
        directivo = cargo and fila.directivo
        if directivo and not actor.dirige:
            raise PermissionDenied
        try:
            if cargo and fila.mandato:
                sucesor = None if borrar else form.cleaned_data.get("sucesor")
                historial.guardar_mandato(fila, roles[fila.cargo_id], sucesor, borrar)
            elif borrar:
                fila.delete()
            else:
                fila.save()
        except ValidationError as error:
            if borrar:
                messages.error(request, " ".join(error.messages))
                return redirect("editar", pk=pk)
            form.add_error(None, error)
        else:
            seguridad.auditar(actor, persona, "borrar_periodo" if borrar else "guardar_periodo",
                              tipo=tipo, registro=registro or fila.pk, inicio=str(fila.inicio), fin=str(fila.fin))
            messages.success(request, "Historial actualizado.")
            return redirect("editar", pk=pk)
    return render(request, "personas/periodo.html", {
        "form": form, "persona": persona, "tipo": tipo, "registro": registro,
        "borrable": registro and (not cargo or not fila.mandato or (fila.inicio and fila.inicio > timezone.localdate())),
    })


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
                fecha = form.cleaned_data["fecha"]
                try:
                    historial.traspaso(responsabilidad, nuevo, fecha)
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    seguridad.auditar(actor, nuevo, "traspasar_responsabilidad", cargo=responsabilidad.tipo,
                                      titular_anterior=anterior.pk if anterior else None, fecha=fecha.isoformat())
                    messages.success(request, f"Cambio del cargo registrado con efecto el {fecha:%d/%m/%Y}.")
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
    persona = get_object_or_404(Persona, pk=pk, cuenta_administrativa=False)
    if not persona.administra:
        raise PermissionDenied
    volver = url_con_filtros(request, "editar", pk=pk)
    form = forms.CredencialForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        with transaction.atomic():
            seguridad.bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor, direccion=True)
            persona = get_object_or_404(Persona.objects.select_for_update(), pk=pk, cuenta_administrativa=False)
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


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def cuentas(request, pk=None, crear=False):
    exigir_admin(request.user, direccion=True)
    actor = request.user
    if request.method == "POST":
        seguridad.bloquear_responsabilidades()
        actor = actor_vigente(request)
        exigir_admin(actor, direccion=True)
    contexto = {"pestana_admin": "accesos"}
    locales = Persona.objects.filter(cuenta_administrativa=True, is_active=True).order_by("email")
    if not crear and pk is None:
        personales = Persona.objects.filter(cuenta_administrativa=False, is_active=True).filter(
            Q(responsabilidades__isnull=False) | Q(colectivo="ptgas", ptgas_autorizado=True)
        ).distinct()
        return render(request, "personas/cuentas.html", {
            **contexto, "cuentas": locales, "personales": personales,
        })

    cuenta = None if crear else get_object_or_404(locales.select_for_update(), pk=pk)
    if cuenta and request.method == "POST" and request.POST.get("accion") == "eliminar":
        if cuenta == actor:
            raise PermissionDenied
        if request.POST.get("confirmar") != "1":
            return confirmar_estado(request, "Eliminar cuenta administrativa",
                                    f"¿Eliminar {cuenta.email} y cerrar todas sus sesiones?",
                                    reverse("cuentas"), campos=("accion",))
        # Mantener la autoría de operaciones protegidas y liberar el correo.
        cuenta.is_active = False
        cuenta.username = cuenta.email = f"archivo-{uuid4().hex}@local.invalid"
        cuenta.save(update_fields=["is_active", "email", "username"])
        seguridad.revocar(cuenta, acceso_local=True)
        seguridad.auditar(actor, cuenta, "eliminar_cuenta_administrativa")
        messages.success(request, "Cuenta eliminada y sesiones cerradas.")
        return redirect("cuentas")

    formulario = forms.CuentaForm if crear else forms.CredencialForm
    form = formulario(request.POST if request.method == "POST" else None)
    if form.is_valid():
        if crear:
            email = form.cleaned_data["email"]
            if Persona.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
                form.add_error("email", "El correo ya está en uso.")
            cuenta = Persona(username=email, email=email, first_name=email, colectivo="", cuenta_administrativa=True)
        clave = form.cleaned_data["clave"]
        try:
            password_validation.validate_password(clave, cuenta)
        except ValidationError as error:
            form.add_error("clave", error)
        if not form.errors:
            cuenta.set_password(clave)
            cuenta.save()
            seguridad.revocar(cuenta)
            seguridad.auditar(actor, cuenta, "crear_cuenta_administrativa" if crear else "actualizar_credencial_local")
            if actor == cuenta:
                logout(request)
                return redirect("acceso_local")
            messages.success(request, "Cuenta creada." if crear else "Contraseña actualizada y sesiones cerradas.")
            return redirect("cuentas")
    return render(request, "personas/cuentas.html", {**contexto, "form": form, "cuenta": cuenta, "crear": crear})
