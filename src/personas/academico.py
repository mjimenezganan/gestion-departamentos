from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import RegexValidator
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, ProtectedError, Q
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .cambios_tribunal import (ETIQUETAS, PAPELES, rechazar_solicitud, registrar_cambio, solicitudes_pendientes,
                               tipos_para, titulares, ultimas_solicitudes)
from .comparacion_tribunales import ComparacionTribunales
from .cursos import (acceso_carga_docente, acceso_catalogo, acceso_tribunales, asignaturas_activas, asignaturas_coordinadas, bloquear_curso, borrar_datos_curso,
                     copiar_tribunales, exigir_curso_actual, preparar_curso, registros_tribunales,
                     tribunal_incompleto, tribunales_del_curso, tribunales_proponibles,
                     tribunales_visibles, volver_a_herramienta)
from .ediciones import avisar_edicion_interrumpida, confirmar_estado, fase_del_formulario, identificador_edicion
from .listados import coincide_busqueda, ordenar, texto_busqueda, url_con_filtros
from .models import (Area, Asignatura, CambioTribunal, CampusUPM, Categoria, Curso, DepartamentoCatalogo, DocenteCurso, EscuelaUPM, FaseCurso,
                     GrupoDepartamento, MiembroComision, Persona, TipoAsignatura, Titulacion, Tribunal, UnidadDocente, UnidadGasto)
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


class CursoForm(forms.ModelForm):
    inicio = forms.IntegerField(label="Año de inicio", min_value=2000, max_value=2199)

    class Meta:
        model = Curso
        fields = ["inicio"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["inicio"].disabled = not self.instance._state.adding


class BorrarCursoForm(forms.Form):
    confirmacion = forms.CharField(label="Escribe el nombre del curso para confirmar", max_length=9,
                                   widget=forms.TextInput(attrs={"autocomplete": "off"}))

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, **kwargs)
        self.curso = curso

    def clean_confirmacion(self):
        if self.cleaned_data["confirmacion"] != str(self.curso):
            raise forms.ValidationError(f"Escribe {self.curso} para confirmar el borrado.")
        return self.cleaned_data["confirmacion"]


class ImportarDesignacionesForm(forms.Form):
    origen = forms.ModelChoiceField(label="Curso de origen", queryset=Curso.objects.none())
    destino = forms.IntegerField(widget=forms.HiddenInput)
    confirmar = forms.BooleanField(label="Confirmo la sustitución de las designaciones del curso de destino")

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, **kwargs)
        self.curso = curso
        self.initial["destino"] = curso.pk
        self.fields["origen"].queryset = Curso.objects.exclude(pk=curso.pk)

    def clean(self):
        datos = super().clean()
        if datos.get("destino") != self.curso.pk:
            raise forms.ValidationError("El curso de destino ha cambiado. Abre otra vez el formulario de importación.")
        return datos


class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nombre"]


