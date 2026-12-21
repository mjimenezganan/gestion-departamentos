import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from io import StringIO
from itertools import groupby

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .calculo_docente import TIPOS_AUTORIZACION, clases_del_curso, decimal_de_horas, reparto_por_modalidad
from .carga_docente import guardar_estado_reporte
from .configuracion_general import configuracion_general
from .cursos import bloquear_curso, exigir_curso_actual
from .grupos_matricula import claves_grupos_computables
from .listados import texto_busqueda
from .models import Asignatura, DocenteCurso, FaseCurso, SolicitudDocente, Titulacion
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente, exigir_admin


CABECERA = (
    "Cód. plan", "Nombre plan", "Curso", "Cód. Asig.", "Nombre Asig.", "ID Grupo",
    "Nombre Grupo", "Duración", "Profesor", "Horas teoría", "Horas práctica", "Horas taller/lab.",
)
PERIODOS = {
    "primer semestre": "1S", "segundo semestre": "2S", "anual": "A",
    "indefinida dentro del curso academico": "I", "indefinida": "I",
}
SIN_MATRICULA = "no tiene grupos de matricula con alumnos de este plan"
OTRO_PLAN = "ya esta incluida en otro plan"
CANTIDAD = re.compile(r"[0-9]{1,7}(?:[.,][0-9]{1,6})?")
IDENTIFICACION = re.compile(r"APOLO_(\d{4})-(\d{2}|\d{4})_([A-Z0-9]+)_", re.IGNORECASE)
CENTESIMA = Decimal("0.01")
SAL_APOLO = "personas.ignorar-cotejo-apolo"
AVISO_SIN_MATRICULA = "Apolo indica que no hay matrícula"
AYUDA_GRUPOS = {
    AVISO_SIN_MATRICULA: "Apolo indica que la asignatura carece de alumnado matriculado en este plan. Puedes ignorar su reporte individualmente o aplicar el cambio a las asignaturas de este aviso que coincidan con los filtros.",
    "Asignatura o titulación inactiva": "Este aviso puede ser esperado. Los complementos formativos suelen ser asignaturas de grado en titulaciones de máster. La docencia de esos complementos se registra en la titulación de grado cuando corresponde.",
    "Grupo activo ausente de Apolo": "Podría ser seguro excluir el grupo del cómputo. Contrástalo con la coordinación de la asignatura o con Jefatura de Estudios antes de deshabilitarlo.",
    "Grupo ausente del catálogo": "Apolo lista un grupo que falta en el catálogo de la asignatura. Valora crearlo con el código y el semestre que aparecen en la descarga.",
    "Grupo excluido en el catálogo": "La docencia de los grupos de prácticas se declara junto con la del grupo principal. Si la fila corresponde a otro tipo de grupo, revisa el motivo de su exclusión.",
    "Asignatura ausente del catálogo": "La descarga contiene una asignatura que falta en el catálogo de la titulación. Comprueba su código y si procede incorporarla.",
}


class SelectorCSV(forms.ClearableFileInput):
    allow_multiple_selected = True


class CSVApolo(forms.FileField):
    widget = SelectorCSV(attrs={"accept": ".csv,text/csv"})

    def clean(self, datos, initial=None):
        limpiar = super().clean
        archivos = [limpiar(archivo, initial) for archivo in (datos or [])]
        if not archivos:
            raise ValidationError("Selecciona al menos un CSV de Apolo.")
        if len(archivos) > 20 or sum(archivo.size for archivo in archivos) > 4 * 1024 * 1024:
            raise ValidationError("Selecciona hasta 20 CSV que sumen como máximo 4 MB.")
        return archivos


class CotejoApoloForm(forms.Form):
    archivos = CSVApolo(label="CSV de Apolo")


@dataclass
class GrupoApolo:
    nombre: str
    horas: dict = field(default_factory=dict)


@dataclass
class DatosApolo:
    materias: dict = field(default_factory=dict)
    grupos: dict = field(default_factory=dict)
    avisos: set = field(default_factory=set)


