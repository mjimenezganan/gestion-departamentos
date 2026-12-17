import logging

from django import forms
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import IntegrityError, transaction
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .copias import (TODO, Alcance, ErrorCopia, crear_copias, leer_copia, listar_copias, prefijo,
                     ruta_copia, subir_zip, validar_zip)
from .models import Curso
from .restauracion import restaurar
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


logger = logging.getLogger(__name__)
SAL = "personas.restaurar-backup"
SAL_BORRADO = "personas.borrar-backups"
CONTENIDOS = [
    ("", "Cualquier contenido"), ("completo", "Todo"), ("personal", "Personal"),
    ("administracion", "Administración"), ("todos_cursos", "Todos los cursos"),
]


class FormularioCopia(forms.Form):
    personal = forms.BooleanField(label="Personal", required=False)
    administracion = forms.BooleanField(label="Administración", required=False)
    todos_cursos = forms.BooleanField(label="Todos los cursos", required=False,
                                     widget=forms.CheckboxInput(attrs={"data-todos-cursos": True}))
    cursos = forms.ModelMultipleChoiceField(queryset=Curso.objects.all(), required=False,
                                           widget=forms.CheckboxSelectMultiple(attrs={"data-curso-backup": True}))

    def clean(self):
        datos = super().clean()
        if not self.errors and not any(datos.values()):
            raise forms.ValidationError("Selecciona al menos un contenido para guardar.")
        return datos

    def alcance(self):
        datos = self.cleaned_data
        return Alcance(datos["personal"], datos["administracion"], datos["todos_cursos"],
                       tuple(sorted(curso.pk for curso in datos["cursos"])))


class FiltrosCopias(forms.Form):
    contenido = forms.ChoiceField(label="Contenido", required=False)
    desde = forms.DateField(label="Desde", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    hasta = forms.DateField(label="Hasta", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, datos, archivos):
        super().__init__(datos)
        cursos = {anio for copia in archivos for anio in copia.alcance.cursos}
        seleccionado = datos.get("contenido", "")
        if seleccionado.isascii() and seleccionado.isdecimal() and len(seleccionado) <= 4:
            anio = int(seleccionado)
            if 1 <= anio <= 9998:
                cursos.add(anio)
        self.fields["contenido"].choices = [*CONTENIDOS, *((str(anio), f"{anio}/{anio + 1}") for anio in sorted(cursos))]

    def clean(self):
        datos = super().clean()
        desde, hasta = datos.get("desde"), datos.get("hasta")
        if desde and hasta and desde > hasta:
            self.add_error("hasta", "La fecha final debe ser igual o posterior a la inicial.")
        return datos

    def aplicar(self, archivos):
        if not self.is_valid():
            return []
        contenido, desde, hasta = (self.cleaned_data[campo] for campo in ("contenido", "desde", "hasta"))
        resultados = []
        for copia in archivos:
            alcance = copia.alcance
            coincide = (int(contenido) in alcance.cursos if contenido.isdecimal()
                        else not contenido or getattr(alcance, contenido))
            if not coincide:
                continue
            fecha = timezone.localdate(copia.creado)
            if (desde and fecha < desde) or (hasta and fecha > hasta):
                continue
            resultados.append(copia)
        return resultados


def volver_a_copias(request):
    ruta = reverse("copias")
    return ruta + f"?{request.GET.urlencode()}" if request.GET else ruta


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def copias(request):
    exigir_admin(request.user)
    form = FormularioCopia(request.POST if request.method == "POST" else None, label_suffix="")
    if form.is_valid():
        alcance = form.alcance()
        try:
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor)
                ruta, = crear_copias([alcance])
                auditar(actor, actor, "crear_backup", alcance=alcance.datos(), archivo=ruta.name)
        except ErrorCopia as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, "Copia guardada.")
            return redirect(volver_a_copias(request))
    try:
        archivos, invalidas = listar_copias()
    except OSError:
        messages.error(request, "No se puede acceder a la carpeta backup/.")
        archivos, invalidas = [], 0
    filtros = FiltrosCopias(request.GET, archivos)
    return render(request, "personas/copias.html", {
        "pestana_admin": "backup", "form": form, "archivos": filtros.aplicar(archivos), "invalidas": invalidas,
        "filtros": filtros, "hay_copias": bool(archivos),
    })


@never_cache
@login_required
@require_http_methods(["POST"])
def subir_copia(request):
    exigir_admin(request.user, direccion=True)
    archivo = request.FILES.get("archivo")
    if not archivo:
        messages.error(request, "Selecciona un ZIP para subir.")
        return redirect(volver_a_copias(request))
    try:
        with transaction.atomic():
            bloquear_responsabilidades()
            actor = actor_vigente(request)
            exigir_admin(actor, direccion=True)
            ruta = subir_zip(archivo)
            auditar(actor, actor, "subir_backup", archivo=ruta.name)
    except ErrorCopia as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Copia subida. Ya está disponible para restaurar.")
    return redirect(volver_a_copias(request))