class AreaForm(forms.ModelForm):
    codigo = forms.CharField(label="Código", max_length=3, validators=[RegexValidator(r"\A[0-9]{3}\Z")])

    class Meta:
        model = Area
        fields = ["codigo", "nombre"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["codigo"].disabled = not self.instance._state.adding


class ValorAcademicoForm(forms.ModelForm):
    codigo = forms.CharField(label="Código", max_length=16, validators=[RegexValidator(r"^[A-Z0-9]+$")])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["codigo"].disabled = not self.instance._state.adding


class TipoAsignaturaForm(ValorAcademicoForm):
    class Meta:
        model = TipoAsignatura
        fields = ["codigo", "nombre"]


class DepartamentoCatalogoForm(ValorAcademicoForm):
    class Meta:
        model = DepartamentoCatalogo
        fields = ["codigo", "nombre"]


class CampusUPMForm(ValorAcademicoForm):
    class Meta:
        model = CampusUPM
        fields = ["codigo", "nombre"]


class EscuelaUPMForm(ValorAcademicoForm):
    codigo = forms.CharField(label="Siglas", max_length=16, validators=[RegexValidator(r"^[A-Z0-9]+$")])

    class Meta:
        model = EscuelaUPM
        fields = ["codigo", "nombre", "campus"]


CATALOGOS = {
    "unidades-docentes": (UnidadDocente, forms.modelform_factory(UnidadDocente, fields=["nombre"]), "Unidades docentes"),
    "grupos": (GrupoDepartamento, forms.modelform_factory(GrupoDepartamento, fields=["nombre"]), "Grupos"),
    "unidades-gasto": (UnidadGasto, forms.modelform_factory(UnidadGasto, fields=["nombre"]), "Unidades de gasto"),
    "campus-upm": (CampusUPM, CampusUPMForm, "Campus de la UPM"),
    "categorias": (Categoria, CategoriaForm, "Categorías profesionales"),
    "areas": (Area, AreaForm, "Áreas de conocimiento"),
    "tipos-asignatura": (TipoAsignatura, TipoAsignaturaForm, "Tipos de asignatura"),
    "departamentos": (DepartamentoCatalogo, DepartamentoCatalogoForm, "Departamentos"),
    "escuelas-upm": (EscuelaUPM, EscuelaUPMForm, "Escuelas y centros de la UPM"),
}


def docentes_elegibles(curso, conservar=()):
    disponibles = Q(activo=True) & (Q(persona__isnull=True) | Q(persona__is_active=True, persona__colectivo="pdi"))
    return DocenteCurso.objects.filter(curso=curso).filter(disponibles | Q(pk__in=conservar)).select_related("persona")


def profesores_responsables(curso):
    return docentes_elegibles(curso).filter(tipo=DocenteCurso.Tipo.INTERNO, persona__isnull=False)


def asignar_responsable(curso, actor, ficha, responsable):
    anterior = ficha.coordinador_prevision_id
    ficha.coordinador_prevision = responsable
    ficha.save(update_fields=["coordinador_prevision"])
    auditar(actor, actor, "coordinador_prevision", curso=str(curso), asignatura=ficha.pk,
            anterior=anterior, nuevo=ficha.coordinador_prevision_id)


def permite_importar_responsables(curso, actor):
    return curso.fase.editar_tribunales and curso.fase.permite_copiar_tribunales(actor)


def copiar_responsables(curso, origen, actor):
    profesores = {d.persona_id: d for d in profesores_responsables(curso)}
    fichas = asignaturas_activas(curso).filter(coordinada=False).select_related("titulacion")
    destinos = {(f.titulacion.codigo, f.codigo): f for f in fichas if f.admite_prevision}
    previas = asignaturas_activas(origen).filter(
        coordinada=False, coordinador_prevision__curso=origen,
        coordinador_prevision__tipo=DocenteCurso.Tipo.INTERNO,
    ).select_related("titulacion", "coordinador_prevision")
    total = omitidos = 0
    for previa in previas:
        ficha = destinos.get((previa.titulacion.codigo, previa.codigo))
        profesor = profesores.get(previa.coordinador_prevision.persona_id)
        if not previa.admite_prevision or not ficha or not profesor:
            omitidos += 1
            continue
        if ficha.coordinador_prevision_id != profesor.pk:
            asignar_responsable(curso, actor, ficha, profesor)
        total += 1
    return total, omitidos


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def importar_responsables(request):
    if request.method == "POST":
        bloquear_responsabilidades()
        curso, actor = bloquear_curso(request), actor_vigente(request)
    else:
        curso, actor = exigir_curso_actual(request), request.user
    if not permite_importar_responsables(curso, actor):
        raise PermissionDenied
    volver = url_con_filtros(request, "no_coordinadas")
    form = ImportarDesignacionesForm(request.POST if request.method == "POST" else None, curso=curso)
    form.fields["confirmar"].label = "Confirmo la sustitución de los profesores responsables de las asignaturas compatibles"
    if form.is_valid():
        origen = get_object_or_404(Curso.objects.select_for_update(), pk=form.cleaned_data["origen"].pk)
        total, omitidos = copiar_responsables(curso, origen, actor)
        if total:
            auditar(actor, actor, "importar_responsables", curso=str(curso), origen=str(origen),
                    total=total, omitidos=omitidos)
            messages.success(request, f"Profesores responsables importados de {origen}. Asignaturas compatibles: {total}.")
            if omitidos:
                messages.warning(request, f"Designaciones omitidas por asignatura o profesor incompatible: {omitidos}.")
            return redirect(volver)
        form.add_error("origen", "No hay profesores responsables compatibles. Se conservan las designaciones actuales.")
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Importar profesores responsables de otro curso", "pestana_tribunales": "no_coordinadas",
        "descripcion": f"Se revisarán todas las asignaturas de {curso}, sin aplicar los filtros del listado. "
                       "Se sustituirá el profesor responsable si coinciden los códigos de titulación y asignatura, "
                       "hay ECTS propios positivos y el profesor sigue disponible. El resto de designaciones se conserva.",
        "boton": "Importar profesores responsables", "volver": volver,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def no_coordinadas(request):
    if request.method == "POST":
        bloquear_responsabilidades()
        curso, actor = bloquear_curso(request), actor_vigente(request)
    else:
        curso, actor = exigir_curso_actual(request), request.user
    if not acceso_tribunales(actor, curso):
        raise PermissionDenied
    editable = actor.administra and curso.fase.editar_tribunales
    fichas = asignaturas_activas(curso).filter(coordinada=False).select_related(
        "titulacion", "coordinador_prevision__persona")
    docentes = profesores_responsables(curso).order_by("persona__last_name", "persona__first_name")
    if request.method == "POST":
        if not editable:
            raise PermissionDenied
        clave, nuevo = request.POST.get("ficha", ""), request.POST.get("coordinador")
        if not clave.isdecimal() or nuevo is None or (nuevo and not nuevo.isdecimal()):
            raise PermissionDenied
        ficha = get_object_or_404(fichas, pk=clave)
        if nuevo and not ficha.admite_prevision:
            raise PermissionDenied
        asignar_responsable(curso, actor, ficha, get_object_or_404(docentes, pk=nuevo) if nuevo else None)
        messages.success(request, "Profesor responsable actualizado.")
        return redirect(request.get_full_path())
    plan = request.GET.get("titulacion", "")
    departamento = request.GET.get("departamento", "")
    horas = request.GET.get("horas", "")
    consulta = request.GET.get("q", "")
    terminos = texto_busqueda(consulta).split()
    if not actor.administra:
        fichas = fichas.filter(coordinador_prevision__persona=actor, coordinador_prevision__activo=True,
                               coordinador_prevision__curso=curso, responsabilidad__gt=0, ects__gt=0)
    planes = sorted({(f.titulacion.codigo, f.titulacion.nombre) for f in fichas})
    codigos = sorted({codigo for f in fichas for codigo in f.responsables})
    nombres = dict(DepartamentoCatalogo.objects.filter(pk__in=codigos).values_list("codigo", "nombre"))
    filas = []
    for ficha in fichas:
        if plan and ficha.titulacion.codigo != plan:
            continue
        if departamento and departamento not in ficha.responsables:
            continue
        if horas in ("si", "no") and ficha.admite_prevision != (horas == "si"):
            continue
        if not coincide_busqueda(ficha.nombre, terminos):
            continue
        ficha.responsables_con_nombre = [(codigo, nombres.get(codigo)) for codigo in ficha.responsables]
        filas.append(ficha)
    return render(request, "personas/no_coordinadas.html", {
        "departamentos": [(codigo, nombres.get(codigo)) for codigo in codigos],
        "departamento": departamento, "horas": horas,
        "puede_importar": permite_importar_responsables(curso, actor),
        "pestana_tribunales": "no_coordinadas", "filas": filas, "docentes": docentes, "editable": editable,
        "planes": planes, "titulacion": plan, "q": consulta, "ver_carga": acceso_carga_docente(actor, curso),
    })


class TribunalForm(forms.ModelForm):
    class Meta:
        model = Tribunal
        fields = ["ficha_asignatura", *PAPELES]
        labels = {"ficha_asignatura": "Asignatura y titulación", **ETIQUETAS}

    def __init__(self, *args, curso, administra, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.curso = curso
        self.fields["coordinador"].label = format_html("{}/<wbr>{}", "Coordinador", "Presidente")
        for papel in PAPELES:
            candidatos = docentes_elegibles(curso, [getattr(self.instance, f"{papel}_id")]).filter(
                tipo__in=tipos_para(papel),
            )
            if papel == "coordinador":
                candidatos = candidatos.filter(persona__isnull=False)
                self.fields[papel].required = True
            self.fields[papel].queryset = candidatos
        if self.instance.ficha_asignatura_id or not administra:
            del self.fields["ficha_asignatura"]
        else:
            self.fields["ficha_asignatura"].queryset = asignaturas_coordinadas(curso).select_related("titulacion")
            self.fields["ficha_asignatura"].required = True

    def clean(self):
        datos = super().clean()
        miembros = [datos[p].pk for p in PAPELES if datos.get(p)]
        if len(set(miembros)) != len(miembros):
            raise forms.ValidationError("Cada persona debe ocupar un único puesto en el tribunal.")
        ficha = datos.get("ficha_asignatura", self.instance.ficha_asignatura)
        if ficha and Tribunal.objects.filter(curso=self.instance.curso).filter(
            Q(ficha_asignatura=ficha) | Q(codigo=ficha.codigo, titulacion=ficha.titulacion.codigo),
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya hay un tribunal para esa asignatura y titulación en este curso.")
        return datos

    def save(self, commit=True):
        registro = super().save(commit=False)
        ficha = registro.ficha_asignatura
        if ficha:
            registro.codigo = ficha.codigo
            registro.asignatura = ficha.nombre
            registro.titulacion = ficha.titulacion.codigo
        if commit:
            registro.save()
        return registro


def titulacion_del_tribunal(tribunal):
    if tribunal.ficha_asignatura_id:
        return tribunal.ficha_asignatura.titulacion.codigo
    return tribunal.titulacion or "sin-titulacion"


class SelectorAsignaturaOrigen(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        opcion = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value:
            opcion["attrs"]["data-titulacion"] = titulacion_del_tribunal(value.instance)
        return opcion


class CopiarDesignacionesForm(forms.Form):
    titulacion_origen = forms.ChoiceField(label="Titulación de origen",
                                         widget=forms.Select(attrs={"data-titulacion-origen": True}))
    origen = forms.ModelChoiceField(label="Asignatura de origen", queryset=Tribunal.objects.none(),
                                    widget=SelectorAsignaturaOrigen(attrs={"data-asignatura-origen": True}))

    def __init__(self, *args, curso, destino, actor, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["origen"]
        designaciones = Q(**{f"{puesto}__isnull": False for puesto in PAPELES}, _connector=Q.OR)
        campo.queryset = tribunales_visibles(actor, tribunales_del_curso(curso)).exclude(pk=destino.pk).filter(
            designaciones,
        ).select_related("ficha_asignatura__titulacion").order_by(
            Coalesce("ficha_asignatura__nombre", "asignatura"), "pk",
        )
        campo.label_from_instance = lambda tribunal: (
            tribunal.ficha_asignatura.nombre if tribunal.ficha_asignatura_id else tribunal.asignatura
        )
        campo.empty_label = "Selecciona la asignatura"
        nombres = dict(Titulacion.objects.filter(curso=curso).values_list("codigo", "nombre"))
        titulos = {titulacion_del_tribunal(tribunal) for tribunal in campo.queryset}
        opciones = [(codigo, f"{nombres[codigo]} ({codigo})" if codigo in nombres
                     else "Sin titulación indicada" if codigo == "sin-titulacion" else codigo) for codigo in titulos]
        self.fields["titulacion_origen"].choices = [
            ("", "Selecciona la titulación"), *sorted(opciones, key=lambda opcion: (texto_busqueda(opcion[1]), opcion[0])),
        ]

    def clean(self):
        datos = super().clean()
        titulacion, origen = datos.get("titulacion_origen"), datos.get("origen")
        if titulacion and origen and titulacion_del_tribunal(origen) != titulacion:
            self.add_error("origen", "Selecciona una asignatura de la titulación elegida.")
        return datos


PUESTOS_COMISION = {
    "presidente": ("Presidente", {"presidente", "presidencia"}),
    "secretario": ("Secretario", {"secretario", "secretaria"}),
    "vocal": ("Vocal", {"vocal", "vocalia"}),
    "suplente": ("Suplente", {"suplente", "suplencia"}),
}


class ComisionForm(forms.Form):
    def __init__(self, *args, curso, actuales, otros, **kwargs):
        super().__init__(*args, initial={puesto: miembro.docente_id for puesto, miembro in actuales.items()}, **kwargs)
        candidatos = docentes_elegibles(curso, [m.docente_id for m in actuales.values()]).filter(
            tipo__in=tipos_para("vocal"),
        ).exclude(pk__in=[m.docente_id for m in otros])
        for puesto, (etiqueta, _) in PUESTOS_COMISION.items():
            self.fields[puesto] = forms.ModelChoiceField(queryset=candidatos, label=etiqueta,
                                                        required=False, empty_label="Sin designar")

    def clean(self):
        datos = super().clean()
        personas = [docente.pk for docente in datos.values() if docente]
        if len(personas) != len(set(personas)):
            raise ValidationError("Cada persona solo puede ocupar un puesto de la Comisión.")
        return datos


class ExternoForm(forms.ModelForm):
    class Meta:
        model = DocenteCurso
        fields = ["nombre", "escuela", "departamento_upm"]
        labels = {"nombre": "Nombre completo"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["escuela"].required = True
        self.fields["departamento_upm"].required = True


class EditarExternoForm(ExternoForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["escuela"].required = bool(self.instance.escuela_id)
        self.fields["departamento_upm"].required = bool(self.instance.departamento_upm_id)

    class Meta(ExternoForm.Meta):
        fields = ["nombre", "escuela", "departamento_upm", "activo"]
        labels = {**ExternoForm.Meta.labels, "activo": "Disponible en este curso"}


def tribunales_editables(actor, curso, registros):
    if actor.administra:
        return registros if curso.fase.editar_tribunales else registros.none()
    return tribunales_proponibles(actor, curso, registros)


def edita_tribunal(actor, curso, tribunal):
    return (actor.administra and curso.fase.editar_tribunales) or (
        tribunal is not None and tribunales_editables(actor, curso, Tribunal.objects.filter(pk=tribunal.pk)).exists()
    )


@login_required
@require_POST
def seleccionar_curso(request):
    inicio = request.POST.get("curso", "")
    if not inicio.isascii() or not inicio.isdecimal() or len(inicio) != 4:
        raise Http404
    curso = get_object_or_404(Curso, pk=inicio)
    request.session["curso"] = curso.pk
    return redirect(volver_a_herramienta(request, curso, request.user))


@never_cache
@login_required
def administracion(request):
    exigir_admin(request.user)
    return redirect("configurar_fases" if request.user.dirige else "gestion_cursos")


@never_cache
@login_required
def gestion_cursos(request):
    exigir_admin(request.user)
    cursos, orden = ordenar(request, Curso.objects.all(), [
        ("curso", "Curso", "inicio"), ("fase", "Fase", "fase__orden"),
    ], inicial="-curso")
    return render(request, "personas/administracion.html", {"cursos": cursos, "pestana_admin": "cursos", **orden})


@never_cache
@login_required
def valores_formularios(request):
    exigir_admin(request.user)
    return render(request, "personas/valores_formularios.html", {"pestana_admin": "valores"})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def editar_curso(request):
    exigir_admin(request.user)
    volver = url_con_filtros(request, "gestion_cursos")
    form = CursoForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor)
                guardado = form.save(commit=False)
                guardado.fase = FaseCurso.objects.first()
                guardado.save(force_insert=True)
                preparar_curso(guardado)
                auditar(actor, actor, "guardar_curso", curso=str(guardado), fase=guardado.fase_id, tribunales=0)
        except IntegrityError:
            form.add_error("inicio", "Ya existe este curso académico.")
        else:
            request.session["curso"] = guardado.pk
            messages.success(request, "Curso creado con el catálogo vacío. En Asignaturas y Titulaciones puedes "
                                      "copiarlo de otro curso o descargarlo de ApiUPM.")
            return redirect(volver)
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Nuevo curso académico", "pestana_admin": "cursos", "previsualizar_curso": True,
        "volver": volver,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def borrar_curso(request, inicio):
    exigir_admin(request.user)
    curso = get_object_or_404(Curso, pk=inicio)
    form = BorrarCursoForm(request.POST if request.method == "POST" else None, curso=curso)
    if form.is_valid():
        nombre = str(curso)
        try:
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor)
                borrar_datos_curso(get_object_or_404(Curso.objects.select_for_update(), pk=inicio))
                auditar(actor, actor, "borrar_curso", curso_eliminado=nombre)
        except IntegrityError:
            form.add_error(None, "Un conflicto entre registros impide borrar el curso. Sus datos siguen disponibles.")
        else:
            if request.session.get("curso") == inicio:
                request.session.pop("curso")
            messages.success(request, f"Se ha borrado el curso {nombre}.")
            return redirect(url_con_filtros(request, "gestion_cursos"))
    return render(request, "personas/borrar_curso.html", {"curso": curso, "form": form, "pestana_admin": "cursos"})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def catalogo(request, tipo, pk=None):
    exigir_admin(request.user)
    if tipo not in CATALOGOS:
        raise Http404
    modelo, formulario, titulo = CATALOGOS[tipo]
    registro = get_object_or_404(modelo, pk=pk) if pk else None
    volver = url_con_filtros(request, "catalogo", tipo=tipo)
    if request.method == "POST" and request.POST.get("accion") == "borrar":
        if registro is None:
            raise Http404
        if request.POST.get("confirmar") != "1":
            return confirmar_estado(request, "Borrar valor", f"¿Quieres borrar «{registro}»?", volver, campos=("accion",))
        try:
            with transaction.atomic():
                bloquear_responsabilidades()
                actor = actor_vigente(request)
                exigir_admin(actor)
                if tipo == "tipos-asignatura" and Asignatura.objects.filter(tipo_asignatura=pk).exists():
                    raise ProtectedError("Tipo de asignatura en uso.", ())
                if tipo == "departamentos" and any(
                    pk in ficha.responsables or pk in ficha.departamentos_participantes
                    for ficha in Asignatura.objects.only("departamento_responsable", "departamentos_participantes").iterator()
                ):
                    raise ProtectedError("Departamento en uso.", ())
                nombre = str(registro)
                registro.delete()
                auditar(actor, actor, "borrar_valor", catalogo=tipo, valor=nombre)
        except ProtectedError:
            messages.error(request, "Ese valor está en uso. Cambia las fichas correspondientes antes de borrarlo.")
        else:
            messages.success(request, "Valor eliminado.")
        return redirect(volver)
    form = formulario(request.POST if request.method == "POST" else None, instance=registro)
    if form.is_valid():
        try:
            with transaction.atomic():
                actor = actor_vigente(request)
                exigir_admin(actor)
                valor = form.save(commit=False)
                if tipo == "categorias" and registro is None:
                    from .mead_catalogo import maximos_iniciales
                    valor.maximo, valor.tras_dos = maximos_iniciales(valor.nombre)
                campos = ["nombre", "campus"] if modelo is EscuelaUPM else ["nombre"]
                valor.save(force_insert=registro is None, update_fields=None if registro is None else campos)
                auditar(actor, actor, "guardar_valor", catalogo=tipo, valor=str(valor))
        except IntegrityError:
            form.add_error(None, "Ya existe ese valor.")
        else:
            messages.success(request, "Valor guardado.")
            return redirect(volver)
    criterios = [("nombre", "Nombre", "nombre")]
    if "codigo" in formulario.base_fields:
        criterios.append(("codigo", "Siglas" if tipo == "escuelas-upm" else "Código", "codigo"))
    consulta = modelo.objects.all()
    if modelo is EscuelaUPM:
        consulta = consulta.select_related("campus")
        criterios.append(("campus", "Campus", "campus__nombre"))
    valores, orden = ordenar(request, consulta, criterios, inicial="nombre")
    return render(request, "personas/catalogo.html", {
        "form": form, "titulo": titulo, "tipo": tipo, "registro": registro,
        "valores": valores, "pestana_admin": "capacidad" if tipo == "categorias" else "valores", **orden,
    })


@never_cache
@login_required
def tribunales(request):
    curso = exigir_curso_actual(request)
    actor = request.user
    if not acceso_tribunales(actor, curso):
        raise PermissionDenied
    base = tribunales_visibles(actor, tribunales_del_curso(curso))
    editables = set(tribunales_editables(actor, curso, base).values_list("pk", flat=True))
    pendientes = CambioTribunal.objects.filter(tribunal=OuterRef("pk"), estado=CambioTribunal.Estado.PENDIENTE)
    base = base.annotate(propuesta_pendiente=Exists(pendientes))
    registros = registros_tribunales(curso, actor, base)
    for registro in registros:
        registro.nombre_coordinador = str(registro.coordinador) if registro.coordinador_id else ""
        registro.plan_listado = registro.ficha_asignatura.titulacion.codigo if registro.ficha_asignatura_id else registro.titulacion
        registro.titulo_listado = registro.ficha_asignatura.nombre if registro.ficha_asignatura_id else registro.asignatura
    titulaciones = {
        registro.plan_listado: registro.ficha_asignatura.titulacion.nombre if registro.ficha_asignatura_id else registro.plan_listado
        for registro in registros if registro.plan_listado
    }
    titulacion = request.GET.get("titulacion", "")
    asignatura = request.GET.get("asignatura", "").strip()[:120]
    profesor = request.GET.get("profesor", "").strip()[:120]
    estado = request.GET.get("estado", "")
    if titulacion:
        registros = [r for r in registros if r.plan_listado == titulacion]
    if asignatura:
        consulta = texto_busqueda(asignatura).split()
        registros = [r for r in registros if coincide_busqueda(r.titulo_listado, consulta)]
    if profesor:
        consulta = texto_busqueda(profesor).split()
        registros = [r for r in registros if any(
            coincide_busqueda(str(docente), consulta) for docente in titulares(r).values() if docente
        )]
    if estado == "sin_coordinador":
        registros = [r for r in registros if r.coordinador_id is None]
    elif estado == "incompletos":
        registros = [r for r in registros if tribunal_incompleto(r)]
    elif estado == "solicitudes":
        registros = [r for r in registros if r.pk and r.propuesta_pendiente]
    registros, orden = ordenar(request, registros, [
        ("asignatura", "Asignatura", "titulo_listado"), ("codigo", "Código", "codigo"),
        ("titulacion", "Titulación", "plan_listado"), ("coordinador", "Coordinación", "nombre_coordinador"),
    ], inicial="asignatura", segundo_inicial="titulacion", un_criterio=True)
    comparacion = ComparacionTribunales(curso, request.user)
    solicitudes = solicitudes_pendientes([
        tribunal.pk for tribunal in registros if tribunal.pk and tribunal.propuesta_pendiente
    ])
    filas = []
    for tribunal in registros:
        puestos, nueva = comparacion.puestos(tribunal, ultimas_solicitudes(solicitudes.get(tribunal.pk, ())))
        filas.append((tribunal, tribunal.pk in editables, puestos, nueva, any(puesto.cambiado for puesto in puestos)))
    return render(request, "personas/tribunales.html", {
        "tribunales": filas, "curso_anterior": comparacion.curso_anterior,
        "titulaciones": sorted(titulaciones.items(), key=lambda plan: plan[1].casefold()),
        "titulacion": titulacion, "asignatura": asignatura, "profesor": profesor, "estado": estado,
        "pestana_tribunales": "tribunales",
        "puede_copiar": curso.fase.permite_copiar_tribunales(request.user),
        "aceptar_en_bloque": actor.administra and curso.fase.editar_tribunales and bool(solicitudes), **orden,
    })


def detalle_comparacion(tribunal, curso, actor, cambios=()):
    anterior = ComparacionTribunales(curso, actor)
    comparaciones = (ComparacionTribunales(curso, actor, antiguedad=2), anterior)
    pendientes = [cambio for cambio in cambios if cambio.estado == CambioTribunal.Estado.PENDIENTE]
    puestos, nueva = anterior.puestos(tribunal, ultimas_solicitudes(pendientes))
    designaciones_anteriores, propuestas_anteriores = [], []
    for comparacion in comparaciones:
        previo = comparacion.curso_anterior
        if previo is None:
            continue
        clave = comparacion.clave(tribunal)
        tribunal_previo = comparacion.tribunales.get(clave)
        sin_asignatura = tribunal_previo is None and clave not in comparacion.fichas
        designaciones_anteriores.append((previo, titulares(tribunal_previo), sin_asignatura))
        if tribunal_previo and tribunales_visibles(actor, tribunales_del_curso(previo)).filter(pk=tribunal_previo.pk).exists():
            propuestas = list(tribunal_previo.cambios.select_related("autor", "revisor"))
            if propuestas:
                propuestas_anteriores.append((previo, propuestas))
    return {
        "puestos": puestos,
        "nueva": nueva,
        "curso_anterior": anterior.curso_anterior,
        "cursos_anteriores": [curso for curso, _, _ in designaciones_anteriores],
        "filas_designaciones": [
            (puesto, [(titulares_previos[papel], sin_asignatura) for _, titulares_previos, sin_asignatura in designaciones_anteriores])
            for papel, puesto in zip(PAPELES, puestos)
        ],
        "propuestas_anteriores": propuestas_anteriores,
    }


def huella_tribunal(tribunal, curso, designaciones):
    puestos = (docente.pk if docente else 0 for docente in designaciones.values())
    return ":".join(map(str, (curso.pk, curso.fase_id, tribunal.pk, *puestos)))


def vaciar_tribunal(request, curso, actor, tribunal, volver):
    exigir_admin(actor)
    if not tribunal or not curso.fase.editar_tribunales:
        raise PermissionDenied
    anteriores = titulares(tribunal)
    if request.POST.get("huella") != huella_tribunal(tribunal, curso, anteriores) or not any(anteriores.values()):
        messages.error(request, "El tribunal ha cambiado. Abre de nuevo su ficha para revisar los puestos.")
        return redirect(volver)
    if request.POST.get("confirmar") != "1":
        nombre = tribunal.ficha_asignatura.nombre if tribunal.ficha_asignatura_id else tribunal.asignatura
        return confirmar_estado(request, "Vaciar tribunal",
                                f"Se retirarán todas las designaciones de «{nombre}» y se rechazarán sus propuestas pendientes.",
                                volver, campos=("accion", "huella"))
    for papel in PAPELES:
        setattr(tribunal, papel, None)
    tribunal.save(update_fields=PAPELES)
    registrar_cambio(tribunal, actor, anteriores, titulares(tribunal), CambioTribunal.Estado.APLICADO)
    rechazadas = tribunal.cambios.filter(estado=CambioTribunal.Estado.PENDIENTE).update(
        estado=CambioTribunal.Estado.RECHAZADO, revisor=actor, revisado=timezone.now(),
    )
    auditar(actor, actor, "vaciar_tribunal", curso=str(curso), tribunal=tribunal.pk, propuestas_rechazadas=rechazadas)
    messages.success(request, "Tribunal vaciado.")
    return redirect(volver)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def importar_tribunales(request):
    curso = exigir_curso_actual(request)
    if not curso.fase.permite_copiar_tribunales(request.user):
        raise PermissionDenied
    volver = url_con_filtros(request, "tribunales")
    form = ImportarDesignacionesForm(request.POST if request.method == "POST" else None, curso=curso)
    if form.is_valid():
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            if not curso.fase.permite_copiar_tribunales(actor):
                raise PermissionDenied
            origen = get_object_or_404(Curso.objects.select_for_update(), pk=form.cleaned_data["origen"].pk)
            if origen == curso:
                raise PermissionDenied
            total, omitidos = copiar_tribunales(curso, origen, actor, sustituir=True)
            if total:
                curso.tribunales_preparados = True
                curso.save(update_fields=["tribunales_preparados"])
                auditar(actor, actor, "importar_tribunales", curso=str(curso), origen=str(origen),
                        total=total, omitidos=omitidos)
                messages.success(request, f"Se han importado {total} tribunales de {origen}.")
                if omitidos:
                    messages.warning(request, f"Se han omitido {omitidos} tribunales sin asignatura o integrantes compatibles.")
                return redirect(volver)
            form.add_error("origen", "No se han encontrado tribunales compatibles. Se conservan las designaciones actuales.")
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Importar tribunales de otro curso", "pestana_tribunales": "tribunales",
        "descripcion": f"Se sustituirán las designaciones de {curso}. Las asignaturas sin un tribunal compatible en el curso de origen quedarán sin designar. Los cambios se registrarán en el historial.",
        "boton": "Importar tribunales", "volver": volver,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def editar_tribunal(request, pk=None, asignatura=None):
    curso = exigir_curso_actual(request)
    actor = request.user
    volver = url_con_filtros(request, "tribunales")
    comparacion = {}
    cambios = []
    form_copia = None
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            tribunal = tribunales_del_curso(curso).filter(pk=pk).first() if pk else None
            ausente = pk is not None and tribunal is None
            if ausente or not edita_tribunal(actor, curso, tribunal):
                fase_anterior = fase_del_formulario(request, actor, curso, "tribunales", pk)
                if fase_anterior is not None:
                    if ausente:
                        motivo = "La asignatura se ha dado de baja o ha dejado de estar disponible."
                    elif fase_anterior != curso.fase_id:
                        motivo = "La fase del curso ha cambiado."
                    else:
                        motivo = "El tribunal ha dejado de admitir propuestas desde tu cuenta."
                    avisar_edicion_interrumpida(request, motivo)
                    return redirect(volver if acceso_tribunales(actor, curso) else "inicio")
                if ausente:
                    raise Http404
                raise PermissionDenied
            accion = request.POST.get("accion")
            if accion == "vaciar_tribunal":
                return vaciar_tribunal(request, curso, actor, tribunal, volver)
            anteriores = titulares(tribunal)
            if asignatura is not None:
                ficha = get_object_or_404(asignaturas_coordinadas(curso), pk=asignatura)
                tribunal = Tribunal(curso=curso, ficha_asignatura=ficha)
            if tribunal:
                cambios = list(tribunal.cambios.select_related("autor", "revisor")) if tribunal.pk else []
                comparacion = detalle_comparacion(tribunal, curso, actor, cambios)
            copiar = accion == "copiar_tribunal"
            if copiar and not tribunal:
                raise PermissionDenied
            form = TribunalForm(None if copiar else request.POST, instance=tribunal,
                                curso=curso, administra=actor.administra)
            if copiar:
                form_copia = CopiarDesignacionesForm(request.POST, curso=curso, destino=tribunal, actor=actor)
                if form_copia.is_valid():
                    origen = form_copia.cleaned_data["origen"]
                    omitidos = []
                    for papel in PAPELES:
                        campo = form.fields[papel]
                        titular = getattr(origen, f"{papel}_id")
                        if titular is not None and not campo.queryset.filter(pk=titular).exists():
                            omitidos.append(ETIQUETAS[papel])
                            titular = None
                        form.initial[papel] = titular
                    if omitidos:
                        puestos = ", ".join(omitidos)
                        messages.warning(request, f"Puestos sin copiar por falta de un titular disponible ({puestos}).")
                    messages.info(request, "Designaciones cargadas en el formulario. Revísalas antes de guardar.")
            elif form.is_valid():
                try:
                    with transaction.atomic():
                        if actor.administra:
                            registro = form.save()
                            registrar_cambio(registro, actor, anteriores, titulares(registro), CambioTribunal.Estado.APLICADO)
                            auditar(actor, actor, "guardar_tribunal", curso=str(curso), tribunal=registro.pk)
                        else:
                            nuevos = {papel: form.cleaned_data[papel] for papel in PAPELES}
                            if registrar_cambio(tribunal, actor, anteriores, nuevos, CambioTribunal.Estado.PENDIENTE) is None:
                                form.add_error(None, "Cambia al menos un puesto para enviar la propuesta.")
                except IntegrityError:
                    form.add_error(None, "La asignatura ya tiene un tribunal registrado.")
                if not form.errors:
                    messages.success(request, "Tribunal guardado." if actor.administra else "Solicitud de cambio registrada.")
                    return redirect(volver)
    else:
        tribunal = get_object_or_404(tribunales_del_curso(curso), pk=pk) if pk else None
        if asignatura is not None:
            if not acceso_tribunales(actor, curso):
                raise PermissionDenied
            ficha = get_object_or_404(asignaturas_coordinadas(curso), pk=asignatura)
            existente = tribunales_visibles(actor, tribunales_del_curso(curso)).filter(ficha_asignatura=ficha).first()
            if existente:
                return redirect(url_con_filtros(request, "historial_tribunal", pk=existente.pk))
            if not actor.administra:
                raise PermissionDenied
            tribunal = Tribunal(curso=curso, ficha_asignatura=ficha)
        if edita_tribunal(actor, curso, tribunal):
            form = TribunalForm(instance=tribunal, curso=curso, administra=actor.administra)
        elif asignatura is not None:
            form = None
        else:
            raise PermissionDenied
        anteriores = titulares(tribunal)
        if tribunal:
            cambios = list(tribunal.cambios.select_related("autor", "revisor")) if tribunal.pk else []
            comparacion = detalle_comparacion(tribunal, curso, actor, cambios)
    if form is not None and tribunal and form_copia is None:
        opciones = CopiarDesignacionesForm(curso=curso, destino=tribunal, actor=actor)
        if opciones.fields["origen"].queryset.exists():
            form_copia = opciones
    return render(request, "personas/editar_tribunal.html", {
        "form": form, "titulo": ("Tribunal" if form is None else "Solicitar cambio de tribunal" if not actor.administra else
                                   "Editar tribunal" if pk else "Designar tribunal"), "pestana_tribunales": "tribunales",
        "tribunal": tribunal,
        "solicitudes": cambios,
        "resolver": actor.administra and curso.fase.editar_tribunales,
        "aceptar_solicitudes": actor.administra and curso.fase.editar_tribunales and any(
            cambio.estado == CambioTribunal.Estado.PENDIENTE for cambio in cambios
        ),
        "huella_tribunal": huella_tribunal(tribunal, curso, anteriores) if (
            actor.administra and form is not None and tribunal and tribunal.pk and any(anteriores.values())
        ) else "",
        "edicion": identificador_edicion(actor, curso, "tribunales", pk), "form_copia": form_copia,
        **comparacion,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def historial_tribunal(request, pk):
    curso = exigir_curso_actual(request)
    if not acceso_tribunales(request.user, curso):
        raise PermissionDenied
    tribunal = get_object_or_404(tribunales_visibles(request.user, tribunales_del_curso(curso)), pk=pk)
    volver = url_con_filtros(request, "historial_tribunal", pk=pk)
    if request.method == "POST":
        if request.POST.get("origen") == "edicion":
            volver = url_con_filtros(request, "editar_tribunal", pk=pk)
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            if not actor.administra or not curso.fase.editar_tribunales:
                raise PermissionDenied
            tribunal = get_object_or_404(tribunales_del_curso(curso), pk=pk)
            identificador = request.POST.get("propuesta", "")
            if not identificador.isascii() or not identificador.isdecimal() or len(identificador) > 19:
                raise Http404
            propuesta = get_object_or_404(tribunal.cambios, pk=identificador)
            accion = request.POST.get("accion")
            if accion != "rechazar":
                raise Http404
            if request.POST.get("confirmar") != "1":
                return confirmar_estado(request, "Rechazar solicitud", "¿Quieres rechazar esta solicitud de cambio?",
                                        volver, campos=("accion", "propuesta", "origen"), curso=curso)
            if request.POST.get("curso_confirmado") != str(curso.pk) or request.POST.get("fase_anterior") != curso.fase_id:
                messages.error(request, "El curso o la fase han cambiado. Revisa de nuevo la solicitud antes de rechazarla.")
                return redirect(volver)
            try:
                rechazar_solicitud(propuesta, actor)
            except ValidationError as error:
                messages.error(request, error.messages[0])
            else:
                auditar(actor, actor, "resolver_cambio_tribunal", curso=str(curso), propuesta=propuesta.pk,
                        estado=propuesta.estado)
                messages.success(request, "Solicitud rechazada.")
        return redirect(volver)
    cambios = list(tribunal.cambios.select_related("autor", "revisor"))
    return render(request, "personas/historial_tribunal.html", {"tribunal": tribunal, "solicitudes": cambios,
                  **detalle_comparacion(tribunal, curso, request.user, cambios),
                  "pestana_tribunales": "tribunales",
                  "resolver": request.user.administra and curso.fase.editar_tribunales})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def docentes_adicionales(request, grupo="externos", pk=None):
    if grupo != "externos":
        raise Http404
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return pantalla_externos(request, bloquear_curso(request), actor_vigente(request), grupo, pk)
    return pantalla_externos(request, exigir_curso_actual(request), request.user, grupo, pk)


def pantalla_externos(request, curso, actor, grupo, pk):
    if not acceso_carga_docente(actor, curso):
        raise PermissionDenied
    fase = curso.fase
    puede_editar = actor.administra and fase.pk != FaseCurso.SOLO_LECTURA and (
        fase.editar_tribunales or bool(fase.periodos_editables_docencia(actor))
    )
    puede_anadir = puede_editar or bool(fase.periodos_editables_docencia(actor))
    es_post = request.method == "POST"
    if es_post and (not puede_anadir or pk is not None and not puede_editar):
        raise PermissionDenied
    volver = url_con_filtros(request, "docentes_adicionales", grupo=grupo)
    registros = DocenteCurso.objects.filter(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO).select_related("escuela", "departamento_upm")
    registro = get_object_or_404(registros, pk=pk) if pk else None
    formulario = EditarExternoForm if puede_editar and registro else ExternoForm
    form = formulario(request.POST if es_post else None, instance=registro) if (puede_editar if pk else puede_anadir) else None
    if form and form.is_valid():
        docente = form.save(commit=False)
        docente.curso = curso
        docente.tipo = DocenteCurso.Tipo.EXTERNO
        if registros.exclude(pk=pk).filter(nombre__iexact=docente.nombre).exists():
            form.add_error("nombre", "Ya existe una ficha externa con ese nombre en el curso.")
        else:
            if registro and "activo" in form.changed_data and request.POST.get("confirmar") != "1":
                estado = "disponible" if docente.activo else "no disponible"
                return confirmar_estado(request, "Cambiar disponibilidad", f"¿Quieres marcar a {docente.nombre} como {estado}?",
                                        volver, campos=form.fields)
            docente.save()
            auditar(actor, actor, "guardar_docente_del_curso", curso=str(curso), docente=docente.pk)
            messages.success(request, "Docente guardado.")
            return redirect(volver)
    registros, orden = ordenar(request, registros, [
        ("nombre", "Nombre", "nombre"), ("escuela", "Escuela", "escuela_id"),
        ("departamento", "Departamento", "departamento_upm_id"), ("disponibilidad", "Disponibilidad", "activo"),
    ], inicial="nombre")
    return render(request, "personas/docentes_adicionales.html", {
        "pestana_carga": "externos", "form": form, "titulo": "Carga docente", "registros": registros,
        "grupo": grupo, "registro": registro, "puede_editar": puede_editar, **orden,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def comision(request, pk=None):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return pantalla_comision(request, bloquear_curso(request), actor_vigente(request))
    return pantalla_comision(request, exigir_curso_actual(request), request.user)


def pantalla_comision(request, curso, actor):
    if not acceso_tribunales(actor, curso):
        raise PermissionDenied
    puede_editar = actor.administra and curso.fase.editar_tribunales
    if request.method == "POST" and not puede_editar:
        raise PermissionDenied
    actuales, otros = {}, []
    registros = MiembroComision.objects.filter(curso=curso).select_related("docente__persona").order_by("pk")
    for miembro in registros:
        puesto = next((p for p, (_, alias) in PUESTOS_COMISION.items() if texto_busqueda(miembro.funcion) in alias), None)
        if puesto and puesto not in actuales:
            actuales[puesto] = miembro
        else:
            otros.append(miembro)
    form = ComisionForm(request.POST if request.method == "POST" else None, curso=curso, actuales=actuales,
                        otros=otros) if puede_editar else None
    if form and form.is_valid():
        cambios = {}
        for puesto in form.changed_data:
            anterior = actuales.get(puesto)
            nuevo = form.cleaned_data[puesto]
            cambios[puesto] = {"anterior": str(anterior.docente) if anterior else None, "nuevo": str(nuevo) if nuevo else None}
        if cambios:
            registros.filter(pk__in=[actuales[p].pk for p in cambios if p in actuales]).delete()
            MiembroComision.objects.bulk_create([
                MiembroComision(curso=curso, docente=form.cleaned_data[p], funcion=PUESTOS_COMISION[p][0])
                for p in cambios if form.cleaned_data[p]
            ])
            auditar(actor, actor, "guardar_comision", curso=str(curso), cambios=cambios)
            messages.success(request, "Comisión guardada.")
        return redirect("comision")
    puestos = [(etiqueta, actuales.get(puesto)) for puesto, (etiqueta, _) in PUESTOS_COMISION.items()]
    return render(request, "personas/comision.html", {"form": form, "puestos": puestos, "pestana_tribunales": "comision"})
