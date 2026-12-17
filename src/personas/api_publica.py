"""API de solo lectura para los datos publicados de un curso."""

import json
import re
from collections import defaultdict
from functools import wraps
from pathlib import Path
from urllib.parse import quote

from django.http import FileResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .configuracion_general import configuracion_general
from .cursos import asignaturas_activas
from .grupos_matricula import claves_grupos_computables
from .models import Curso, DocenteCurso, FusionDeClase, HorasDeClase, MatriculaEnClase, Persona, Tutoria

CONTRATO = Path(__file__).with_name("api_publica.openapi.json")


class ErrorAPI(Exception):
    def __init__(self, codigo, mensaje, estado=404):
        super().__init__(mensaje)
        self.codigo = codigo
        self.estado = estado


def codigo_curso(inicio):
    return f"{inicio:04d}{(inicio + 1) % 100:02d}"


def seleccionar_curso(request):
    valores = request.GET.getlist("curso")
    inicio = None
    if valores:
        valor = valores[0]
        if (len(valores) != 1 or not re.fullmatch(r"[0-9]{6}", valor)
                or not 1 <= int(valor[:4]) <= 9998 or codigo_curso(int(valor[:4])) != valor):
            raise ErrorAPI("curso_invalido", "Usa un curso en formato AAAABB, por ejemplo 202627.", 400)
        inicio = int(valor[:4])
    cursos = Curso.objects.select_related("fase").order_by("-inicio")
    ultimo = cursos.filter(fase__publicar_api=True).first()
    if inicio is None:
        if ultimo is None:
            raise ErrorAPI("curso_no_publicado", "Aún no hay ningún curso publicado.")
        return ultimo, True
    curso = ultimo if ultimo and inicio == ultimo.pk else cursos.filter(pk=inicio).first()
    if curso is None:
        raise ErrorAPI("curso_no_encontrado", "El curso solicitado no existe.")
    if not curso.fase.publicar_api:
        raise ErrorAPI("curso_no_publicado", "El curso solicitado no está publicado en la API.")
    return curso, bool(ultimo and curso.pk == ultimo.pk)


def consulta(vista):
    @never_cache
    @require_GET
    @wraps(vista)
    def responder(request, **identificadores):
        try:
            curso, ultimo = seleccionar_curso(request)
            datos = vista(request, curso, ultimo, **identificadores)
            respuesta = JsonResponse({"curso": codigo_curso(curso.pk), **datos})
        except ErrorAPI as error:
            respuesta = JsonResponse({"error": error.codigo, "mensaje": str(error)}, status=error.estado)
        respuesta["Access-Control-Allow-Origin"] = "*"
        return respuesta
    return responder


def profesorado(curso, ultimo):
    filas = DocenteCurso.objects.filter(
        curso=curso, tipo=DocenteCurso.Tipo.INTERNO, activo=True,
        persona__colectivo=Persona.Colectivo.PROFESORADO, persona__email__iendswith="@upm.es",
    ).select_related("persona").order_by("persona__last_name", "persona__first_name", "persona__email")
    if ultimo:
        filas = filas.filter(persona__is_active=True)
    return {fila.persona.email.split("@", 1)[0].lower(): fila.persona for fila in filas}


def catalogo(curso, titulacion=None):
    departamento = configuracion_general().codigo_departamento
    fichas = (asignaturas_activas(curso).filter(reporte_docencia_habilitado=True)
              .select_related("titulacion").order_by("titulacion__nombre", "titulacion__codigo", "nombre", "codigo"))
    if titulacion is not None:
        fichas = fichas.filter(titulacion__codigo=titulacion)
    return {
        f"{quote(ficha.titulacion.codigo, safe='')}:{quote(ficha.codigo, safe='')}": ficha
        for ficha in fichas if departamento in ficha.departamentos_implicados
        or (ficha.coordinada and not ficha.departamentos_implicados)
    }


def buscar(registros, clave):
    try:
        return registros[clave]
    except KeyError:
        raise ErrorAPI("recurso_no_encontrado", "El recurso solicitado no existe o no está publicado.") from None


def dato_profesor(identificador, persona):
    return {"id": identificador, "nombre": persona.first_name, "apellidos": persona.last_name}


def dato_titulacion(plan):
    return {"id": plan.codigo, "nombre": plan.nombre, "acronimo": plan.acronimo}


def dato_asignatura(identificador, ficha):
    return {
        "id": identificador, "codigo": ficha.codigo, "nombre": ficha.nombre,
        "titulacion": dato_titulacion(ficha.titulacion), "ects": float(ficha.ects) if ficha.ects is not None else None,
        "curso_plan": ficha.curso_plan, "imparticion": ficha.periodos, "idiomas": ficha.idiomas,
        "tipo": ficha.tipo_asignatura,
    }


def docencia_por_asignatura(curso, fichas, personas):
    por_clase = defaultdict(set)
    horas = HorasDeClase.objects.filter(
        clase__curso=curso, docente__curso=curso, docente__tipo=DocenteCurso.Tipo.INTERNO, docente__activo=True,
        docente__persona_id__in=[persona.pk for persona in personas],
    ).order_by()
    for clase, persona in horas.values_list("clase_id", "docente__persona_id").distinct():
        por_clase[clase].add(persona)
    for origen, destino in FusionDeClase.objects.filter(
        origen__curso=curso, destino__curso=curso,
    ).values_list("origen_id", "destino_id"):
        por_clase[origen].update(por_clase[destino])

    resultado = defaultdict(set)
    grupos = {ficha.pk: set(claves_grupos_computables(ficha)) for ficha in fichas}
    matriculas = MatriculaEnClase.objects.filter(clase__curso=curso, asignatura_id__in=grupos)
    for asignatura, clase, periodo, codigo in matriculas.values_list("asignatura_id", "clase_id", "periodo", "codigo"):
        if (periodo, codigo) in grupos[asignatura]:
            resultado[asignatura].update(por_clase[clase])
    return resultado


