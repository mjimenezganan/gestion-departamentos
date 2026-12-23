from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .calculo_docente import (HORAS_POR_ECTS, SEMANAS, TIPOS_AUTORIZACION, clase_completa, clases_del_curso, decimal_de_horas,
                              horas_alumno, horas_por_asignatura, horas_por_subgrupo, intervalo_horas_alumno, media_horas,
                              reparto_por_matricula, semanas_separadas, validar_carga)
from .configuracion_general import configuracion_general
from .cursos import acceso_carga_docente, asignaturas_activas, asignaturas_de_carga, bloquear_curso, exigir_curso_actual
from .ediciones import avisar_edicion_interrumpida, fase_del_formulario, identificador_edicion
from .grupos_matricula import claves_grupos_computables
from .listados import coincide_busqueda, texto_busqueda, url_con_filtros
from .models import Asignatura, Auditoria, Curso, DepartamentoCatalogo, DocenteCurso, EscuelaUPM, FaseCurso, FusionDeClase, GrupoClase, HorasDeClase, MatriculaEnClase, Persona, SolicitudDocente
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


def materializar(curso, ficha, periodo, codigo):
    existente = MatriculaEnClase.objects.filter(asignatura=ficha, periodo=periodo, codigo=codigo).first()
    if existente:
        return existente.clase
    clase = GrupoClase.objects.create(curso=curso, periodo=periodo)
    MatriculaEnClase.objects.create(clase=clase, asignatura=ficha, periodo=periodo, codigo=codigo)
    return clase


def esta_editable(clase, actor, curso):
    if clase.periodo not in curso.fase.periodos_editables_docencia(actor):
        return False
    miembros = list(clase.matriculas.all())
    validas = set(asignaturas_de_carga(curso, actor).filter(
        pk__in=[m.asignatura_id for m in miembros], reporte_docencia_habilitado=True,
    ).values_list("pk", flat=True))
    return all(m.asignatura_id in validas and (m.periodo, m.codigo) in claves_grupos_computables(m.asignatura) for m in miembros)


@dataclass
class PrevisionAsignatura:
    ficha: Asignatura
    grupos: list[tuple[str, str]]
    sin_docencia: bool
    minimo_ects: Decimal | None
    maximo_ects: Decimal | None
    desvios: tuple[str, ...]

    @property
    def requiere_revision(self):
        return self.ficha.reporte_docencia_habilitado and (self.sin_docencia or self.minimo_ects is None or bool(self.desvios))

    @property
    def detalle_coordinador(self):
        docente = self.ficha.coordinador_carga
        cargo = "Coordinador" if self.ficha.coordinada else "Profesor responsable"
        if not docente:
            return f"Sin {cargo.lower()} asignado"
        correo = docente.persona.email if docente.persona_id else ""
        return f"{cargo}: {docente} · {correo}" if correo else f"{cargo}: {docente}"


ESTADOS_PREVISION = {
    "completadas": "Asignaturas completadas", "sin_docencia": "Sin horas declaradas",
    "reporte_deshabilitado": "Reporte deshabilitado",
    "menos_de_8": "Menos de 8 h/ECTS", "mas_de_12": "Más de 12 h/ECTS",
}


