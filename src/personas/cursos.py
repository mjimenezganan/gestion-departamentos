from urllib.parse import urlsplit

from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import Resolver404, get_script_prefix, resolve, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .cambios_tribunal import PAPELES, registrar_cambio, titulares
from .models import (Asignatura, Auditoria, CambioTribunal, CargoAnual, Curso, DocenteCurso, FaseCurso, FusionDeClase,
                     GrupoClase, MiembroComision, Persona, SolicitudDocente, Titulacion, TipoAsignatura, Tribunal, Tutoria)


CAMPOS_TITULACION = ("codigo", "acronimo", "nombre", "ignorada")
CAMPOS_ASIGNATURA = (
    "codigo", "nombre", "curso_plan", "tipo_asignatura", "nombre_tipo_api", "departamento_responsable",
    "departamentos_participantes", "idiomas", "imparticion", "ects", "responsabilidad", "responsabilidades_externas", "coordinada",
    "reporte_docencia_habilitado",
)


def acceso_tribunales(actor, curso):
    return actor.administra or (
        actor.is_active and actor.colectivo == Persona.Colectivo.PROFESORADO
        and curso.fase.ver_tribunales
    )


def acceso_catalogo(actor, curso):
    return actor.administra or (actor.is_active and curso.fase.ver_asignaturas)


def acceso_tft(actor, curso):
    return actor.administra or (actor.is_active and actor.colectivo == "pdi" and curso.fase.ver_tft)


def acceso_carga_docente(actor, curso):
    return actor.administra or (
        actor.is_active and actor.colectivo == Persona.Colectivo.PROFESORADO
        and (curso.fase.ver_asignaturas or curso.fase.periodos_editables_docencia(actor))
    )


def resolver_destino_local(request):
    destino = request.POST.get("volver", "")
    prefijo = get_script_prefix()
    if not destino.startswith(prefijo) or not url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return None
    direccion = urlsplit(destino)
    try:
        return destino, direccion, resolve("/" + direccion.path[len(prefijo):])
    except Resolver404:
        return None


def volver_a_herramienta(request, curso, actor):
    vuelta = resolver_destino_local(request)
    if not vuelta:
        return reverse("inicio")
    destino, direccion, origen = vuelta
    if origen.url_name == "trabajos" and not acceso_tft(actor, curso):
        return reverse("inicio")
    if origen.route.startswith("tribunales/") and not acceso_tribunales(actor, curso):
        return reverse("inicio")
    if origen.route.startswith("catalogo-docente/") and not acceso_catalogo(actor, curso):
        return reverse("inicio")
    if origen.route.startswith("colaboraciones-y-venias/") and not curso.fase.periodos_autorizaciones(actor):
        return reverse("inicio")
    if origen.route.lstrip("^").startswith(("carga-docente/", "tribunales/docentes/")) and not acceso_carga_docente(actor, curso):
        return reverse("inicio")
    if origen.url_name == "importar_catalogo" and curso.fase.permite_importar_asignaturas(actor):
        return destino
    if origen.url_name == "trasladar_valores_catalogo" and curso.fase.editar_asignaturas:
        return destino
    listados = {
        "editar_catalogo_docente": ("catalogo_docente_tipo", ("tipo",)),
        "alta_catalogo_docente": ("catalogo_docente_tipo", ("tipo",)),
        "importar_catalogo": ("catalogo_docente", ()),
        "trasladar_valores_catalogo": ("catalogo_docente", ()),
        "editar_tutorias": ("tutorias", ()),
        "editar_tribunal": ("tribunales", ()),
        "designar_tribunal": ("tribunales", ()),
        "historial_tribunal": ("tribunales", ()),
        "nuevo_tribunal": ("tribunales", ()),
        "copiar_tribunales": ("tribunales", ()),
        "importar_responsables": ("no_coordinadas", ()),
        "editar_docente_adicional": ("docentes_adicionales", ("grupo",)),
        "editar_colaboracion": ("colaboraciones", ()),
        "nueva_colaboracion": ("colaboraciones", ()),
        "autorizaciones_asignatura": ("colaboraciones", ()),
        "importar_reportes": ("carga_docente", ()),
        "carga_asignatura": ("carga_docente", ()),
        "carga_grupo": ("carga_docente", ()),
        "editar_comision": ("comision", ()),
        "cambiar_fase": ("inicio", ()),
    }
    if origen.url_name in listados:
        listado, argumentos = listados[origen.url_name]
        ruta = reverse(listado, kwargs={clave: origen.kwargs[clave] for clave in argumentos})
        return f"{ruta}?{direccion.query}" if direccion.query else ruta
    return destino


