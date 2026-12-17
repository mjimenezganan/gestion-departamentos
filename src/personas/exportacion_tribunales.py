from io import BytesIO

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from xlsxwriter import Workbook
from xlsxwriter.utility import cell_autofit_width

from .cambios_tribunal import ETIQUETAS
from .comparacion_tribunales import ComparacionTribunales
from .cursos import acceso_tribunales, exigir_curso_actual, registros_tribunales, tribunales_del_curso, tribunales_visibles
from .estilos_excel import fondo_titulacion
from .listados import texto_busqueda
from .models import Asignatura, Titulacion


COLUMNAS = (
    ("C.T.", None), ("Titulación", 44), ("C.A.", None), ("Asignatura", 49),
    ("Impartición", None), ("Idioma", None), ("ECTS", None), ("Curso", None), ("Curso académico", None),
    *((etiqueta, 30) for etiqueta in ETIQUETAS.values()),
)


def filas_tribunales(curso, registros):
    titulos = {plan.codigo: plan for plan in Titulacion.objects.filter(curso=curso)}
    fichas = {}
    sin_vincular = {tribunal.codigo for tribunal in registros if not tribunal.ficha_asignatura_id}
    if sin_vincular:
        fichas = {(ficha.titulacion.codigo, ficha.codigo): ficha for ficha in Asignatura.objects.filter(
            titulacion__curso=curso, codigo__in=sin_vincular,
        ).select_related("titulacion")}
    for tribunal in registros:
        ficha = tribunal.ficha_asignatura or fichas.get((tribunal.titulacion, tribunal.codigo))
        plan = ficha.titulacion if ficha else titulos.get(tribunal.titulacion)
        yield tribunal, (
            plan.codigo if plan else tribunal.titulacion, plan.nombre if plan else None,
            ficha.codigo if ficha else tribunal.codigo, ficha.nombre if ficha else tribunal.asignatura,
            ", ".join(ficha.periodos) if ficha else None, ficha.idiomas if ficha else None,
            ficha.ects if ficha else None, ficha.curso_plan if ficha else None, str(curso),
        )


@never_cache
@login_required
@require_safe
def exportar_tribunales(request):
    curso = exigir_curso_actual(request)
    actor = request.user
    if not acceso_tribunales(actor, curso):
        raise PermissionDenied
    base = tribunales_visibles(actor, tribunales_del_curso(curso))
    registros = registros_tribunales(curso, actor, base)
    comparacion = ComparacionTribunales(curso, actor)
    filas = sorted(filas_tribunales(curso, registros),
                   key=lambda fila: (texto_busqueda(fila[1][1]) if fila[1][1] else "\uffff",
                                     texto_busqueda(fila[1][3]), fila[1][0], fila[1][2]))
    salida = BytesIO()
    with Workbook(salida, {"strings_to_formulas": False, "strings_to_urls": False}) as libro:
        hoja = libro.add_worksheet("Coordinadores y Tribunales")
        cabecera = libro.add_format({"bg_color": "#153455", "font_color": "#FFFFFF", "bold": True, "valign": "vcenter"})
        cambio = libro.add_format({"bg_color": "#FFECD7", "font_color": "#713708"})
        ects = libro.add_format({"num_format": "0.00"})
        fondos = {nombre: libro.add_format({"bg_color": fondo_titulacion(nombre)})
                  for nombre in dict.fromkeys(valores[1] for _, valores in filas) if nombre}
        hoja.set_row(0, 23)
        hoja.freeze_panes(1, 0)
        for columna, (titulo, ancho) in enumerate(COLUMNAS):
            if ancho is None:
                ancho_cabecera = cell_autofit_width(titulo) + 22  # Espacio para el filtro.
                ancho_datos = max((cell_autofit_width(str(valores[columna])) for _, valores in filas
                                  if valores[columna] is not None), default=0)
                hoja.set_column_pixels(columna, columna, max(ancho_cabecera, ancho_datos))
            else:
                hoja.set_column(columna, columna, ancho)
            hoja.write_string(0, columna, titulo, cabecera)
        for fila, (tribunal, valores) in enumerate(filas, start=1):
            puestos, _ = comparacion.puestos(tribunal)
            con_cambios = any(puesto.cambiado for puesto in puestos)
            formatos = {1: fondos.get(valores[1]), 3: cambio if con_cambios else None, 6: ects}
            for columna, valor in enumerate(valores):
                hoja.write(fila, columna, valor, formatos.get(columna))
            for columna, puesto in enumerate(puestos, start=len(valores)):
                hoja.write(fila, columna, str(puesto.actual) if puesto.actual else None, cambio if puesto.cambiado else None)
        hoja.autofilter(0, 0, len(filas), len(COLUMNAS) - 1)
    salida.seek(0)
    return FileResponse(salida, as_attachment=True, filename=f"coordinadores-tribunales-{curso.pk}-{curso.pk + 1}.xlsx",
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