def seleccionar_prevision(request, curso, clases, *, solo_habilitadas=False):
    actor = request.user
    consulta = request.GET.get("q", "")
    terminos = texto_busqueda(consulta).split()
    semestre = request.GET.get("semestre", "")
    periodos = {semestre, "A", "I"} if semestre in {"1S", "2S"} else {"1S", "2S", "A", "I"}
    estado = request.GET.get("estado", "") if actor.administra else ""
    if estado not in ESTADOS_PREVISION:
        estado = ""
    fichas = asignaturas_de_carga(curso, actor)
    if solo_habilitadas:
        fichas = fichas.filter(reporte_docencia_habilitado=True)
    fichas = list(fichas)
    titulacion = request.GET.get("titulacion", "")
    asignadas = {(m.asignatura_id, m.periodo, m.codigo): clase for clase in clases for m in clase.matriculas.all()}
    por_id = {clase.pk: clase for clase in clases}
    intervalos = {clase.pk: intervalo_horas_alumno(clase, por_id) for clase in clases}
    filas = []
    for ficha in fichas:
        if titulacion and ficha.titulacion.codigo != titulacion:
            continue
        if not coincide_busqueda(f"{ficha} {ficha.titulacion.nombre} {ficha.titulacion.codigo}", terminos):
            continue
        claves = [(p, c) for p, c in claves_grupos_computables(ficha) if p in periodos]
        if not claves and semestre:
            continue
        grupos = [asignadas.get((ficha.pk, periodo, codigo)) for periodo, codigo in claves]
        sin_docencia = not any(clase and (clase.horas.all() or intervalos[clase.pk][1]) for clase in grupos)
        if estado == "reporte_deshabilitado":
            if ficha.reporte_docencia_habilitado:
                continue
        elif estado and not ficha.reporte_docencia_habilitado:
            continue
        if estado == "sin_docencia" and not sin_docencia:
            continue
        minimo = maximo = None
        if ficha.ects and grupos:
            franjas = [intervalos[clase.pk] if clase else (Fraction(0), Fraction(0)) for clase in grupos]
            minimo_exacto = min(inferior for inferior, _ in franjas) / Fraction(ficha.ects)
            maximo_exacto = max(superior for _, superior in franjas) / Fraction(ficha.ects)
            minimo, maximo = decimal_de_horas(minimo_exacto), decimal_de_horas(maximo_exacto)
        else:
            minimo_exacto = maximo_exacto = None
        desvios = tuple(
            codigo for codigo, se_aplica in (
                ("menos_de_8", not sin_docencia and minimo_exacto is not None and minimo_exacto < 8),
                ("mas_de_12", maximo_exacto is not None and maximo_exacto > HORAS_POR_ECTS),
            ) if se_aplica
        )
        if estado == "completadas":
            if minimo_exacto is None or desvios or not all(clase and clase_completa(clase) for clase in grupos):
                continue
        elif estado and estado not in ("sin_docencia", "reporte_deshabilitado") and estado not in desvios:
            continue
        filas.append(PrevisionAsignatura(ficha, claves, sin_docencia, minimo, maximo,
                                        tuple(ESTADOS_PREVISION[codigo] for codigo in desvios)))
    titulaciones = sorted({(f.titulacion.codigo, f.titulacion.nombre) for f in fichas}, key=lambda plan: texto_busqueda(plan[1]))
    return {"filas": filas, "q": consulta, "semestre": semestre, "estado": estado,
            "estados": ESTADOS_PREVISION, "titulacion": titulacion, "titulaciones": titulaciones,
            "puede_cambiar_reporte": actor.administra and curso.fase_id != FaseCurso.SOLO_LECTURA}


@never_cache
@login_required
@require_safe
def carga_docente(request):
    curso = exigir_curso_actual(request)
    if not acceso_carga_docente(request.user, curso):
        raise PermissionDenied
    return render(request, "personas/carga_docente.html",
                  seleccionar_prevision(request, curso, list(clases_del_curso(curso))))


class ImportarReportesForm(forms.Form):
    anterior = forms.ModelChoiceField(label="Curso de origen", queryset=Curso.objects.none())
    destino = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, initial={"destino": curso.pk}, **kwargs)
        origenes = Curso.objects.filter(
            titulacion__borrada=False, titulacion__ignorada=False,
            titulacion__asignatura__borrada=False, titulacion__asignatura__reporte_docencia_habilitado=False,
        ).exclude(pk=curso.pk).distinct()
        self.fields["anterior"].queryset = origenes
        if not origenes.exists():
            self.fields["anterior"].help_text = "No hay otros cursos con reportes detenidos."


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def importar_reportes(request):
    post = request.method == "POST"
    if post:
        bloquear_responsabilidades()
    actor = actor_vigente(request) if post else request.user
    exigir_admin(actor)
    curso = bloquear_curso(request) if post else exigir_curso_actual(request)
    if curso.fase_id == FaseCurso.SOLO_LECTURA:
        raise PermissionDenied
    volver = url_con_filtros(request, "carga_docente")
    form = ImportarReportesForm(request.POST if post else None, curso=curso)
    if form.is_valid():
        if form.cleaned_data["destino"] != curso.pk:
            raise PermissionDenied
        anterior = get_object_or_404(Curso.objects.select_for_update(), pk=form.cleaned_data["anterior"].pk)
        origen = set(asignaturas_activas(anterior).filter(reporte_docencia_habilitado=False)
                     .values_list("titulacion__codigo", "codigo"))
        destino = asignaturas_activas(curso).select_related("titulacion").order_by("titulacion__codigo", "codigo")
        comunes = [f for f in destino if (f.titulacion.codigo, f.codigo) in origen]
        cambios = [f for f in comunes if f.reporte_docencia_habilitado]
        resumen = (f"Ya detenidos: {len(comunes) - len(cambios)}. "
                   f"Sin coincidencia activa en destino: {len(origen) - len(comunes)}.")
        if not cambios:
            messages.info(request, "No hay reportes nuevos que detener. " + resumen)
            return redirect(volver)
        claves = [(f.pk, f.titulacion.codigo, f.codigo, f.nombre) for f in cambios]
        revision = sha256(repr((curso.pk, curso.fase_id, anterior.pk, claves)).encode()).hexdigest()
        if request.POST.get("revision") == revision:
            for ficha in cambios:
                guardar_estado_reporte(ficha, curso, actor, False, origen=str(anterior))
            messages.success(request, f"Reportes detenidos: {len(cambios)}. " + resumen)
            return redirect(volver)
        if "revision" in request.POST:
            messages.warning(request, "Han cambiado los datos. Revisa de nuevo las asignaturas.")
        return render(request, "personas/revisar_reportes.html", {
            "volver": volver, "anterior": anterior, "cambios": cambios, "resumen": resumen, "revision": revision,
        })
    return render(request, "personas/academico_form.html", {
        "form": form, "titulo": "Importar reportes detenidos de otro curso", "volver": volver,
        "descripcion": f"Se revisará todo el curso {curso}, con independencia de los filtros. "
                       "Solo se detendrán los reportes que coincidan por código de titulación y asignatura. "
                       "Se conservarán las horas y los reportes ya detenidos.",
        "boton": "Revisar asignaturas",
    })