def clave_docente(nombre):
    # Apolo usa «apellidos, nombre». La cuenta local usa «nombre apellidos».
    return tuple(sorted(re.findall(r"[^\W_]+", texto_busqueda(nombre))))


def leer_csv(archivo, curso, departamento, datos):
    identificacion = IDENTIFICACION.search(archivo.name)
    if identificacion:
        inicio, final, codigo = identificacion.groups()
        if int(inicio) != curso or int(final) not in {curso + 1, (curso + 1) % 100}:
            raise ValidationError(f"{archivo.name} corresponde a otro curso académico.")
        if codigo.upper() != departamento:
            raise ValidationError(f"{archivo.name} corresponde a otro departamento.")
    bruto = archivo.read()
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            texto = bruto.decode("cp1252")
        except UnicodeDecodeError as error:
            raise ValidationError(f"No se pudo leer la codificación de {archivo.name}.") from error
    lector = csv.reader(StringIO(texto, newline=""), delimiter=";", strict=True)
    try:
        cabecera = next(lector, ())
        if tuple(texto_busqueda(campo) for campo in cabecera) != tuple(map(texto_busqueda, CABECERA)):
            raise ValueError("la cabecera no coincide con la exportación de profesores por asignatura de Apolo")
        for fila in lector:
            if any(fila):
                incorporar_fila(datos, [campo.strip() for campo in fila])
    except (csv.Error, ValueError) as error:
        raise ValidationError(f"{archivo.name}, línea {lector.line_num}: {error}.") from error


def incorporar_fila(datos, fila):
    if len(fila) == 12 and not any(fila[8:]):
        fila = fila[:8] if any(fila[6:8]) else fila[:6]
    if len(fila) not in {6, 8, 12} or not all(fila[i] for i in (0, 3, 5)):
        raise ValueError("la fila no tiene el formato esperado")
    clave = fila[0], fila[3]
    datos.materias.setdefault(clave, fila[4])
    if len(fila) == 6:
        motivo = texto_busqueda(fila[5])
        if motivo not in {SIN_MATRICULA, OTRO_PLAN}:
            raise ValueError("aviso de Apolo desconocido")
        datos.avisos.add((clave, motivo))
        return
    periodo = PERIODOS.get(texto_busqueda(fila[7]))
    if periodo is None:
        raise ValueError("la duración de la asignatura no está reconocida")
    grupo = datos.grupos.setdefault((*clave, periodo, fila[5]), GrupoApolo(fila[6]))
    if len(fila) == 12:
        docente = clave_docente(fila[8])
        if not docente or any(h and not CANTIDAD.fullmatch(h) for h in fila[9:]):
            raise ValueError("el docente o las horas no son válidos")
        cantidades = tuple(Decimal(h.replace(",", ".")) if h else Decimal(0) for h in fila[9:])
        grupo.horas.setdefault(docente, {})[cantidades] = fila[8]


def asignaturas_sin_matricula(datos):
    return ({clave for clave, motivo in datos.avisos if motivo == SIN_MATRICULA}
            - {clave for clave, motivo in datos.avisos if motivo == OTRO_PLAN}
            - {grupo[:2] for grupo in datos.grupos})


def ignorada_en_cotejo(ficha):
    return ficha.titulacion.ignorada or not ficha.reporte_docencia_habilitado


def cotejar_catalogo(datos, fichas, activos, sin_matricula):
    diferencias = []
    cobertura = {grupo[:2] for grupo in datos.grupos} | sin_matricula
    for clave, grupo in datos.grupos.items():
        ficha = fichas.get(clave[:2])
        if not ficha:
            motivo = "Asignatura ausente del catálogo"
        elif ignorada_en_cotejo(ficha):
            continue
        elif ficha.borrada or ficha.titulacion.borrada:
            motivo = "Asignatura o titulación inactiva"
        elif clave not in activos:
            periodo, codigo = clave[2:]
            excluido = any(isinstance(g, dict) and g.get("codigo_grupo") == codigo and g.get("excluido")
                           for g in ficha.imparticion.get(periodo, []))
            motivo = "Grupo excluido en el catálogo" if excluido else "Grupo ausente del catálogo"
        else:
            continue
        diferencias.append((clave, datos.materias[clave[:2]], grupo.nombre, motivo))
    for clave in activos - datos.grupos.keys():
        if clave[:2] in cobertura:
            nombre = datos.materias[clave[:2]]
            motivo = AVISO_SIN_MATRICULA if clave[:2] in sin_matricula else "Grupo activo ausente de Apolo"
            diferencias.append((clave, nombre, "", motivo))
    return sorted(diferencias), cobertura


