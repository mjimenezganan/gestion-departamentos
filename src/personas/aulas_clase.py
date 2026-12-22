from dataclasses import dataclass
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .calculo_docente import SEMANAS, clases_del_curso, validar_carga
from .carga_docente import guardar_ubicacion, huella_clase, materializar, resumen_auditoria
from .configuracion_general import configuracion_general
from .cursos import acceso_carga_docente, asignaturas_de_carga, bloquear_curso, exigir_curso_actual
from .grupos_matricula import claves_grupos_computables
from .listados import coincide_busqueda, texto_busqueda
from .models import DocenteCurso, EscuelaUPM, FusionDeClase, GrupoClase, HorasDeClase, MatriculaEnClase, Persona
from .seguridad import auditar, bloquear_responsabilidades
from .views import actor_vigente


@dataclass
class FilaClase:
    clave: str
    clase: GrupoClase | None
    matriculas: list[MatriculaEnClase]
    coordinador: Persona | None
    editable: bool
    desagrupable: bool = False

    @property
    def reporte_habilitado(self):
        return all(m.asignatura.reporte_docencia_habilitado for m in self.matriculas)

    @property
    def agrupable(self):
        return self.editable and self.coordinador is not None and self.reporte_habilitado

    @property
    def nombre(self):
        primera = self.matriculas[0]
        if self.clase and self.clase.nombre_union:
            return self.clase.nombre_union
        return f"{primera.asignatura.nombre} · Grupo {primera.codigo}"

    @property
    def periodo(self):
        return self.matriculas[0].periodo

    @property
    def unida(self):
        return len(self.matriculas) > 1

    @property
    def fusionada(self):
        return bool(self.clase and (hasattr(self.clase, "fusion_saliente") or self.clase.fusiones_entrantes.all()))

    def materializar(self, curso):
        m = self.matriculas[0]
        return self.clase or materializar(curso, m.asignatura, m.periodo, m.codigo)


class AulaForm(forms.Form):
    aula = forms.CharField(label="Aula", max_length=100, required=False)


def ubicacion_solicitada(request, clave, centro_anterior):
    form = AulaForm({"aula": request.POST.get(f"aula-{clave}", "")})
    if not form.is_valid():
        raise ValidationError(form.errors.as_data()["aula"])
    centro = request.POST.get(f"centro-{clave}", centro_anterior or configuracion_general().centro_referencia_id)
    if not EscuelaUPM.objects.filter(pk=centro).exists():
        raise ValidationError("Selecciona un centro de la UPM.")
    return form.cleaned_data["aula"], centro


class HorarioAgrupacionForm(forms.Form):
    inicio = forms.BooleanField(label="Desde el inicio de las clases", required=False, initial=True,
                                widget=forms.CheckboxInput(attrs={"data-inicio-clases": True}))
    semana = forms.IntegerField(label="Semana de inicio", min_value=2, max_value=SEMANAS, initial=2, required=False,
                                widget=forms.NumberInput(attrs={"type": "range", "data-semana-fusion": True}))

    def clean(self):
        datos = super().clean()
        if datos.get("inicio"):
            datos["semana"] = 1
        elif not datos.get("semana") and not self.has_error("semana"):
            self.add_error("semana", "Indica la semana en que comienza la fusión.")
        return datos


@dataclass
class Agrupacion:
    destino: FilaClase
    origenes: list[FilaClase]
    fusion: FusionDeClase | None
    completa: bool = True

    @property
    def miembros(self):
        return [self.destino, *self.origenes]

    @property
    def editable(self):
        return self.completa and all(fila.editable for fila in self.miembros)

    @property
    def reagrupable(self):
        return self.completa and all(fila.agrupable for fila in self.miembros)

    @property
    def desagrupable(self):
        return self.completa and all(fila.desagrupable and fila.reporte_habilitado for fila in self.miembros)

    @property
    def aula(self):
        return self.fusion.aula_final if self.fusion else self.destino.clase.aula

    @property
    def centro_id(self):
        return self.fusion.centro_id if self.fusion else self.destino.clase.centro_id

    @property
    def nombre(self):
        return f"Fusión · {self.destino.nombre}" if self.fusion else self.destino.nombre

    @property
    def semana(self):
        return self.fusion.semana if self.fusion else 1


