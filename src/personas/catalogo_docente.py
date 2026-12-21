from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.formats import number_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .autorizaciones_docentes import asignaturas_de_autorizaciones
from .calculo_docente import clases_del_curso, validar_carga
from .configuracion_general import configuracion_general
from .cursos import acceso_catalogo, bloquear_curso, exigir_curso_actual
from .ediciones import confirmar_estado
from .grupos_matricula import claves_grupos_computables, formulario_grupos, grupos_computables
from .listados import coincide_busqueda, ordenar, texto_busqueda, url_con_filtros
from .models import Asignatura, DepartamentoCatalogo, FaseCurso, SolicitudDocente, TipoAsignatura, Titulacion, Tribunal
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente


class TitulacionForm(forms.ModelForm):
    class Meta:
        model = Titulacion
        fields = ["codigo", "acronimo", "nombre"]


class AsignaturaForm(forms.ModelForm):
    ects = forms.DecimalField(label="ECTS", min_value=0, max_digits=5, decimal_places=2, required=False, localize=True)
    responsabilidad = forms.DecimalField(label="Responsabilidad del Departamento (%)", min_value=0, max_value=100,
                                        decimal_places=2, required=False)
    periodos = forms.MultipleChoiceField(label="Impartición", required=False, choices=Asignatura.PERIODOS,
                                        widget=forms.CheckboxSelectMultiple)
    tipo_asignatura = forms.ChoiceField(label="Tipo de asignatura", required=False)
    departamento_responsable = forms.MultipleChoiceField(label="Departamento responsable", required=False,
                                                        help_text="Selecciona los departamentos responsables que correspondan.")
    departamentos_participantes = forms.MultipleChoiceField(label="Departamentos participantes", required=False,
                                                          help_text="Incluye los departamentos que imparten docencia en la asignatura.")

    class Meta:
        model = Asignatura
        fields = ["titulacion", "codigo", "nombre", "curso_plan", "tipo_asignatura", "departamento_responsable",
                  "departamentos_participantes", "idiomas", "periodos", "ects", "responsabilidad", "coordinada"]

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, **kwargs)
        titulos = Titulacion.objects.filter(curso=curso, borrada=False)
        self.fields["titulacion"].queryset = titulos.filter(Q(ignorada=False) | Q(pk=self.instance.titulacion_id))
        tipos = dict(TipoAsignatura.objects.values_list("codigo", "nombre"))
        actual = self.instance.tipo_asignatura
        if actual and actual not in tipos:
            tipos[actual] = self.instance.nombre_tipo_api or actual
        self.fields["tipo_asignatura"].choices = [("", "—")] + [(k, f"{k} · {v}") for k, v in tipos.items()]
        departamentos = dict(DepartamentoCatalogo.objects.values_list("codigo", "nombre"))
        for codigo in self.instance.responsables + self.instance.departamentos_participantes:
            departamentos.setdefault(codigo, codigo)
        opciones = [(k, f"{k} · {v}") for k, v in departamentos.items()]
        self.fields["departamento_responsable"].choices = opciones
        self.fields["departamentos_participantes"].choices = opciones
        self.initial["departamento_responsable"] = self.instance.responsables
        self.initial["periodos"] = self.instance.periodos
        propio = configuracion_general().codigo_departamento
        implicados = self.instance.departamentos_implicados
        if self.is_bound:
            implicados = set(self["departamentos_participantes"].data or ()) | set(self["departamento_responsable"].data or ())
        self.campos_responsabilidades = {}
        for codigo in sorted(implicados.intersection(departamentos) - {propio}):
            clave = f"responsabilidad-{codigo}"
            self.campos_responsabilidades[codigo] = clave
            self.fields[clave] = forms.DecimalField(
                label=f"{codigo} · {departamentos[codigo]}", required=False, min_value=0, max_value=100,
                decimal_places=2, initial=self.instance.responsabilidades_externas.get(codigo),
            )

    def clean_departamento_responsable(self):
        return ", ".join(sorted(set(self.cleaned_data["departamento_responsable"])))

    def clean(self):
        datos = super().clean()
        if "departamentos_participantes" in datos and "departamento_responsable" in datos:
            responsables = {codigo for codigo in datos["departamento_responsable"].split(", ") if codigo}
            datos["departamentos_participantes"] = sorted(set(datos["departamentos_participantes"]) | responsables)
        if sum((datos[clave] for clave in self.campos_responsabilidades.values() if datos.get(clave) is not None),
               datos.get("responsabilidad") or Decimal(0)) > 100:
            raise ValidationError("Los porcentajes de responsabilidad de los departamentos no pueden sumar más de 100 %.")
        return datos

    def save(self, commit=True):
        ficha = super().save(commit=False)
        ficha.responsabilidades_externas = {
            codigo: str(self.cleaned_data[clave]) for codigo, clave in self.campos_responsabilidades.items()
            if self.cleaned_data[clave] is not None
        }
        periodos = self.cleaned_data["periodos"] or ["I"]
        if "A" in periodos:
            periodos = ["A"]
        ficha.imparticion = {periodo: ficha.imparticion.get(periodo, []) for periodo in periodos}
        if "tipo_asignatura" in self.changed_data:
            ficha.nombre_tipo_api = ""
        if commit:
            ficha.save()
        return ficha