def titulaciones_sin_matricula(datos, fichas, sin_matricula):
    catalogo = defaultdict(dict)
    exportadas = defaultdict(set)
    for (plan, asignatura), ficha in fichas.items():
        if not ficha.borrada and not ficha.titulacion.borrada and not ficha.titulacion.ignorada:
            catalogo[plan][asignatura] = ficha
    for plan, asignatura in datos.materias:
        exportadas[plan].add(asignatura)
    for plan, asignaturas in catalogo.items():
        if all((plan, codigo) in sin_matricula for codigo in asignaturas.keys() | exportadas[plan]):
            yield next(iter(asignaturas.values())).titulacion, sorted(ficha.pk for ficha in asignaturas.values())


def horas_locales(curso, activos, comparables, internas):
    aprobaciones = set(SolicitudDocente.objects.filter(
        asignatura__titulacion__curso=curso, vigente=True, estado=SolicitudDocente.Estado.UPM,
    ).values_list("asignatura_id", "beneficiario_id"))
    horas = defaultdict(dict)
    for clase in clases_del_curso(curso):
        for matricula, filas in reparto_por_modalidad(clase):
            ficha = matricula.asignatura
            clave = (ficha.titulacion.codigo, ficha.codigo, matricula.periodo, matricula.codigo)
            if clave not in activos or clave[:2] not in comparables:
                continue
            for docente, comunes, pequenas in filas:
                if clave[:2] in internas and docente.tipo != DocenteCurso.Tipo.INTERNO:
                    continue
                pendiente = docente.tipo in TIPOS_AUTORIZACION and (ficha.pk, docente.pk) not in aprobaciones
                horas[clave].setdefault(clave_docente(str(docente)), {})[docente.pk] = (
                    str(docente), decimal_de_horas(comunes + pequenas).quantize(CENTESIMA), pendiente,
                )
    return horas


def cotejar_horas(datos, comparables, locales, plantilla=None):
    diferencias = []
    for clave in sorted(datos.grupos.keys() | locales.keys()):
        if clave[:2] not in comparables:
            continue
        apolo = datos.grupos[clave].horas if clave in datos.grupos else {}
        local = locales.get(clave, {})
        for docente in sorted(apolo.keys() | local.keys()):
            if plantilla is not None and docente not in plantilla:
                continue
            origen = apolo.get(docente, {})
            destino = local.get(docente, {})
            if len(origen) > 1 or len(destino) > 1 or (plantilla is not None and len(plantilla[docente]) > 1):
                nombres = sorted(set(origen.values()) | {fila[0] for fila in destino.values()})
                diferencias.append((clave, datos.materias[clave[:2]], " / ".join(nombres), None, None, None,
                                    "Revisar correspondencia o registros duplicados"))
                continue
            cantidades, nombre_apolo = next(iter(origen.items()), ((), ""))
            nombre, local_total, pendiente = next(iter(destino.values()), (nombre_apolo, Decimal(0), False))
            apolo_total = sum(cantidades, Decimal(0)).quantize(CENTESIMA)
            diferencia = local_total - apolo_total
            if pendiente:
                motivo = "Autorización pendiente de aprobación UPM"
            elif not diferencia:
                continue
            elif clave not in datos.grupos:
                motivo = "Grupo sin correspondencia en Apolo"
            elif not apolo_total:
                motivo = "Solo en la previsión interna" if plantilla is not None else "Pendiente de subir"
            elif not local_total:
                motivo = "Horas solo en Apolo"
            else:
                motivo = "Horas distintas"
            diferencias.append((clave, datos.materias[clave[:2]], nombre, local_total, apolo_total, diferencia, motivo))
    return diferencias


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def cotejo_apolo(request):
    exigir_admin(request.user)
    curso = exigir_curso_actual(request)
    form = CotejoApoloForm(request.POST, request.FILES) if request.method == "POST" else CotejoApoloForm()
    contexto = {"form": form, "pestana_carga": "apolo"}
    if form.is_valid():
        datos = DatosApolo()
        archivos = form.cleaned_data["archivos"]
        departamento = configuracion_general().codigo_departamento
        try:
            for archivo in archivos:
                leer_csv(archivo, curso.pk, departamento, datos)
        except ValidationError as error:
            form.add_error("archivos", error)
        else:
            fichas = {(f.titulacion.codigo, f.codigo): f for f in Asignatura.objects.filter(
                titulacion__curso=curso,
            ).select_related("titulacion")}
            contexto.update(resultado_cotejo(datos, fichas, curso, departamento, request.user))
            contexto.update(cotejado=True, nombres_archivos=[a.name for a in archivos])
    return render(request, "personas/cotejo_apolo.html", contexto)