def agrupar_filas(filas):
    por_clase = {fila.clase.pk: fila for fila in filas if fila.clase}
    agrupaciones = {}
    for fila in por_clase.values():
        fusiones = list(fila.clase.fusiones_entrantes.all())
        if fusiones:
            origenes = [por_clase[f.origen_id] for f in fusiones if f.origen_id in por_clase]
            agrupaciones[fila.clave] = Agrupacion(fila, origenes, fusiones[0], len(origenes) == len(fusiones))
        elif fila.unida and not fila.fusionada:
            agrupaciones[fila.clave] = Agrupacion(fila, [], None)
    return agrupaciones


def coordinacion(ficha):
    docente = ficha.coordinador_carga
    if (docente and docente.tipo == DocenteCurso.Tipo.INTERNO and docente.activo
            and docente.curso_id == ficha.titulacion.curso_id and docente.persona and docente.persona.is_active
            and docente.persona.colectivo == Persona.Colectivo.PROFESORADO):
        return docente.persona
    return None


def crear_filas(fichas, clases, actor, editables):
    coordinadores = {f.pk: coordinacion(f) for f in fichas}
    computables = {f.pk: set(claves_grupos_computables(f)) for f in fichas}
    vinculadas = set()
    for clase in clases:
        matriculas = list(clase.matriculas.all())
        claves = {(m.asignatura_id, m.periodo, m.codigo) for m in matriculas}
        vinculadas.update(claves)
        personas = {coordinadores.get(m.asignatura_id) for m in matriculas}
        if not matriculas or (not actor.administra and actor not in personas):
            continue
        persona = next(iter(personas)) if len(personas) == 1 else None
        editable = ((actor.administra or persona is not None) and clase.periodo in editables
                    and all((p, c) in computables.get(f, ()) for f, p, c in claves))
        desagrupable = clase.periodo in editables and (actor.administra or persona == actor)
        yield FilaClase(f"clase-{clase.pk}", clase, matriculas, persona, editable, desagrupable)
    for ficha in fichas:
        persona = coordinadores[ficha.pk]
        if actor.administra or persona == actor:
            for periodo, codigo in claves_grupos_computables(ficha):
                if (ficha.pk, periodo, codigo) not in vinculadas:
                    matricula = MatriculaEnClase(asignatura=ficha, periodo=periodo, codigo=codigo)
                    yield FilaClase(f"{ficha.pk}:{periodo}:{codigo}", None, [matricula], persona, periodo in editables)


def filtros_admin(request, fichas, filas, actor):
    if not actor.administra:
        return {}, filas
    asignatura = request.GET.get("asignatura")
    if asignatura:
        ficha = next((f for f in fichas if str(f.pk) == asignatura), None)
        if ficha is None:
            raise Http404
        persona = coordinacion(ficha)
        if not persona:
            return {"asignatura": ficha, "sin_coordinacion": True}, [
                fila for fila in filas if any(m.asignatura_id == ficha.pk for m in fila.matriculas)
            ]
        return {"asignatura": ficha}, [fila for fila in filas if fila.coordinador == persona]
    profesor = request.GET.get("profesor", "")
    consulta = request.GET.get("q", "")
    titulacion = request.GET.get("titulacion", "")
    visibles = [
        fila for fila in filas
        if (not profesor or fila.coordinador and coincide_busqueda(fila.coordinador.get_full_name(), texto_busqueda(profesor).split()))
        and any((not titulacion or m.asignatura.titulacion.codigo == titulacion)
                and coincide_busqueda(m.asignatura.nombre, texto_busqueda(consulta).split()) for m in fila.matriculas)
    ]
    planes = sorted({(f.titulacion.codigo, f.titulacion.nombre) for f in fichas})
    return {"profesor": profesor, "q": consulta, "titulacion": titulacion, "planes": planes}, visibles