MODULOS = {
    "asignaturas": (AsignaturaForm, "Asignaturas"),
    "titulaciones": (TitulacionForm, "Titulaciones"),
}
FILAS_ASIGNATURA = (
    ("", ("titulacion",)),
    ("identidad-asignatura", ("codigo", "nombre")),
    ("", ("curso_plan", "idiomas", "tipo_asignatura")),
    ("", ("departamento_responsable", "departamentos_participantes")),
    ("", ("ects", "responsabilidad")),
    ("", ("periodos", "coordinada")),
)


def anomalia_grupos(asignatura, numero, configuracion):
    if numero == 0:
        return "Todos los grupos están excluidos" if any(asignatura.imparticion.values()) else "Sin grupos de matrícula"
    titulo = texto_busqueda(asignatura.titulacion.nombre).split()
    if titulo and ("master" in titulo or titulo[0] == "mu"):
        limite = configuracion.max_grupos_master
        nivel = "máster"
    elif "grado" in titulo:
        limite = configuracion.max_grupos_grado
        nivel = "grado"
    else:
        return ""
    return f"Supera el umbral de {nivel} ({limite})" if numero > limite else ""


def registros_catalogo(tipo, curso):
    if tipo == "titulaciones":
        return Titulacion.objects.filter(curso=curso)
    return Asignatura.objects.filter(titulacion__curso=curso).select_related("titulacion")