def grupos_de_asignatura(ficha, clases):
    asignados = {(m.periodo, m.codigo): clase for clase in clases for m in clase.matriculas.all() if m.asignatura_id == ficha.pk}
    vistos = set()
    for periodo, codigo in claves_grupos_computables(ficha):
        clase = asignados.get((periodo, codigo))
        if clase:
            if clase.pk in vistos:
                continue
            vistos.add(clase.pk)
        yield periodo, codigo, clase


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def carga_asignatura(request, pk):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return pantalla_asignatura(request, bloquear_curso(request), actor_vigente(request), pk)
    return pantalla_asignatura(request, exigir_curso_actual(request), request.user, pk)


@never_cache
@login_required
@require_POST
@transaction.atomic
def cambiar_reporte_docencia(request, pk):
    bloquear_responsabilidades()
    curso = bloquear_curso(request)
    actor = actor_vigente(request)
    exigir_admin(actor)
    if curso.fase_id == FaseCurso.SOLO_LECTURA:
        raise PermissionDenied
    ficha = get_object_or_404(asignaturas_de_carga(curso, actor), pk=pk)
    estado = request.POST.get("habilitar")
    if estado not in {"0", "1"}:
        raise Http404
    habilitar = estado == "1"
    if guardar_estado_reporte(ficha, curso, actor, habilitar):
        messages.success(request, "Reporte de docencia habilitado." if habilitar else "Reporte de docencia deshabilitado.")
    if request.POST.get("origen") == "ficha":
        return redirect("carga_asignatura", pk=pk)
    return redirect(url_con_filtros(request, "carga_docente"))


def guardar_estado_reporte(ficha, curso, actor, habilitar, **detalle):
    if ficha.reporte_docencia_habilitado == habilitar:
        return False
    ficha.reporte_docencia_habilitado = habilitar
    ficha.save(update_fields=["reporte_docencia_habilitado"])
    auditar(actor, actor, "cambiar_reporte_docencia", curso=str(curso), asignatura=ficha.pk,
            habilitado=habilitar, **detalle)
    return True