def filtrar_ubicaciones(visibles, agrupaciones, aula, escuela):
    terminos = texto_busqueda(aula).split()
    if not terminos and not escuela:
        return {fila.clave for fila in visibles}
    referencia = configuracion_general().centro_referencia_id

    def coincide(nombre, centro):
        centro = centro or referencia
        if escuela == "no-referencia":
            return centro != referencia and coincide_busqueda(nombre, terminos)
        return (not escuela or escuela == centro) and coincide_busqueda(nombre, terminos)

    # La ubicación común corresponde a todos los miembros, incluso al filtrar por titulación.
    comunes = {fila.clave for grupo in agrupaciones.values()
               if grupo.fusion and coincide(grupo.aula, grupo.centro_id) for fila in grupo.miembros}
    return {fila.clave for fila in visibles if fila.clave in comunes or
            coincide(fila.clase.aula if fila.clase else "", fila.clase.centro_id if fila.clase else None)}


def periodo_compatible(periodo, es_fusion):
    return "A-I" if es_fusion and periodo in {"A", "I"} else periodo


def comunes(filas, *, es_fusion=False):
    if len(filas) < 2 or len({periodo_compatible(fila.periodo, es_fusion) for fila in filas}) != 1:
        raise ValidationError("Selecciona al menos dos grupos de periodos compatibles.")
    if len({fila.coordinador.pk for fila in filas}) != 1:
        if any(not m.asignatura.coordinada for fila in filas for m in fila.matriculas):
            raise ValidationError("Las asignaturas deben estar a cargo de la misma persona.")
        raise ValidationError("Las asignaturas deben tener la misma persona coordinadora.")


def consolidar(curso, clases, aula, centro_id, nombre):
    con_prevision = [clase for clase in clases if clase.horas.exists() or clase.subgrupos]
    if len(con_prevision) > 1:
        raise ValidationError("Hay varias declaraciones. Deja las horas y los desdobles en un solo grupo antes de unirlos desde el inicio.")
    destino = con_prevision[0] if con_prevision else clases[0]
    origenes = [clase for clase in clases if clase != destino]
    curso.ultima_union += 1
    curso.save(update_fields=["ultima_union"])
    destino.nombre_union = f"{nombre} union-{curso.ultima_union:02d}"
    if aula is not None or centro_id:
        destino.aula = aula or ""
        destino.centro_id = centro_id
    destino.save(update_fields=["aula", "centro", "nombre_union"])
    MatriculaEnClase.objects.filter(clase__in=origenes).update(clase=destino)
    GrupoClase.objects.filter(pk__in=[clase.pk for clase in origenes]).delete()
    validar_carga(curso, [destino.pk])
    return destino


def enlazar_fusion(clases, destino, semana, aula):
    FusionDeClase.objects.bulk_create([
        FusionDeClase(origen=clase, destino=destino, semana=semana, aula=aula,
                      centro_id=destino.centro_id) for clase in clases if clase != destino
    ])


def crear_agrupacion(curso, actor, filas, semana, *, destino_clave=None, aula=None):
    desde_inicio = semana == 1
    comunes(filas, es_fusion=not desde_inicio)
    if any(fila.fusionada for fila in filas):
        raise ValidationError("Selecciona grupos que todavía no estén fusionados durante el semestre.")
    clases = [fila.materializar(curso) for fila in filas]
    if desde_inicio:
        primera = filas[0].matriculas[0]
        destino = consolidar(curso, clases, clases[0].aula or None, clases[0].centro_id, primera.asignatura.nombre)
    else:
        destino = next((clase for fila, clase in zip(filas, clases) if fila.clave == destino_clave), clases[0])
        aula = destino.aula if aula is None else aula
        enlazar_fusion(clases, destino, semana, aula)
        validar_carga(curso, [clase.pk for clase in clases])
    auditar(actor, actor, "agrupar_docencia", curso=str(curso), clase_docente=destino.pk,
            tipo_agrupacion="union" if desde_inicio else "fusion", grupos=[fila.clave for fila in filas],
            semana=semana, aula=destino.aula if desde_inicio else aula)