def volver_tras_modo_profesor(request, curso, actor):
    vuelta = resolver_destino_local(request)
    if not vuelta:
        return reverse("inicio")
    destino, direccion, origen = vuelta
    ruta = origen.route.lstrip("^")
    vista = origen.url_name
    pk = origen.kwargs.get("pk")

    def ir(nombre):
        enlace = reverse(nombre)
        return f"{enlace}?{direccion.query}" if direccion.query else enlace

    if vista in {"inicio", "mi_ficha", "enviar_incidencia"}:
        return destino
    if ruta.startswith(("personas/", "responsabilidades/")):
        return destino if actor.administra else reverse("mi_ficha")
    if ruta.startswith("administracion/"):
        return destino if actor.administra else reverse("inicio")
    if curso is None:
        return reverse("inicio")
    if vista == "panel_docente":
        return destino if actor.administra else reverse("inicio")
    if vista == "trabajos":
        return reverse("trabajos") if acceso_tft(actor, curso) else reverse("inicio")
    if ruta.startswith("tutorias/"):
        return destino if pk is None or actor.administra else ir("tutorias")
    if ruta.startswith(("carga-docente/", "tribunales/docentes/")):
        if not acceso_carga_docente(actor, curso):
            return reverse("inicio")
        if vista in {"carga_asignatura", "carga_grupo"} and not asignaturas_de_carga(curso, actor).filter(pk=pk).exists():
            return ir("carga_docente")
        if vista in {"cotejo_apolo", "importar_reportes"} and not actor.administra:
            return ir("carga_docente")
        if vista == "editar_docente_adicional" and not actor.administra:
            return reverse("docentes_adicionales", args=["externos"])
        return destino
    if ruta.startswith("catalogo-docente/"):
        if not acceso_catalogo(actor, curso):
            return reverse("inicio")
        if vista in {"alta_catalogo_docente", "importar_catalogo", "trasladar_valores_catalogo"} and not actor.administra:
            return ir("catalogo_docente")
        if vista == "editar_catalogo_docente" and not actor.administra:
            fichas = (asignaturas_activas(curso) if origen.kwargs["tipo"] == "asignaturas" else
                      Titulacion.objects.filter(curso=curso, ignorada=False, borrada=False))
            if not fichas.filter(pk=pk).exists():
                return reverse("catalogo_docente_tipo", args=[origen.kwargs["tipo"]])
        return destino
    if ruta.startswith("tribunales/"):
        if not acceso_tribunales(actor, curso):
            return reverse("inicio")
        if not actor.administra:
            if vista in {"historial_tribunal", "editar_tribunal"}:
                visibles = tribunales_visibles(actor, tribunales_del_curso(curso))
                if not visibles.filter(pk=pk).exists():
                    return ir("tribunales")
                if vista == "editar_tribunal" and not curso.fase.proponer_tribunales:
                    return reverse("historial_tribunal", args=[pk])
            elif vista not in {"tribunales", "no_coordinadas", "comision", "editar_comision"}:
                return ir("tribunales")
        return destino
    if ruta.startswith("colaboraciones-y-venias/"):
        periodos = curso.fase.periodos_autorizaciones(actor)
        if not periodos:
            return reverse("inicio")
        if (vista == "tramitar_colaboraciones" and not actor.administra
                or vista == "nueva_colaboracion" and not curso.fase.periodos_autorizaciones(actor, editar=True)):
            return ir("colaboraciones")
        if pk is not None:
            ficha = Asignatura.objects.filter(titulacion__curso=curso, pk=pk).first()
            if (not ficha or not set(ficha.periodos).intersection(periodos)
                    or not (asignaturas_de_carga(curso, actor).filter(pk=pk).exists()
                            or SolicitudDocente.objects.filter(asignatura=ficha, vigente=True).exists())):
                return ir("colaboraciones")
        return destino
    return reverse("inicio")


def tribunales_del_curso(curso):
    return Tribunal.objects.filter(curso=curso).filter(
        Q(ficha_asignatura__isnull=True) | Q(ficha_asignatura__in=asignaturas_coordinadas(curso)),
    )