@never_cache
@login_required
@require_http_methods(["GET"])
def descargar_copia(request, dia, nombre):
    exigir_admin(request.user, direccion=True)
    try:
        archivo = ruta_copia(dia, nombre).open("rb")
        try:
            with validar_zip(archivo, dia):
                pass
            archivo.seek(0)
        except (ErrorCopia, OSError):
            archivo.close()
            raise
    except (ErrorCopia, OSError):
        messages.error(request, "La copia no está disponible para descargar.")
        return redirect("copias")
    return FileResponse(archivo, as_attachment=True, filename=nombre, content_type="application/zip")


@never_cache
@login_required
@require_http_methods(["POST"])
def borrar_copias(request):
    exigir_admin(request.user, direccion=True)
    volver = volver_a_copias(request)
    confirmacion = request.POST.get("confirmacion")
    try:
        archivos, _ = listar_copias()
        if confirmacion:
            persona, seleccion = signing.loads(confirmacion, salt=SAL_BORRADO, max_age=1800)
            if persona != request.user.pk:
                raise signing.BadSignature
        else:
            seleccion = [clave for valor in request.POST.getlist("copias") for clave in valor.splitlines()]
            if not seleccion:
                raise ErrorCopia("Selecciona al menos una copia para borrar.")
            archivos = FiltrosCopias(request.GET, archivos).aplicar(archivos)
        por_clave = {copia.clave: copia for copia in archivos}
        copias_elegidas = [por_clave[clave] for clave in dict.fromkeys(seleccion)]
        if confirmacion:
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor, direccion=True)
                rutas = [ruta_copia(copia.dia, copia.nombre) for copia in copias_elegidas]
                borradas = []
                for ruta in rutas:
                    try:
                        ruta.unlink()
                        borradas.append(ruta.name)
                    except OSError:
                        logger.warning("No se pudo borrar una copia seleccionada.", exc_info=True)
                if borradas:
                    auditar(actor, actor, "borrar_backups", archivos=borradas)
                    messages.success(request, f"Copias borradas: {len(borradas)}.")
                if len(borradas) < len(rutas):
                    messages.error(request, f"No se pudieron borrar {len(rutas) - len(borradas)} copias. Revisa el listado.")
            return redirect(volver)
    except signing.BadSignature:
        messages.error(request, "La confirmación ha caducado o no es válida. Vuelve a seleccionar las copias.")
    except KeyError:
        messages.error(request, "Alguna copia ya no está disponible en la selección. Revisa el listado.")
    except OSError:
        messages.error(request, "No se puede acceder a la carpeta backup/.")
    except ErrorCopia as error:
        messages.error(request, str(error))
    else:
        return render(request, "personas/borrar_copias.html", {
            "pestana_admin": "backup", "archivos": copias_elegidas, "volver": volver,
            "confirmacion": signing.dumps([request.user.pk, seleccion], salt=SAL_BORRADO, compress=True),
        })
    return redirect(volver)


def copias_previas(copia, documentos):
    actuales = dict(Curso.objects.values_list("pk", "fase_id"))
    alcance = copia.alcance
    restaurados = [curso for curso in alcance.cursos if curso in actuales]
    con_cambio = []
    for curso in restaurados:
        fase = documentos[prefijo(curso) + "administracion.json"]["curso"]
        if len(fase) == 1 and fase[0]["fase_id"] != actuales[curso]:
            con_cambio.append(curso)
    if alcance.personal or alcance.administracion or alcance.todos_cursos or con_cambio:
        return [TODO, *(Alcance(cursos=(curso,)) for curso in con_cambio)]
    return [Alcance(cursos=tuple(restaurados))] if restaurados else []


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def restaurar_copia(request, dia, nombre):
    exigir_admin(request.user, direccion=True)
    volver = volver_a_copias(request)
    try:
        copia, documentos = leer_copia(dia, nombre)
        if request.method == "POST":
            confirmacion = signing.loads(request.POST.get("confirmacion", ""), salt=SAL, max_age=1800)
            if confirmacion != [dia, nombre, copia.manifiesto] or request.POST.get("restaurar") != "1":
                raise ErrorCopia("Confirma de nuevo la restauración de esta copia.")
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor, direccion=True)
                crear_copias(copias_previas(copia, documentos), motivo="restauracion")
                restaurar(copia, documentos, actor)
            if copia.alcance.personal or copia.alcance.administracion:
                logout(request)
                messages.success(request, "Copia restaurada. Inicia sesión con las credenciales vigentes.")
                return redirect("acceso")
            messages.success(request, "Copia restaurada.")
            return redirect(volver)
    except signing.BadSignature:
        messages.error(request, "La confirmación ha caducado o no es válida. Abre otra vez la copia.")
        return redirect(volver)
    except IntegrityError:
        logger.warning("La restauración de una copia se canceló por un conflicto de integridad.")
        messages.error(request, "La copia entra en conflicto con datos que se deben conservar. La restauración se ha cancelado.")
        return redirect(volver)
    except ErrorCopia as error:
        messages.error(request, str(error))
        return redirect(volver)
    return render(request, "personas/restaurar_copia.html", {
        "pestana_admin": "backup", "copia": copia, "volver": volver,
        "confirmacion": signing.dumps([dia, nombre, copia.manifiesto], salt=SAL),
    })