def separar_matriculas(curso, fila, *, conservar_aula):
    clase = fila.clase
    clase.nombre_union = ""
    clase.save(update_fields=["nombre_union"])
    clases = [clase]
    for matricula in fila.matriculas[1:]:
        nueva = GrupoClase.objects.create(curso=curso, periodo=matricula.periodo,
                                         aula=clase.aula if conservar_aula else "",
                                         centro_id=clase.centro_id if conservar_aula else None)
        MatriculaEnClase.objects.filter(pk=matricula.pk).update(clase=nueva)
        clases.append(nueva)
    return clases


def copiar_declaracion(origen, destinos):
    GrupoClase.objects.filter(pk__in=[clase.pk for clase in destinos]).update(
        subgrupos=origen.subgrupos, horas_subgrupo=origen.horas_subgrupo,
    )
    horas = list(origen.horas.all())
    HorasDeClase.objects.bulk_create([
        HorasDeClase(clase=clase, docente_id=fila.docente_id, subgrupo=fila.subgrupo, horas=fila.horas)
        for clase in destinos for fila in horas
    ])


def cambiar_agrupacion(curso, actor, agrupacion, semana):
    if semana == agrupacion.semana:
        return
    fila = agrupacion.destino
    clase = fila.clase
    aula = agrupacion.aula
    if agrupacion.fusion and semana != 1:
        comunes(agrupacion.miembros, es_fusion=True)
        FusionDeClase.objects.filter(destino=clase).update(semana=semana, aula=aula)
        validar_carga(curso, [clase.pk])
    elif agrupacion.fusion:
        comunes(agrupacion.miembros)
        FusionDeClase.objects.filter(destino=clase).delete()
        clase = consolidar(curso, [f.clase for f in agrupacion.miembros], aula, agrupacion.centro_id,
                           fila.matriculas[0].asignatura.nombre)
    else:
        clases = separar_matriculas(curso, fila, conservar_aula=False)
        enlazar_fusion(clases, clase, semana, aula)
        validar_carga(curso, [grupo.pk for grupo in clases])
    auditar(actor, actor, "editar_agrupacion_docencia", curso=str(curso), clase_docente=clase.pk,
            semana_anterior=agrupacion.semana, semana=semana)


def guardar_aula(curso, actor, fila, aula, centro_id):
    guardar_ubicacion(curso, actor, fila.materializar(curso), aula, centro_id)