def incluir_tribunales_sin_designar(curso, registros):
    vinculadas = {registro.ficha_asignatura_id for registro in registros}
    anteriores = {(registro.titulacion, registro.codigo) for registro in registros if not registro.ficha_asignatura_id}
    for ficha in asignaturas_coordinadas(curso).exclude(pk__in=vinculadas).select_related("titulacion"):
        if (ficha.titulacion.codigo, ficha.codigo) not in anteriores:
            registros.append(Tribunal(ficha_asignatura=ficha, asignatura=ficha.nombre, codigo=ficha.codigo,
                                      titulacion=ficha.titulacion.codigo))


def registros_tribunales(curso, actor, base):
    registros = list(base.select_related("ficha_asignatura__titulacion", *PAPELES, *(f"{p}__persona" for p in PAPELES)))
    if actor.administra:
        incluir_tribunales_sin_designar(curso, registros)
    return registros


def tribunal_incompleto(tribunal):
    return any(getattr(tribunal, f"{papel}_id") is None for papel in PAPELES)


def tribunales_visibles(actor, registros):
    if actor.administra:
        return registros
    miembro = Q(**{f"{papel}__persona_id": actor.pk for papel in PAPELES}, _connector=Q.OR)
    return registros.filter(miembro)


def tribunales_proponibles(actor, curso, registros):
    if not acceso_tribunales(actor, curso) or not curso.fase.proponer_tribunales:
        return registros.none()
    return tribunales_visibles(actor, registros)


def seccion_menu(request):
    ruta = request.path_info.strip("/").split("/", 1)[0]
    if ruta in {"personas", "mi-ficha", "profesorado", "responsabilidades", "tutorias"}:
        return "personal"
    if ruta in {"panel-docente", "tfts-y-tesis", "catalogo-docente", "tribunales", "carga-docente", "colaboraciones-y-venias"}:
        return "docencia"
    if ruta == "administracion":
        return "administracion"
    return "inicio" if not ruta else ""


def contexto_cursos(request):
    if not request.user.is_authenticated:
        return {}
    curso = curso_actual(request)
    actor = request.user
    fases = list(FaseCurso.objects.all()) if curso and actor.administra else []
    proximas = []
    if fases and actor.cambia_fases:
        indice = next(i for i, fase in enumerate(fases) if fase.pk == curso.fase_id)
        proximas = [fase.pk for i, fase in enumerate(fases) if abs(i - indice) == 1]
    return {"seccion": seccion_menu(request), "curso_actual": curso, "cursos_disponibles": Curso.objects.all(),
            "mostrar_tft": bool(curso and acceso_tft(actor, curso)),
            "mostrar_catalogo": bool(curso and acceso_catalogo(actor, curso)),
            "mostrar_tutorias": bool(curso and (actor.administra or actor.colectivo == Persona.Colectivo.PROFESORADO)),
            "editar_tutorias": bool(curso and curso.fase.permite_editar_tutorias(actor)),
            "mostrar_tribunales": bool(curso and acceso_tribunales(actor, curso)),
            "mostrar_autorizaciones": bool(curso and curso.fase.periodos_autorizaciones(actor)),
            "mostrar_carga_docente": bool(curso and acceso_carga_docente(actor, curso)),
            "fases_curso": fases, "fases_accesibles": proximas}


def curso_actual(request):
    if not hasattr(request, "curso_actual"):
        fecha = timezone.localdate()
        inicio_actual = fecha.year if fecha.month >= 9 else fecha.year - 1
        inicio = request.session.get("curso", inicio_actual)
        cursos = Curso.objects.select_related("fase")
        request.curso_actual = cursos.filter(pk=inicio).first() or cursos.first()
        if request.method == "GET":
            if request.curso_actual and request.session.get("curso") != request.curso_actual.pk:
                request.session["curso"] = request.curso_actual.pk
            elif request.curso_actual is None:
                request.session.pop("curso", None)
    return request.curso_actual


def exigir_curso_actual(request):
    curso = curso_actual(request)
    if curso is None:
        raise Http404("No hay ningún curso académico disponible.")
    if request.method == "POST" and request.session.get("curso", curso.pk) != curso.pk:
        raise Http404("El curso seleccionado ya no existe.")
    return curso


def bloquear_curso(request):
    return get_object_or_404(Curso.objects.select_for_update(), pk=exigir_curso_actual(request).pk)