def pantalla_asignatura(request, curso, actor, pk):
    es_post = request.method == "POST"
    firma = fase_del_formulario(request, actor, curso, "carga_asignatura", str(pk)) if es_post else None
    ficha = asignaturas_de_carga(curso, actor).filter(pk=pk).first() if acceso_carga_docente(actor, curso) else None
    if not ficha:
        if firma is not None:
            avisar_edicion_interrumpida(request, "La asignatura ha dejado de estar disponible.")
            return redirect("carga_docente")
        if not acceso_carga_docente(actor, curso):
            raise PermissionDenied
        raise Http404
    clases = list(clases_del_curso(curso))
    ubicaciones = opciones_ubicacion()
    grupos = [contexto_grupo(curso, actor, ficha, periodo, codigo, clase, clases, ubicaciones,
                            post=request.POST if es_post else None, en_asignatura=True)
              for periodo, codigo, clase in grupos_de_asignatura(ficha, clases)]
    editables = [grupo for grupo in grupos if grupo["form"]]
    error_guardado = ""
    if es_post:
        esperados = {grupo["form"].add_prefix("version") for grupo in editables}
        recibidos = {clave for clave in request.POST if clave.startswith("grupo-") and clave.endswith("-version")}
        if not editables or esperados != recibidos:
            if firma is not None:
                motivo = ("Han cambiado la fase o los grupos editables de la asignatura." if ficha.reporte_docencia_habilitado
                          else "Se ha deshabilitado el reporte de docencia de esta asignatura.")
                avisar_edicion_interrumpida(request, motivo)
                return redirect("carga_asignatura", pk=pk)
            raise PermissionDenied
        formularios_validos = [form.is_valid() for grupo in editables for form in (grupo["form"], grupo["profesorado"])]
        if all(formularios_validos):
            try:
                with transaction.atomic():
                    modificadas = set()
                    for grupo in editables:
                        clase_id = guardar_clase(curso, actor, ficha, grupo["clase"], grupo["form"].cleaned_data,
                                                grupo["profesorado"].filas(), grupo["periodo"], grupo["codigo"])
                        if clase_id:
                            modificadas.add(clase_id)
                    if modificadas:
                        validar_carga(curso, modificadas)
            except ValidationError as error:
                error_guardado = " ".join(error.messages)
            else:
                messages.success(request, "Docencia de la asignatura guardada.")
                return redirect("carga_asignatura", pk=pk)
        else:
            error_guardado = "Revisa los datos señalados en los grupos para guardar la asignatura."
    comunes = [grupo["comunes"] + grupo["fusion_comunes"] for grupo in grupos]
    pequenas = [grupo["pequenas"] + grupo["fusion_pequenas"] for grupo in grupos]
    totales_grupos = [grupo["total"] for grupo in grupos]
    medias = [media_horas(horas) for horas in (comunes, pequenas, totales_grupos)]
    comunes_media, pequenas_media, total_media = medias
    comunes_ects, pequenas_ects, media_ects = (horas / ficha.ects if ficha.ects and grupos else None for horas in medias)
    semestres = [p for p in ficha.periodos if p in ("1S", "2S")]
    imparticion = ["Semestral"] if semestres else []
    imparticion.extend(etiqueta for periodo, etiqueta in ficha.PERIODOS if periodo in ("A", "I") and periodo in ficha.periodos)
    horas = horas_por_asignatura(clases).get(ficha.pk, {})
    total = sum(horas.values())
    modalidades = {tipo: tipo.label for tipo in TIPOS_AUTORIZACION}
    modalidades[DocenteCurso.Tipo.EXTERNO] = "Docentes externos"
    porcentajes = [
        (etiqueta, decimal_de_horas(100 * sum(h for docente, h in horas.items() if docente.tipo == tipo) / total))
        for tipo, etiqueta in modalidades.items()
    ] if total else []
    reparto = [(matricula, [(docente, decimal_de_horas(horas)) for docente, horas in fila])
               for clase in clases for matricula, fila in reparto_por_matricula(clase)
               if matricula.asignatura_id == ficha.pk]
    return render(request, "personas/carga_asignatura.html", {
        "asignatura": ficha, "grupos": grupos, "reparto": reparto, "puede_guardar": bool(editables),
        "puede_cambiar_reporte": actor.administra and curso.fase_id != FaseCurso.SOLO_LECTURA,
        "error_guardado": error_guardado, "edicion_asignatura": identificador_edicion(actor, curso, "carga_asignatura", str(pk)),
        "imparticion": imparticion, "semestres": semestres,
        "comunes_media": comunes_media, "pequenas_media": pequenas_media, "total_media": total_media,
        "aviso_pequenas": len(set(pequenas)) > 1, "aviso_ects": len(set(totales_grupos)) > 1,
        "comunes_ects": comunes_ects, "pequenas_ects": pequenas_ects, "media_ects": media_ects,
        "total": decimal_de_horas(total), "porcentajes": porcentajes,
        "reparto_departamentos": reparto_departamental(ficha, horas, total),
    })