def deshacer(request, curso, actor, fila, es_fusion, volver):
    clase = fila.clase
    entrantes = list(clase.fusiones_entrantes.order_by("pk")) if es_fusion else []
    if (es_fusion and not entrantes) or (not es_fusion and (not fila.unida or fila.fusionada)):
        raise PermissionDenied
    afectadas = [clase, *(fusion.origen for fusion in entrantes)]
    estado = [actor.pk, curso.pk, curso.fase_id, [fusion.pk for fusion in entrantes],
              [[grupo.pk, huella_clase(grupo)] for grupo in afectadas]]
    salt = "carga-docente.deshacer-agrupacion"
    if request.POST.get("confirmar") != "1":
        mensaje = "La docencia de cada grupo volverá a computarse por separado."
        if es_fusion:
            mensaje += (
                " Cada clase conservará sus horas y desdobles propios. Las clases que se trasladaban podrán"
                f" tener horas pendientes desde la semana {entrantes[0].semana}."
            )
        elif clase.subgrupos or clase.horas.exists():
            mensaje += (
                " Las horas y los desdobles del grupo compartido se copiarán completos en cada grupo resultante."
                " Si la copia supera los límites de docencia o de las autorizaciones, se mantendrá la unión."
            )
        return render(request, "personas/confirmar_estado.html", {
            "titulo": "Deshacer fusión" if es_fusion else "Deshacer unión", "mensaje": mensaje, "volver": volver,
            "datos": [("deshacer", fila.clave), ("confirmacion", signing.dumps(estado, salt=salt))],
        })
    try:
        confirmado = signing.loads(request.POST.get("confirmacion", ""), salt=salt, max_age=1800)
    except signing.BadSignature:
        confirmado = None
    if confirmado != estado:
        messages.error(request, "La confirmación ha caducado o la agrupación ha cambiado. Revisa los datos y vuelve a intentarlo.")
        return redirect(volver)
    anteriores = [resumen_auditoria(grupo) for grupo in afectadas]
    if es_fusion:
        FusionDeClase.objects.filter(destino=clase).delete()
    else:
        afectadas = separar_matriculas(curso, fila, conservar_aula=True)
        copiar_declaracion(clase, afectadas[1:])
        try:
            validar_carga(curso, [grupo.pk for grupo in afectadas])
        except ValidationError as error:
            raise ValidationError(["La unión sigue vigente. Revisa los límites de docencia antes de separar los grupos.", *error.messages]) from error
    auditar(actor, actor, "deshacer_agrupacion_docencia", curso=str(curso), clase_docente=clase.pk, antes=anteriores,
            clases_resultantes=len(afectadas), docencia_copiada=not es_fusion)
    if es_fusion:
        messages.success(request, "Fusión deshecha. Cada clase conserva sus horas. Revisa las de las clases que se trasladaban.")
    else:
        messages.success(request, "Unión deshecha. Cada grupo resultante conserva una copia de la declaración compartida.")
    return redirect(volver)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def aulas_clase(request, es_fusion=False):
    if request.method == "POST":
        with transaction.atomic():
            bloquear_responsabilidades()
            return pantalla(request, bloquear_curso(request), actor_vigente(request), es_fusion)
    return pantalla(request, exigir_curso_actual(request), request.user, es_fusion)


def filas_ordenadas(curso, fichas, actor, editables):
    return sorted(crear_filas(fichas, clases_del_curso(curso), actor, editables),
                  key=lambda fila: (texto_busqueda(fila.nombre), fila.periodo, fila.clave))


def pantalla(request, curso, actor, es_fusion):
    if not acceso_carga_docente(actor, curso):
        raise PermissionDenied
    editables = curso.fase.periodos_editables_docencia(actor)
    fichas = list(asignaturas_de_carga(curso, actor))
    filas = filas_ordenadas(curso, fichas, actor, editables)
    ruta = reverse("agrupaciones_docentes")
    consultar = {k: v for k, v in request.GET.items() if k in {"q", "profesor", "titulacion", "asignatura", "aula", "escuela"} and v}
    volver = reverse("fusionar_clases") if es_fusion and request.method == "POST" else ruta
    if consultar:
        volver += f"?{urlencode(consultar)}"
    agrupaciones = agrupar_filas(filas)
    error = ""
    if request.method == "POST":
        if not editables:
            raise PermissionDenied
        try:
            with transaction.atomic():
                respuesta = guardar(request, curso, actor, filas, agrupaciones, volver)
                if respuesta is not None:
                    return respuesta
        except ValidationError as exc:
            error = " ".join(exc.messages)
            filas = filas_ordenadas(curso, fichas, actor, editables)
            agrupaciones = agrupar_filas(filas)
        else:
            return redirect(volver)
    filtros, visibles = filtros_admin(request, fichas, filas, actor)
    aula = request.GET.get("aula", "")
    escuela = request.GET.get("escuela", "")
    claves_visibles = filtrar_ubicaciones(visibles, agrupaciones, aula, escuela)
    hijos = {origen.clase.pk for g in agrupaciones.values() for origen in g.origenes}
    tabla = []
    for fila in filas:
        grupo = agrupaciones.get(fila.clave)
        visible = any(f.clave in claves_visibles for f in grupo.miembros) if grupo else fila.clave in claves_visibles
        if fila.clase and fila.clase.pk in hijos:
            continue
        editar = error and request.POST.get("editar_agrupacion") == fila.clave
        form = HorarioAgrupacionForm(
            request.POST if editar else None, prefix=f"editar-{fila.clase.pk}",
            initial={"inicio": grupo.semana == 1, "semana": max(2, grupo.semana)},
        ) if grupo and grupo.reagrupable else None
        tabla.append((fila, grupo, visible, form, editar))
    return render(request, "personas/aulas_clase.html", {
        "centros": list(EscuelaUPM.objects.values_list("codigo", flat=True)),
        **filtros, "aula": aula, "escuela": escuela, "tabla": tabla, "ruta": ruta, "volver": volver, "error": error,
        "form_fusion": HorarioAgrupacionForm(request.POST if error and request.POST.get("accion") == "agrupar" else None),
        "puede_agrupar": any(visible and fila.agrupable and not fila.fusionada for fila, _, visible, _, _ in tabla),
        "es_administracion": actor.administra, "hay_visibles": any(visible for _, _, visible, _, _ in tabla),
        "seleccionadas": request.POST.getlist("clases"),
    })