@never_cache
@login_required
def catalogo_docente(request, tipo="asignaturas"):
    if tipo not in MODULOS:
        raise Http404
    curso = exigir_curso_actual(request)
    if not acceso_catalogo(request.user, curso):
        raise PermissionDenied
    es_asignatura = tipo == "asignaturas"
    consulta = request.GET.get("q", "").strip()[:120]
    estado = request.GET.get("estado", "activas") if request.user.administra else "activas"
    estados = {"activas", "borradas", "todas"} if es_asignatura else {"activas", "borradas", "todas", "ignorada"}
    if estado not in estados:
        estado = "activas"
    registros = registros_catalogo(tipo, curso)
    if es_asignatura:
        registros = registros.filter(titulacion__ignorada=False, titulacion__borrada=False)
        visibles = curso.fase.periodos_autorizaciones(request.user)
        if visibles:
            asignaturas_visibles = asignaturas_de_autorizaciones(curso, request.user).filter(pk=OuterRef("pk"))
            pendientes = SolicitudDocente.objects.filter(asignatura_id=OuterRef("pk"), vigente=True).exclude(
                estado=SolicitudDocente.Estado.UPM,
            )
            registros = registros.annotate(pendientes_upm=Exists(pendientes) & Exists(asignaturas_visibles))
    elif estado == "ignorada":
        registros = registros.filter(ignorada=True, borrada=False)
    elif estado == "activas":
        registros = registros.filter(ignorada=False)
    if estado not in {"todas", "ignorada"}:
        registros = registros.filter(borrada=estado == "borradas")
    titulaciones = Titulacion.objects.filter(curso=curso, borrada=False, ignorada=False)
    titulacion = request.GET.get("titulacion", "")
    coordinacion = request.GET.get("coordinacion", "")
    if es_asignatura:
        if titulacion:
            registros = registros.filter(titulacion__codigo=titulacion)
        if coordinacion in {"si", "no"}:
            registros = registros.filter(coordinada=coordinacion == "si")
    criterios = [("nombre", "Nombre", "nombre"), ("codigo", "Código", "codigo")]
    criterios.append(("titulacion", "Titulación", "titulacion__nombre") if es_asignatura else ("acronimo", "Acrónimo", "acronimo"))
    registros, orden = ordenar(request, registros, criterios, inicial="nombre")
    if consulta:
        terminos = texto_busqueda(consulta).split()
        registros = [ficha for ficha in registros if coincide_busqueda(f"{ficha.codigo} {ficha.nombre}", terminos)]
    if es_asignatura:
        tipos = dict(TipoAsignatura.objects.values_list("codigo", "nombre"))
        departamentos = dict(DepartamentoCatalogo.objects.values_list("codigo", "nombre"))
        departamento = configuracion_general()
        departamentos.setdefault(departamento.codigo_departamento, departamento.nombre_departamento)
        for ficha in registros:
            incluidos = grupos_computables(ficha)
            ficha.numero_grupos = len(incluidos)
            ficha.anomalia_grupos = anomalia_grupos(ficha, ficha.numero_grupos, departamento)
            ficha.detalle_grupos = ", ".join(incluidos) or (
                "Todos los grupos de matrícula están excluidos." if any(ficha.imparticion.values())
                else "Sin grupos de matrícula."
            )
            ficha.pendientes_upm = getattr(ficha, "pendientes_upm", False) and bool(set(ficha.periodos).intersection(visibles))
            ficha.etiqueta_tipo = tipos.get(ficha.tipo_asignatura) or ficha.nombre_tipo_api
            if ficha.tipo_asignatura == "P" and ficha.nombre_tipo_api:
                ficha.etiqueta_tipo = ficha.nombre_tipo_api
            ficha.responsables_con_nombre = [(d, departamentos.get(d, d)) for d in ficha.responsables]
            participantes = [
                f"{d} · {departamentos.get(d, d)}" for d in ficha.departamentos_participantes
            ]
            ficha.detalle_sin_responsable = (
                "Departamento responsable sin indicar. Participantes: " + "; ".join(participantes)
                if participantes else "Departamento responsable sin indicar."
            )
            ects_departamento = ficha.ects_departamento
            if ects_departamento is not None and ficha.responsabilidad != 100:
                ects_departamento = ects_departamento.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                ficha.reparto_ects = (
                    f"{number_format(ects_departamento.normalize())}/{number_format(ficha.ects.normalize())}"
                    f" ({number_format(ficha.responsabilidad.normalize())}%)"
                )
    return render(request, "personas/catalogo_docente.html", {
        "registros": registros, "tipo": tipo, "subtitulo": MODULOS[tipo][1], "q": consulta, "estado": estado,
        "editar_catalogo": request.user.administra and curso.fase.editar_asignaturas,
        "importar_catalogo": curso.fase.permite_importar_asignaturas(request.user),
        "titulaciones": titulaciones, "titulacion": titulacion, "coordinacion": coordinacion, **orden,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def editar_catalogo_docente(request, tipo, pk=None):
    if tipo not in MODULOS:
        raise Http404
    curso = exigir_curso_actual(request)
    if not request.user.administra or not curso.fase.editar_asignaturas:
        if request.method != "GET" or pk is None or not acceso_catalogo(request.user, curso):
            raise PermissionDenied
        registros = registros_catalogo(tipo, curso)
        if not request.user.administra:
            requisitos = ({"titulacion__ignorada": False, "titulacion__borrada": False}
                          if tipo == "asignaturas" else {"ignorada": False})
            registros = registros.filter(borrada=False, **requisitos)
        registro = get_object_or_404(registros, pk=pk)
        contexto = {"tipo": tipo, "registro": registro}
        if tipo == "asignaturas":
            grupos = [(etiqueta, registro.imparticion[periodo]) for periodo, etiqueta in Asignatura.PERIODOS
                      if registro.imparticion.get(periodo)]
            nombres = dict(DepartamentoCatalogo.objects.values_list("codigo", "nombre"))
            departamento = configuracion_general()
            nombres.setdefault(departamento.codigo_departamento, departamento.nombre_departamento)
            tipo_largo = TipoAsignatura.objects.filter(pk=registro.tipo_asignatura).values_list("nombre", flat=True).first()
            contexto.update(
                departamentos=[nombres.get(codigo, codigo) for codigo in registro.responsables],
                participantes=[nombres.get(codigo, codigo) for codigo in registro.departamentos_participantes],
                tipo_asignatura=registro.nombre_tipo_api or tipo_largo or registro.tipo_asignatura,
                grupos_matricula=grupos,
                total_grupos_matricula=sum(len(filas) for _, filas in grupos),
                total_grupos_computables=len(grupos_computables(registro)),
            )
        return render(request, "personas/catalogo_docente_ficha.html", contexto)
    formulario, titulo = MODULOS[tipo]
    volver = url_con_filtros(request, "catalogo_docente_tipo", tipo=tipo)
    opciones = {"curso": curso} if tipo == "asignaturas" else {}
    grupos = None
    registro = get_object_or_404(registros_catalogo(tipo, curso), pk=pk) if pk else None
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            curso = bloquear_curso(request)
            actor = actor_vigente(request)
            if not actor.administra or not curso.fase.editar_asignaturas:
                raise PermissionDenied
            registro = get_object_or_404(registros_catalogo(tipo, curso), pk=pk) if pk else None
            accion = request.POST.get("accion")
            if tipo == "titulaciones" and registro and accion in {"ignorar", "incorporar"}:
                if registro.borrada:
                    raise PermissionDenied
                if request.POST.get("confirmar") != "1":
                    titulo_accion = "Ignorar titulación" if accion == "ignorar" else "Incorporar titulación"
                    return confirmar_estado(request, titulo_accion, f"¿Quieres {accion} «{registro.nombre}»?",
                                            volver, campos=("accion",))
                registro.ignorada = accion == "ignorar"
                registro.save(update_fields=["ignorada"])
                auditar(actor, actor, accion + "_titulacion", curso=str(curso), registro=pk)
                messages.success(request, "Titulación ignorada." if registro.ignorada else "Titulación incorporada.")
                return redirect(volver)
            if registro and accion in {"borrar", "restaurar"}:
                borrar = accion == "borrar"
                if request.POST.get("confirmar") != "1":
                    titulo_accion = "Dar de baja" if borrar else "Restaurar"
                    return confirmar_estado(request, titulo_accion, f"¿Quieres {titulo_accion.lower()} «{registro.nombre}»?",
                                            volver, campos=("accion",))
                if tipo == "titulaciones" and borrar and registro.asignatura_set.exists():
                    messages.error(request, "La titulación tiene asignaturas vinculadas y sigue en activo.")
                else:
                    registro.borrada = borrar
                    registro.save(update_fields=["borrada"])
                    auditar(actor, actor, accion + "_catalogo_docente", curso=str(curso), tipo=tipo, registro=pk)
                    messages.success(request, "Catálogo actualizado.")
                return redirect(volver)
            form = formulario(request.POST, instance=registro, **opciones)
            if tipo == "asignaturas":
                grupos = formulario_grupos(request, registro)
            grupos_validos = grupos is None or not grupos.is_bound or grupos.is_valid()
            if form.is_valid() and grupos_validos:
                try:
                    with transaction.atomic():
                        valor = form.save(commit=False)
                        if tipo == "titulaciones":
                            valor.curso = curso
                        elif grupos.is_bound:
                            seleccionados = grupos.grupos()
                            valor.imparticion = {p: seleccionados.get(p, []) for p in valor.periodos}
                        vinculadas = list(valor.matriculas_en_clase.values_list("periodo", "codigo", "clase_id")) if (
                            tipo == "asignaturas" and valor.pk
                        ) else []
                        if vinculadas:
                            disponibles = set(claves_grupos_computables(valor))
                            retiradas = {clase for p, c, clase in vinculadas if (p, c) not in disponibles}
                            if retiradas:
                                if curso.fase_id == FaseCurso.SOLO_LECTURA:
                                    raise ValidationError("La fase Sólo lectura impide eliminar grupos de clase.")
                                clases = clases_del_curso(curso).filter(pk__in=retiradas)
                                if any(c.horas.all() or c.subgrupos or len(c.matriculas.all()) > 1
                                       or hasattr(c, "fusion_saliente") or c.fusiones_entrantes.all() for c in clases):
                                    raise ValidationError("Los grupos retirados tienen docencia o están agrupados. Revísalos en Carga docente.")
                                clases.delete()
                                vinculadas = [(p, c, clase) for p, c, clase in vinculadas if clase not in retiradas]
                        if tipo == "asignaturas" and not valor.admite_prevision:
                            valor.coordinador_prevision = None
                        valor.save()
                        if vinculadas and {"ects", "responsabilidad", "coordinada"}.intersection(form.changed_data):
                            validar_carga(curso, {clase for _, _, clase in vinculadas})
                        if tipo == "titulaciones" and "codigo" in form.changed_data:
                            Tribunal.objects.filter(ficha_asignatura__titulacion=valor).update(titulacion=valor.codigo)
                        elif tipo == "asignaturas" and registro:
                            Tribunal.objects.filter(ficha_asignatura=valor).update(
                                codigo=valor.codigo, asignatura=valor.nombre, titulacion=valor.titulacion.codigo,
                            )
                except ValidationError as error:
                    form.add_error(None, error)
                except IntegrityError:
                    form.add_error("codigo", "Ya existe este código en el catálogo correspondiente.")
                else:
                    auditar(actor, actor, "guardar_catalogo_docente", curso=str(curso), tipo=tipo, registro=valor.pk)
                    messages.success(request, "Catálogo actualizado.")
                    return redirect(volver)
    else:
        form = formulario(instance=registro, **opciones)
        if tipo == "asignaturas":
            grupos = formulario_grupos(request, registro)
    return render(request, "personas/catalogo_docente_form.html", {
        "form": form, "titulo": titulo, "tipo": tipo, "registro": registro, "volver": volver, "grupos": grupos,
        "responsabilidades_externas": [form[clave] for clave in form.campos_responsabilidades.values()]
        if tipo == "asignaturas" else (),
        "filas_campos": [(estilo, [form[campo] for campo in campos]) for estilo, campos in FILAS_ASIGNATURA]
        if tipo == "asignaturas" else (),
    })