def reparto_departamental(ficha, horas, total):
    configuracion = configuracion_general()
    propio = configuracion.codigo_departamento
    nombres = dict(DepartamentoCatalogo.objects.values_list("codigo", "nombre"))
    nombres[propio] = configuracion.nombre_departamento
    codigos = {texto_busqueda(etiqueta): codigo for codigo, nombre in nombres.items() for etiqueta in (codigo, nombre)}
    declaradas = defaultdict(Fraction)
    for docente, cantidad in horas.items():
        codigo = propio
        if docente.tipo == DocenteCurso.Tipo.EXTERNO:
            codigo = docente.departamento_upm_id or codigos.get(texto_busqueda(docente.departamento))
        declaradas[codigo] += cantidad

    externos_implicados = ficha.departamentos_implicados - {propio}
    asignadas = {codigo: Decimal(ficha.responsabilidades_externas[codigo])
                 for codigo in externos_implicados if codigo in ficha.responsabilidades_externas}
    asignadas[propio] = ficha.responsabilidad
    pendientes = externos_implicados - asignadas.keys()
    if ficha.responsabilidad is not None and len(pendientes) == 1:
        restante = 100 - sum(asignadas.values())
        if restante >= 0:
            asignadas[pendientes.pop()] = restante

    codigos_tabla = [propio, *sorted((externos_implicados | declaradas.keys()) - {propio, None})]
    if declaradas.get(None):
        codigos_tabla.append(None)
    filas = []
    for codigo in codigos_tabla:
        declarada = decimal_de_horas(100 * declaradas[codigo] / total) if total else None
        asignada = asignadas.get(codigo)
        if codigo is not None and codigo != propio and codigo not in externos_implicados and ficha.responsabilidad == 100:
            asignada = Decimal(0)
        filas.append((codigo, nombres.get(codigo) or ("Sin departamento identificado" if codigo is None else ""),
                      declarada, asignada))
    return filas


MAX_SUBGRUPOS = 5


class DatosDeClaseForm(forms.Form):
    aula = forms.CharField(label="Aula", max_length=100, required=False)
    centro = forms.ChoiceField(label="Escuela", required=False)
    desdoblar = forms.BooleanField(label="Dividir alguna sesión en subgrupos más pequeños", required=False,
                                   widget=forms.CheckboxInput(attrs={"data-desdoblar": True}))
    subgrupos = forms.TypedChoiceField(label="Subgrupos", coerce=int, required=False,
                                      widget=forms.Select(attrs={"data-numero-subgrupos": True}))
    version = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, existentes, centros, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["centro"].choices = [(codigo, codigo) for codigo in centros]
        self.fields["subgrupos"].choices = [(n, n) for n in range(2, MAX_SUBGRUPOS + 1)]
        if existentes > MAX_SUBGRUPOS:
            self.fields["subgrupos"].choices += [(existentes, existentes)]
        if self.is_bound and not self["desdoblar"].value():
            self.data = self.data.copy()
            self.data.pop(self.add_prefix("subgrupos"), None)

    def clean(self):
        datos = super().clean()
        if self.add_prefix("aula") not in self.data:
            datos["aula"] = self.initial["aula"]
        # Una referencia implícita sin aula no debe crear grupos vacíos al guardar la asignatura.
        if not datos.get("aula") and datos.get("centro") == self.initial["centro"] and not self.initial["aula"]:
            datos["centro"] = None
        if not datos.get("desdoblar"):
            datos["subgrupos"] = 0
        elif not datos.get("subgrupos") and not self.has_error("subgrupos"):
            self.add_error("subgrupos", "Indica cuántos subgrupos hay.")
        return datos