def resultado_cotejo(datos, fichas, curso, departamento, actor):
    activos = {(*clave, periodo, codigo) for clave, f in fichas.items()
               if not (f.borrada or f.titulacion.borrada or ignorada_en_cotejo(f))
               for periodo, codigo in claves_grupos_computables(f)}
    sin_matricula = asignaturas_sin_matricula(datos)
    grupos, cobertura = cotejar_catalogo(datos, fichas, activos, sin_matricula)
    comparables, internas = set(), set()
    for clave in cobertura:
        ficha = fichas.get(clave)
        if not ficha or ficha.borrada or ficha.titulacion.borrada or ignorada_en_cotejo(ficha):
            continue
        if not ficha.se_reporta_en_apolo(departamento):
            internas.add(clave)
        elif ficha.responsabilidad != 0:
            comparables.add(clave)
    permite_ignorar = curso.fase_id != FaseCurso.SOLO_LECTURA
    filas_grupos, asignaturas_con_accion = [], set()
    for clave, nombre, grupo, motivo in grupos:
        token = ""
        if permite_ignorar and motivo == AVISO_SIN_MATRICULA and clave[:2] not in asignaturas_con_accion:
            token = firmar_accion(actor, curso, "asignatura", fichas[clave[:2]].pk)
            asignaturas_con_accion.add(clave[:2])
        filas_grupos.append((clave, nombre, grupo, motivo, token))
    planes = [
        (plan, firmar_accion(actor, curso, "titulacion", plan.pk, ids))
        for plan, ids in titulaciones_sin_matricula(datos, fichas, sin_matricula)
    ] if permite_ignorar else []
    nombres_planes = {f.titulacion.codigo: f.titulacion.nombre for f in fichas.values()}
    motivos = sorted({motivo for _, _, _, motivo, _ in filas_grupos})
    locales = horas_locales(curso, activos, comparables | internas, internas)
    horas = cotejar_horas(datos, comparables, locales)
    diferencias_internas = []
    if internas:
        plantilla = defaultdict(set)
        for docente in DocenteCurso.objects.filter(curso=curso, tipo=DocenteCurso.Tipo.INTERNO,
                                                   persona__isnull=False).select_related("persona"):
            plantilla[clave_docente(str(docente))].add(docente.pk)
        diferencias_internas = cotejar_horas(datos, internas, locales, plantilla)
    horas_por_asignatura = []
    for clave, diferencias in groupby(horas, key=lambda fila: fila[0][:2]):
        filas = list(diferencias)
        horas_por_asignatura.append((clave, filas[0][1], filas))
    return {
        "titulaciones": len({k[0] for k in datos.materias}), "materias": len(datos.materias),
        "grupos_apolo": len(datos.grupos), "grupos": filas_grupos, "planes_ignorables": planes,
        "filtro_titulaciones": sorted((codigo, nombres_planes.get(codigo, ""))
                                     for codigo in {clave[0] for clave, *_ in filas_grupos}),
        "filtro_errores": [(motivo, AYUDA_GRUPOS[motivo]) for motivo in motivos],
        "aviso_sin_matricula": AVISO_SIN_MATRICULA,
        "ignorar_en_bloque": bool(asignaturas_con_accion),
        "horas_por_asignatura": horas_por_asignatura, "diferencias_internas": diferencias_internas,
        "asignaturas_internas": len(internas),
        "incluidos_otro_plan": sum(motivo == OTRO_PLAN for _, motivo in datos.avisos),
    }