@consulta
def profesores(request, curso, ultimo, id_profesor=None):
    personas = profesorado(curso, ultimo)
    if id_profesor is None:
        return {"profesores": [dato_profesor(clave, persona) for clave, persona in personas.items()]}
    clave = id_profesor.lower()
    persona = buscar(personas, clave)
    ficha = dato_profesor(clave, persona)
    horarios = Tutoria.objects.filter(curso=curso, persona=persona)
    ficha["tutorias"] = [
        {"dia": tramo.dia, "inicio": tramo.inicio.strftime("%H:%M"), "fin": tramo.fin.strftime("%H:%M")}
        for tramo in horarios
    ]
    return {"profesor": ficha}


@consulta
def asignaturas_de_profesor(request, curso, ultimo, id_profesor):
    persona = buscar(profesorado(curso, ultimo), id_profesor.lower())
    fichas = catalogo(curso, request.GET.get("titulacion"))
    docentes = docencia_por_asignatura(curso, fichas.values(), [persona])
    return {"asignaturas": [dato_asignatura(clave, ficha) for clave, ficha in fichas.items()
                            if persona.pk in docentes[ficha.pk]]}


@consulta
def asignaturas(request, curso, ultimo, id_asignatura=None):
    fichas = catalogo(curso, request.GET.get("titulacion") if id_asignatura is None else None)
    if id_asignatura is None:
        return {"asignaturas": [dato_asignatura(clave, ficha) for clave, ficha in fichas.items()]}
    return {"asignatura": dato_asignatura(id_asignatura, buscar(fichas, id_asignatura))}


@consulta
def titulaciones(request, curso, ultimo, id_titulacion=None):
    fichas = catalogo(curso, id_titulacion)
    planes = {}
    for clave, ficha in fichas.items():
        plan = planes.setdefault(ficha.titulacion.codigo, dato_titulacion(ficha.titulacion))
        plan.setdefault("asignaturas", []).append(dato_asignatura(clave, ficha))
    if id_titulacion is None:
        return {"titulaciones": list(planes.values())}
    return {"titulacion": buscar(planes, id_titulacion)}


@consulta
def asignaturas_de_titulacion(request, curso, ultimo, id_titulacion):
    fichas = catalogo(curso, id_titulacion)
    if not fichas:
        raise ErrorAPI("recurso_no_encontrado", "La titulación solicitada no existe o no está publicada.")
    return {"asignaturas": [dato_asignatura(clave, ficha) for clave, ficha in fichas.items()]}


def listar_docentes(curso, ultimo, fichas):
    personas = profesorado(curso, ultimo)
    por_asignatura = docencia_por_asignatura(curso, fichas, personas.values())
    ids = set().union(*por_asignatura.values())
    return {"profesores": [dato_profesor(clave, persona) for clave, persona in personas.items() if persona.pk in ids]}


@consulta
def profesores_de_asignatura(request, curso, ultimo, id_asignatura):
    ficha = buscar(catalogo(curso), id_asignatura)
    return listar_docentes(curso, ultimo, [ficha])


@consulta
def profesores_de_titulacion(request, curso, ultimo, id_titulacion=None):
    fichas = catalogo(curso, id_titulacion if id_titulacion is not None else request.GET.get("titulacion"))
    if id_titulacion is not None and not fichas:
        raise ErrorAPI("recurso_no_encontrado", "La titulación solicitada no existe o no está publicada.")
    return listar_docentes(curso, ultimo, fichas.values())


@require_GET
def indice(request):
    rutas = ("documentacion", "openapi", "profesores", "asignaturas", "titulaciones")
    respuesta = JsonResponse({ruta: reverse(f"api_{ruta}") for ruta in rutas})
    respuesta["Access-Control-Allow-Origin"] = "*"
    return respuesta


@require_GET
def openapi(request):
    respuesta = FileResponse(CONTRATO.open("rb"), content_type="application/json")
    respuesta["Access-Control-Allow-Origin"] = "*"
    return respuesta


@require_GET
def documentacion(request):
    contrato = json.loads(CONTRATO.read_text(encoding="utf-8"))
    componentes = contrato["components"]
    grupos = {}
    for ruta, metodos in contrato["paths"].items():
        operacion = metodos["get"]
        parametros = [componentes["parameters"][item["$ref"].split("/")[-1]] for item in operacion.get("parameters", ())]
        respuestas = []
        for codigo, item in operacion["responses"].items():
            respuesta = componentes["responses"][item["$ref"].split("/")[-1]]
            ejemplo = respuesta["content"]["application/json"].get("example")
            respuestas.append((codigo, respuesta["description"], json.dumps(ejemplo, ensure_ascii=False, indent=2)
                               if ejemplo is not None else None))
        grupos.setdefault(ruta.split("/")[1].capitalize() or "General", []).append(
            {**operacion, "ruta": ruta, "parametros": parametros, "respuestas": respuestas},
        )
    return render(request, "personas/documentacion_api.html", {"api": contrato["info"], "grupos": grupos})