class ProfesorDeClaseForm(forms.Form):
    docente = forms.TypedChoiceField(label="Docente", coerce=int,
                                    widget=forms.Select(attrs={"data-selector-docente": True}))

    def __init__(self, *args, opciones, existentes, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["docente"].choices = [("", "Selecciona un docente"), *opciones]
        self.indices = range(max(MAX_SUBGRUPOS, existentes) + 1)
        for indice in self.indices:
            etiqueta = f"Subgrupo {indice}" if indice else "Grupo principal"
            self.fields[f"horas_{indice}"] = forms.DecimalField(
                label=etiqueta, min_value=0, max_digits=7, decimal_places=2, required=False,
                widget=forms.NumberInput(attrs={"data-horas-indice": indice, "aria-label": etiqueta}),
            )

    @property
    def horas_por_subgrupo(self):
        return [(indice, self[f"horas_{indice}"]) for indice in self.indices if indice]

    def clean(self):
        datos = super().clean()
        if "docente" in datos and not any(datos.get(f"horas_{i}") for i in self.indices):
            raise ValidationError("Introduce horas para el docente o quita su fila.")
        return datos


class ProfesoradoDeClaseFormSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        docentes = [form.cleaned_data["docente"] for form in self.forms
                    if form.cleaned_data and not form.cleaned_data.get("DELETE")]
        if len(set(docentes)) != len(docentes):
            raise ValidationError("Registra todas las horas de cada docente en una sola fila.")

    def filas(self):
        return [
            {"docente": form.cleaned_data["docente"], "subgrupo": indice, "horas": form.cleaned_data[f"horas_{indice}"]}
            for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE")
            for indice in form.indices if form.cleaned_data.get(f"horas_{indice}")
        ]


ProfesoradoDeClase = forms.formset_factory(ProfesorDeClaseForm, formset=ProfesoradoDeClaseFormSet, extra=0, can_delete=True)


def docentes_del_grupo(curso, fichas, clase):
    autorizados = SolicitudDocente.objects.filter(asignatura__in=fichas, vigente=True).values("beneficiario_id")
    existentes = {fila.docente_id for fila in clase.horas.all()} if clase.pk else set()
    candidatos = DocenteCurso.objects.filter(curso=curso).select_related("persona")
    ids_autorizados = {fila["beneficiario_id"] for fila in autorizados}
    opciones = defaultdict(list)
    if any(not ficha.coordinada for ficha in fichas):
        candidatos = candidatos.filter(tipo=DocenteCurso.Tipo.INTERNO, persona__isnull=False)
    for docente in candidatos:
        disponible = docente.activo and (docente.persona is None or docente.persona.is_active)
        if docente.tipo == DocenteCurso.Tipo.INTERNO:
            disponible = disponible and docente.persona_id and docente.persona.colectivo == Persona.Colectivo.PROFESORADO
        if docente.pk in existentes or disponible and (
            docente.tipo in (DocenteCurso.Tipo.INTERNO, DocenteCurso.Tipo.EXTERNO) or docente.pk in ids_autorizados
        ):
            opciones[docente.tipo].append((docente.pk, str(docente)))
    orden = (DocenteCurso.Tipo.INTERNO, *TIPOS_AUTORIZACION, DocenteCurso.Tipo.EXTERNO)
    return [(tipo.label, opciones[tipo]) for tipo in orden if opciones[tipo]]


def estado_clase(clase):
    filas = list(clase.horas.order_by("pk").values_list("docente_id", "subgrupo", "horas")) if clase.pk else []
    grupos = list(clase.matriculas.order_by("pk").values_list("asignatura_id", "periodo", "codigo")) if clase.pk else []
    entrantes = sorted((f.origen_id, f.semana, f.aula, f.centro_id) for f in clase.fusiones_entrantes.all()) if clase.pk else []
    saliente = getattr(clase, "fusion_saliente", None)
    return clase.aula, clase.centro_id, clase.subgrupos, str(clase.horas_subgrupo), filas, grupos, entrantes, (
        (saliente.destino_id, saliente.semana, saliente.aula, saliente.centro_id) if saliente else None
    )


def huella_clase(clase):
    return sha256(repr(estado_clase(clase)).encode()).hexdigest()


def resumen_auditoria(clase):
    return {
        "aula": clase.aula, "centro": clase.centro_id, "subgrupos": clase.subgrupos, "horas_subgrupo": str(clase.horas_subgrupo),
        "docencia": [{"nombre": str(f.docente), "subgrupo": f.subgrupo, "horas": str(f.horas)} for f in clase.horas.all()],
    }


def guardar_ubicacion(curso, actor, clase, aula, centro_id):
    if (clase.aula, clase.centro_id) == (aula, centro_id):
        return
    if not aula and (hasattr(clase, "fusion_saliente") or clase.fusiones_entrantes.exists()):
        raise ValidationError("Una clase fusionada debe conservar un aula.")
    anterior, centro_anterior = clase.aula, clase.centro_id
    if anterior:
        FusionDeClase.objects.filter(destino=clase, aula="").update(aula=anterior)
    clase.aula = aula
    clase.centro_id = centro_id
    clase.save(update_fields=["aula", "centro"])
    auditar(actor, actor, "guardar_aula_clase", curso=str(curso), clase_docente=clase.pk,
            antes=anterior, aula=aula, centro_anterior=centro_anterior, centro=centro_id)


def guardar_clase(curso, actor, ficha, clase, datos, filas, periodo, codigo):
    if datos["version"] != huella_clase(clase):
        raise ValidationError("El grupo ha cambiado desde que abriste la ficha. Recárgala antes de guardar.")
    subgrupos = datos["subgrupos"]
    horas = defaultdict(Decimal)
    for fila in filas:
        indice = fila["subgrupo"]
        if indice > subgrupos:
            raise ValidationError(f"Grupo {codigo}: el subgrupo {indice} ya no existe. Revisa las horas asignadas.")
        horas[indice] += fila["horas"]
    anteriores = {(f.docente_id, f.subgrupo): f.horas for f in clase.horas.all()} if clase.pk else {}
    nuevas = {(f["docente"], f["subgrupo"]): f["horas"] for f in filas}
    cambia_carga = anteriores != nuevas or clase.subgrupos != subgrupos
    aula = datos.get("aula", clase.aula)
    centro = datos.get("centro") or clase.centro_id
    if not cambia_carga and (aula, centro) == (clase.aula, clase.centro_id):
        return None
    if not clase.pk:
        clase = materializar(curso, ficha, periodo, codigo)
    anterior = resumen_auditoria(clase)
    guardar_ubicacion(curso, actor, clase, aula, centro)
    if not cambia_carga:
        return None
    clase.subgrupos = subgrupos
    media_subgrupo = media_horas([horas[i] for i in range(1, subgrupos + 1)]).quantize(Decimal("0.01"))
    clase.horas_subgrupo = min(media_subgrupo, Decimal("99999.99"))
    clase.save(update_fields=["subgrupos", "horas_subgrupo"])
    HorasDeClase.objects.filter(clase=clase).delete()
    HorasDeClase.objects.bulk_create([
        HorasDeClase(clase=clase, docente_id=fila["docente"], subgrupo=fila["subgrupo"], horas=fila["horas"]) for fila in filas
    ])
    actual = resumen_auditoria(GrupoClase.objects.get(pk=clase.pk))
    auditar(actor, actor, "guardar_carga_docente", curso=str(curso), clase_docente=clase.pk, asignatura=ficha.pk,
            anterior=anterior, actual=actual)
    return clase.pk


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def carga_grupo(request, pk, periodo, codigo):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return pantalla_grupo(request, bloquear_curso(request), actor_vigente(request), pk, periodo, codigo)
    return pantalla_grupo(request, exigir_curso_actual(request), request.user, pk, periodo, codigo)


def pantalla_grupo(request, curso, actor, pk, periodo, codigo):
    referencia = f"{pk}:{periodo}:{codigo}"
    es_post = request.method == "POST"
    firma = fase_del_formulario(request, actor, curso, "carga_docente", referencia) if es_post else None
    ficha = asignaturas_de_carga(curso, actor).filter(pk=pk).first() if acceso_carga_docente(actor, curso) else None
    if not ficha or (periodo, codigo) not in claves_grupos_computables(ficha):
        if firma is not None:
            avisar_edicion_interrumpida(request, "La asignatura o su grupo de matrícula han dejado de estar disponibles.")
            return redirect("inicio")
        if not ficha and acceso_carga_docente(actor, curso):
            raise Http404
        raise PermissionDenied
    clases = list(clases_del_curso(curso))
    clase = next((c for c in clases if any(
        m.asignatura_id == ficha.pk and (m.periodo, m.codigo) == (periodo, codigo) for m in c.matriculas.all()
    )), GrupoClase(curso=curso, periodo=periodo))
    bloque = contexto_grupo(curso, actor, ficha, periodo, codigo, clase, clases, opciones_ubicacion(),
                            post=request.POST if es_post else None)
    if es_post:
        destino = reverse("carga_asignatura", args=[pk])
        form, profesorado = bloque["form"], bloque["profesorado"]
        if not form:
            if firma is None:
                raise PermissionDenied
            avisar_edicion_interrumpida(request, "La fase ya no permite editar este grupo de clase.")
            return redirect(destino)
        datos_validos, filas_validas = form.is_valid(), profesorado.is_valid()
        if datos_validos and filas_validas:
            try:
                with transaction.atomic():
                    modificada = guardar_clase(curso, actor, ficha, clase, form.cleaned_data, profesorado.filas(), periodo, codigo)
                    if modificada:
                        validar_carga(curso, [modificada])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Docencia guardada para el grupo de clase.")
                return redirect(destino)
    return render(request, "personas/carga_grupo.html", {"asignatura": ficha, "bloque": bloque, **bloque})


def identificador_grupo(periodo, codigo):
    return "grupo-" + sha256(f"{periodo}:{codigo}".encode()).hexdigest()[:16]


def opciones_ubicacion():
    return list(EscuelaUPM.objects.values_list("pk", flat=True)), configuracion_general().centro_referencia_id


def contexto_grupo(curso, actor, ficha, periodo, codigo, clase, clases, ubicaciones, *, post=None, en_asignatura=False):
    clase = clase or GrupoClase(curso=curso, periodo=periodo)
    grupo_id = identificador_grupo(periodo, codigo)
    miembros = list(clase.matriculas.all()) if clase.pk else []
    fichas = {m.asignatura for m in miembros} or {ficha}
    editar = all(f.coordinada or f.admite_prevision for f in fichas) and ficha.reporte_docencia_habilitado and (
        esta_editable(clase, actor, curso) if clase.pk else periodo in curso.fase.periodos_editables_docencia(actor)
    )
    form = profesorado = None
    if editar:
        auto_id = f"{grupo_id}-%s"
        opciones = docentes_del_grupo(curso, fichas, clase)
        prefijo = grupo_id if en_asignatura else None
        centros, referencia = ubicaciones
        form = DatosDeClaseForm(post, prefix=prefijo, auto_id=auto_id, existentes=clase.subgrupos, centros=centros, initial={
            "aula": clase.aula, "centro": clase.centro_id or referencia,
            "desdoblar": bool(clase.subgrupos), "subgrupos": clase.subgrupos or 2, "version": huella_clase(clase),
        })
        inicial = {}
        for hora in clase.horas.all() if clase.pk else ():
            inicial.setdefault(hora.docente_id, {"docente": hora.docente_id})[f"horas_{hora.subgrupo}"] = hora.horas
        profesorado = ProfesoradoDeClase(post, prefix=f"{prefijo}-profesorado" if prefijo else "profesorado",
                                         auto_id=auto_id, initial=list(inicial.values()),
                                         form_kwargs={"opciones": opciones, "existentes": clase.subgrupos})
    comunes, horas_subgrupos = horas_por_subgrupo(clase)
    pequenas = media_horas(horas_subgrupos)
    saliente = getattr(clase, "fusion_saliente", None)
    fusion_comunes = fusion_pequenas = Decimal("0")
    semanas = semanas_separadas(clase)
    if saliente:
        destino = saliente.destino
        comunes_destino, pequenas_destino = horas_alumno(next((c for c in clases if c.pk == destino.pk), destino))
        fraccion = Decimal(SEMANAS - semanas) / SEMANAS
        fusion_comunes, fusion_pequenas = comunes_destino * fraccion, pequenas_destino * fraccion
    compartidas = fusion_comunes + fusion_pequenas
    total = comunes + pequenas + compartidas
    subgrupos = list(enumerate(horas_subgrupos, start=1))
    historial = []
    if clase.pk:
        historial = Auditoria.objects.filter(detalle__curso=str(curso), detalle__clase_docente=clase.pk,
                                             accion="guardar_carga_docente").select_related("actor").order_by("-fecha")[:20]
    return {
        "centros": ubicaciones[0], "clase": clase, "codigo": codigo, "miembros": miembros, "periodo": periodo, "grupo_id": grupo_id,
        "fusion_entrante": next(iter(clase.fusiones_entrantes.all()), None) if clase.pk else None,
        "comunes": comunes, "pequenas": pequenas, "compartidas": compartidas, "total": total,
        "horas_por_ects": total / ficha.ects if ficha.ects else None,
        "subgrupos": subgrupos, "aviso_subgrupos": len(set(horas_subgrupos)) > 1,
        "fusion_comunes": fusion_comunes, "fusion_pequenas": fusion_pequenas,
        "semanas_separadas": semanas, "limite_tramo": ficha.ects * HORAS_POR_ECTS * semanas / SEMANAS if ficha.ects else None,
        "filas": list(clase.horas.all()) if clase.pk else [], "historial": historial,
        "form": form, "profesorado": profesorado,
        "reporte_bloqueado_por_union": ficha.reporte_docencia_habilitado and any(
            not m.asignatura.reporte_docencia_habilitado for m in miembros
        ),
        "origenes_actuales": [
            (origen.pk if origen and origen.horas.all() else None, origen.nombre_union if origen and origen.nombre_union
             else f"Grupo {grupo}", semestre)
            for semestre, grupo, origen in grupos_de_asignatura(ficha, clases)
            if (semestre, grupo) != (periodo, codigo) and (not clase.pk or not origen or origen.pk != clase.pk)
        ] if editar else (),
        "edicion": identificador_edicion(actor, curso, "carga_docente", f"{ficha.pk}:{periodo}:{codigo}"),
    }