def firmar_accion(actor, curso, tipo, pk, asignaturas=None):
    return signing.dumps([actor.pk, curso.pk, tipo, pk, asignaturas], salt=SAL_APOLO, compress=True)


def respuesta_ignorar(request, mensaje, *, estado=200, **datos):
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"mensaje": mensaje, **datos}, status=estado)
    messages.add_message(request, messages.SUCCESS if estado == 200 else messages.ERROR, mensaje)
    return redirect("cotejo_apolo")


@never_cache
@login_required
@require_POST
@transaction.atomic
def ignorar_desde_apolo(request):
    exigir_admin(request.user)
    bloquear_responsabilidades()
    curso = bloquear_curso(request)
    actor = actor_vigente(request)
    exigir_admin(actor)
    if curso.fase_id == FaseCurso.SOLO_LECTURA:
        raise PermissionDenied
    tokens = list(dict.fromkeys(request.POST.getlist("accion_apolo")))
    if not tokens:
        return respuesta_ignorar(request, "Selecciona asignaturas sin matrícula para ignorar.", estado=400)
    try:
        acciones = [signing.loads(token, salt=SAL_APOLO, max_age=3600) for token in tokens]
    except signing.BadSignature:
        return respuesta_ignorar(request, "El cotejo ha caducado o no es válido. Carga de nuevo los CSV.", estado=400)
    if any((titular, origen) != (actor.pk, curso.pk) for titular, origen, *_ in acciones):
        raise PermissionDenied
    if all(tipo == "asignatura" for _, _, tipo, _, _ in acciones):
        ids = {pk for _, _, _, pk, _ in acciones}
        fichas = list(Asignatura.objects.filter(pk__in=ids, titulacion__curso=curso, borrada=False,
                                               titulacion__borrada=False, titulacion__ignorada=False)
                      .select_related("titulacion"))
        if len(fichas) != len(ids):
            return respuesta_ignorar(request, "Han cambiado las asignaturas seleccionadas. Coteja otra vez los CSV.", estado=409)
        for ficha in fichas:
            guardar_estado_reporte(ficha, curso, actor, False, origen="cotejo_apolo")
        if len(fichas) == 1:
            ficha = fichas[0]
            return respuesta_ignorar(request, f"Se ha ignorado {ficha.nombre} en el reporte de docencia.",
                                    titulacion=ficha.titulacion.codigo, asignatura=ficha.codigo)
        ignoradas = [{"titulacion": ficha.titulacion.codigo, "asignatura": ficha.codigo} for ficha in fichas]
        return respuesta_ignorar(request, f"Se han ignorado {len(fichas)} asignaturas en el reporte de docencia.",
                                asignaturas_ignoradas=ignoradas)
    if len(acciones) != 1 or acciones[0][2] != "titulacion":
        raise PermissionDenied
    _, _, _, pk, asignaturas = acciones[0]
    plan = get_object_or_404(Titulacion, pk=pk, curso=curso, borrada=False)
    actuales = set(plan.asignatura_set.filter(borrada=False).values_list("pk", flat=True))
    if not actuales or actuales != set(asignaturas):
        return respuesta_ignorar(request, "Han cambiado las asignaturas de la titulación. Coteja otra vez los CSV.", estado=409)
    if not plan.ignorada:
        plan.ignorada = True
        plan.save(update_fields=["ignorada"])
        auditar(actor, actor, "ignorar_titulacion", curso=str(curso), registro=plan.pk, origen="cotejo_apolo")
    return respuesta_ignorar(request, f"Se ha ignorado la titulación {plan.nombre}.", titulacion=plan.codigo)