def borrar_datos_curso(curso):
    FusionDeClase.objects.filter(origen__curso=curso).delete()
    GrupoClase.objects.filter(curso=curso).delete()
    cambios = CambioTribunal.objects.filter(tribunal__curso=curso)
    # Las resoluciones antiguas solo guardaban el identificador de la propuesta.
    resoluciones = Auditoria.objects.filter(
        accion="resolver_cambio_tribunal", detalle__propuesta__in=list(cambios.values_list("pk", flat=True)),
    )
    resoluciones.delete()
    Auditoria.objects.filter(detalle__curso=str(curso)).delete()
    cambios.delete()
    MiembroComision.objects.filter(curso=curso).delete()
    Tribunal.objects.filter(curso=curso).delete()
    SolicitudDocente.objects.filter(asignatura__titulacion__curso=curso).delete()
    Tutoria.objects.filter(curso=curso).delete()
    CargoAnual.objects.filter(curso=curso).delete()
    DocenteCurso.objects.filter(curso=curso).delete()
    Asignatura.objects.filter(titulacion__curso=curso).delete()
    Titulacion.objects.filter(curso=curso).delete()
    curso.delete()


def registrar_docente(curso, persona):
    if persona.colectivo == Persona.Colectivo.PROFESORADO:
        DocenteCurso.objects.get_or_create(curso=curso, persona=persona, defaults={
            "nombre": persona.get_full_name(), "tipo": DocenteCurso.Tipo.INTERNO,
        })


def preparar_curso(curso):
    anterior = Curso.objects.select_for_update().filter(pk=curso.inicio - 1).first()
    if anterior:
        DocenteCurso.objects.bulk_create([
            DocenteCurso(curso=curso, tipo=externo.tipo, nombre=externo.nombre,
                         departamento=externo.departamento, escuela_id=externo.escuela_id,
                         departamento_upm_id=externo.departamento_upm_id)
            for externo in DocenteCurso.objects.filter(curso=anterior, tipo=DocenteCurso.Tipo.EXTERNO, activo=True)
        ])
    for persona in Persona.objects.filter(is_active=True, colectivo=Persona.Colectivo.PROFESORADO):
        registrar_docente(curso, persona)


def preparar_tribunales(curso, actor):
    if curso.tribunales_preparados or not curso.fase.permite_copiar_tribunales(actor):
        return 0
    if not Titulacion.objects.filter(curso=curso, borrada=False).exists():
        return 0
    anterior = Curso.objects.filter(pk=curso.inicio - 1).first()
    copiados = copiar_tribunales(curso, anterior, actor)[0] if anterior else 0
    curso.tribunales_preparados = True
    curso.save(update_fields=["tribunales_preparados"])
    return copiados


def asignaturas_activas(curso):
    return Asignatura.objects.filter(titulacion__curso=curso, titulacion__ignorada=False, titulacion__borrada=False,
                                     borrada=False)


def asignaturas_coordinadas(curso):
    return asignaturas_activas(curso).filter(coordinada=True)


def asignaturas_de_carga(curso, actor):
    fichas = asignaturas_activas(curso)
    if not actor.administra:
        fichas = fichas.filter(
            Q(coordinada=True, tribunal__curso=curso, tribunal__coordinador__persona=actor,
              tribunal__coordinador__activo=True)
            | Q(coordinada=False, responsabilidad__gt=0, ects__gt=0, coordinador_prevision__curso=curso,
                coordinador_prevision__persona=actor, coordinador_prevision__activo=True,
                coordinador_prevision__tipo=DocenteCurso.Tipo.INTERNO)
        )
    return fichas.select_related("titulacion", "tribunal__coordinador__persona", "coordinador_prevision__persona")


def datos_catalogo(curso):
    titulos = Titulacion.objects.filter(curso=curso, borrada=False).values("pk", *CAMPOS_TITULACION)
    asignaturas = {}
    for materia in Asignatura.objects.filter(titulacion__curso=curso, borrada=False).values("titulacion_id", *CAMPOS_ASIGNATURA):
        asignaturas.setdefault(materia.pop("titulacion_id"), []).append(materia)
    datos = []
    for titulo in titulos:
        pk = titulo.pop("pk")
        datos.append((titulo, asignaturas.get(pk, [])))
    return datos