def semana_solicitada(request, *, prefix=None):
    form = HorarioAgrupacionForm(request.POST, prefix=prefix)
    if not form.is_valid():
        raise ValidationError("Indica una semana de inicio entre la 2 y la 15.")
    return form.cleaned_data["semana"]


def guardar(request, curso, actor, filas, agrupaciones, volver):
    elegibles = {fila.clave: fila for fila in filas if fila.editable}
    clave = request.POST.get("deshacer")
    if clave:
        grupo = agrupaciones.get(clave)
        if not grupo or not grupo.desagrupable:
            raise PermissionDenied
        return deshacer(request, curso, actor, grupo.destino, bool(grupo.fusion), volver)
    clave = request.POST.get("editar_agrupacion") or request.POST.get("guardar_aula_comun")
    if clave:
        grupo = agrupaciones.get(clave)
        if not grupo or not grupo.editable:
            raise PermissionDenied
        if request.POST.get("editar_agrupacion"):
            if not grupo.reagrupable:
                raise PermissionDenied
            cambiar_agrupacion(curso, actor, grupo, semana_solicitada(request, prefix=f"editar-{grupo.destino.clase.pk}"))
            messages.success(request, "Agrupación guardada.")
        else:
            aula, centro = ubicacion_solicitada(request, f"comun-{clave}", grupo.centro_id)
            if grupo.fusion:
                if not aula:
                    raise ValidationError("Indica el aula común de la fusión.")
                FusionDeClase.objects.filter(destino=grupo.destino.clase).update(aula=aula, centro_id=centro)
                auditar(actor, actor, "guardar_aula_fusion", curso=str(curso), clase_docente=grupo.destino.clase.pk,
                        aula=aula, antes=grupo.aula, centro=centro, centro_anterior=grupo.centro_id)
            else:
                guardar_aula(curso, actor, grupo.destino, aula, centro)
            messages.success(request, "Aula guardada.")
        return None
    clave = request.POST.get("guardar_aula")
    if clave:
        if clave not in elegibles:
            raise PermissionDenied
        fila = elegibles[clave]
        aula, centro = ubicacion_solicitada(request, clave, fila.clase.centro_id if fila.clase else None)
        guardar_aula(curso, actor, fila, aula, centro)
        messages.success(request, "Aula guardada.")
        return None
    accion = request.POST.get("accion")
    if accion not in {"agrupar", "union", "fusion"}:
        raise PermissionDenied
    claves = list(dict.fromkeys(request.POST.getlist("clases")))
    if any(clave not in elegibles or not elegibles[clave].agrupable for clave in claves):
        raise ValidationError("Selecciona grupos disponibles de las asignaturas cuyo reporte de docencia está habilitado.")
    semana = 1 if accion == "union" else semana_solicitada(request)
    filas = [elegibles[clave] for clave in claves]
    aula = None
    if accion == "fusion":
        form = AulaForm({"aula": request.POST.get("aula", "")})
        if not form.is_valid():
            raise ValidationError(form.errors.as_data()["aula"])
        aula = form.cleaned_data["aula"]
    crear_agrupacion(curso, actor, filas, semana, destino_clave=request.POST.get("destino") if accion == "fusion" else None, aula=aula)
    messages.success(request, "Agrupación guardada.")
    return None
