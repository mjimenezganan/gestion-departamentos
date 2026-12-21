from collections import defaultdict
from io import BytesIO
from itertools import groupby

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from xlsxwriter import Workbook

from .calculo_docente import TIPOS_AUTORIZACION, clases_del_curso, decimal_de_horas, reparto_por_modalidad
from .carga_docente import seleccionar_prevision
from .configuracion_general import configuracion_general
from .cursos import acceso_carga_docente, exigir_curso_actual
from .estilos_excel import fondo_titulacion
from .listados import texto_busqueda
from .models import SolicitudDocente


COLUMNAS = (
    ("Curso académico", 16), ("C.T.", 10), ("Titulación", 40), ("C.A.", 13), ("Asignatura", 42),
    ("Impartición", 13), ("Grupo de matrícula", 19), ("Docente", 31), ("Modalidad", 25),
    ("Escuela / departamento", 27), ("Horas globales", 15), ("Horas en grupos pequeños", 26), ("Autorización UPM", 35),
)


def datos_informe(request):
    curso = exigir_curso_actual(request)
    if not acceso_carga_docente(request.user, curso):
        raise PermissionDenied
    clases = list(clases_del_curso(curso))
    seleccion = seleccionar_prevision(request, curso, clases, solo_habilitadas=True)
    repartos = {
        (matricula.asignatura_id, matricula.periodo, matricula.codigo): horas
        for clase in clases for matricula, horas in reparto_por_modalidad(clase)
    }
    estados = dict(SolicitudDocente.Estado.choices)
    autorizaciones = {
        (asignatura, docente): estados[estado]
        for asignatura, docente, estado in SolicitudDocente.objects.filter(
            asignatura_id__in=[fila.ficha.pk for fila in seleccion["filas"]], vigente=True,
        ).values_list("asignatura_id", "beneficiario_id", "estado")
    }
    departamento = configuracion_general().codigo_departamento
    planes = defaultdict(list)
    for fila in seleccion["filas"]:
        ficha = fila.ficha
        if not ficha.se_reporta_en_apolo(departamento):
            continue
        grupos = []
        for periodo, codigo in fila.grupos:
            horas = sorted(repartos.get((ficha.pk, periodo, codigo), ()),
                           key=lambda registro: (texto_busqueda(str(registro[0])), registro[0].pk))
            docentes = [
                (docente, decimal_de_horas(comunes), decimal_de_horas(pequenas),
                 autorizaciones.get((ficha.pk, docente.pk), "Sin autorización registrada")
                 if docente.tipo in TIPOS_AUTORIZACION else "")
                for docente, comunes, pequenas in horas
            ]
            grupos.append((periodo, codigo, docentes))
        planes[ficha.titulacion].append((ficha, grupos))
    for asignaturas in planes.values():
        asignaturas.sort(key=lambda ficha: (texto_busqueda(ficha[0].nombre), ficha[0].codigo))
    return curso, sorted(planes.items(), key=lambda plan: (texto_busqueda(plan[0].nombre), plan[0].codigo))


@never_cache
@login_required
@require_safe
def informe_docencia(request):
    curso, planes = datos_informe(request)
    return render(request, "personas/informe_docencia.html", {"curso": curso, "planes": planes})


def filas_excel(curso, planes):
    for plan, asignaturas in planes:
        for ficha, grupos in asignaturas:
            identificacion = (str(curso), plan.codigo, plan.nombre, ficha.codigo, ficha.nombre)
            for periodo, codigo, docentes in grupos or [(None, None, ())]:
                if not docentes:
                    yield (*identificacion, periodo, codigo, None, None, None, None, None, None)
                for docente, comunes, pequenas, estado in docentes:
                    adscripcion = " · ".join(filter(None, (docente.escuela_id, docente.departamento_upm_id or docente.departamento)))
                    yield (*identificacion, periodo, codigo, str(docente), docente.get_tipo_display(),
                           adscripcion, comunes, pequenas, estado)


@never_cache
@login_required
@require_safe
def exportar_docencia(request):
    curso, planes = datos_informe(request)
    salida = BytesIO()
    with Workbook(salida, {"strings_to_formulas": False, "strings_to_urls": False}) as libro:
        hoja = libro.add_worksheet("Docencia por grupo")
        cabecera = libro.add_format({"bg_color": "#153455", "font_color": "#FFFFFF", "bold": True})
        bandas = [
            (libro.add_format({"bg_color": color}), libro.add_format({"bg_color": color, "num_format": "0.00####"}))
            for color in ("#FFFFFF", "#F2F2F2")
        ]
        fondos = {nombre: libro.add_format({"bg_color": fondo_titulacion(nombre)})
                  for nombre in dict.fromkeys(plan.nombre for plan, _ in planes) if nombre}
        hoja.freeze_panes(1, 0)
        for columna, (titulo, ancho) in enumerate(COLUMNAS):
            hoja.set_column(columna, columna, ancho)
            hoja.write_string(0, columna, titulo, cabecera)
        ultima = 0
        asignaturas = groupby(filas_excel(curso, planes), key=lambda fila: (fila[1], fila[3]))
        for indice, (_, filas) in enumerate(asignaturas):
            normal, horas = bandas[indice % len(bandas)]
            for fila in filas:
                ultima += 1
                formatos = {2: fondos.get(fila[2], normal), 10: horas, 11: horas}
                for columna, valor in enumerate(fila):
                    hoja.write(ultima, columna, valor, formatos.get(columna, normal))
        hoja.autofilter(0, 0, ultima, len(COLUMNAS) - 1)
    salida.seek(0)
    return FileResponse(salida, as_attachment=True, filename=f"docencia-apolo-{curso.pk}-{curso.pk + 1}.xlsx",
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