def crear_catalogo(curso, datos):
    tipos = set(TipoAsignatura.objects.values_list("pk", flat=True))
    for titulo, materias in datos:
        nuevo = Titulacion(curso=curso, **titulo)
        nuevo.clean_fields(exclude=["curso"])
        nuevo.save()
        registros = [Asignatura(titulacion=nuevo, **materia) for materia in materias]
        for registro in registros:
            registro.clean_fields(exclude=["titulacion"])
            codigo = registro.tipo_asignatura
            if codigo and codigo not in tipos:
                TipoAsignatura.objects.get_or_create(codigo=codigo, defaults={"nombre": registro.nombre_tipo_api or codigo})
                tipos.add(codigo)
        Asignatura.objects.bulk_create(registros)
    return {
        (plan, codigo): pk for plan, codigo, pk in Asignatura.objects.filter(titulacion__curso=curso).values_list(
            "titulacion__codigo", "codigo", "pk",
        )
    }


def copiar_tribunales(curso, anterior, actor, *, sustituir=False):
    disponibles = DocenteCurso.objects.filter(curso=curso, activo=True).select_related("persona")
    internos = {d.persona_id: d for d in disponibles if d.persona_id and d.persona.is_active
                and d.persona.colectivo == Persona.Colectivo.PROFESORADO and d.tipo == DocenteCurso.Tipo.INTERNO}
    externos = {(d.nombre.casefold(), d.departamento.casefold()): d for d in disponibles if d.tipo == DocenteCurso.Tipo.EXTERNO}

    def trasladar(docente):
        if docente is None:
            return None
        if docente.persona_id:
            return internos.get(docente.persona_id)
        if docente.tipo == DocenteCurso.Tipo.EXTERNO:
            return externos.get((docente.nombre.casefold(), docente.departamento.casefold()))
        return None

    destinos = {}
    omitidos = 0
    designados = tribunales_del_curso(anterior).filter(coordinador__isnull=False)
    for previo in designados.select_related(*PAPELES, "ficha_asignatura__titulacion"):
        if previo.ficha_asignatura_id:
            titulos = Q(titulacion__codigo=previo.ficha_asignatura.titulacion.codigo)
        else:
            titulos = Q(titulacion__codigo=previo.titulacion) | Q(titulacion__acronimo=previo.titulacion) | Q(titulacion__nombre=previo.titulacion)
        codigo = previo.ficha_asignatura.codigo if previo.ficha_asignatura_id else previo.codigo
        fichas = list(asignaturas_coordinadas(curso).filter(titulos, codigo=codigo).select_related("titulacion")[:2])
        originales = titulares(previo)
        miembros = {papel: trasladar(docente) for papel, docente in originales.items()}
        coordinador = miembros["coordinador"]
        if (len(fichas) != 1 or not coordinador or not coordinador.persona_id
                or any(docente and not miembros[papel] for papel, docente in originales.items())
                or fichas[0].pk in destinos):
            omitidos += 1
            continue
        ficha = fichas[0]
        destinos[ficha.pk] = (ficha, miembros)

    if not destinos:
        return 0, omitidos

    total = 0
    conservados = []
    for ficha, miembros in destinos.values():
        existentes = Tribunal.objects.filter(curso=curso).filter(
            Q(ficha_asignatura=ficha) | Q(codigo=ficha.codigo, titulacion=ficha.titulacion.codigo),
        ).order_by(F("ficha_asignatura_id").desc(nulls_last=True), "pk")
        tribunal = existentes.first()
        if tribunal and not sustituir:
            continue
        anteriores = titulares(tribunal)
        tribunal = tribunal or Tribunal(curso=curso)
        tribunal.ficha_asignatura = ficha
        tribunal.codigo = ficha.codigo
        tribunal.asignatura = ficha.nombre
        tribunal.titulacion = ficha.titulacion.codigo
        for papel, docente in miembros.items():
            setattr(tribunal, papel, docente)
        tribunal.save()
        registrar_cambio(tribunal, actor, anteriores, miembros, CambioTribunal.Estado.APLICADO)
        conservados.append(tribunal.pk)
        total += 1
    if sustituir:
        sin_designar = dict.fromkeys(PAPELES)
        sobrantes = Tribunal.objects.filter(curso=curso).exclude(pk__in=conservados).select_related(*PAPELES)
        for tribunal in sobrantes:
            if registrar_cambio(tribunal, actor, titulares(tribunal), sin_designar, CambioTribunal.Estado.APLICADO):
                for papel in PAPELES:
                    setattr(tribunal, papel, None)
                tribunal.save(update_fields=PAPELES)
    return total, omitidos
