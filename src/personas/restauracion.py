from copy import deepcopy
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Count, F

from . import models as m
from .apiupm import ErrorApiUPM, validar_endpoint
from .copias import (ADSCRIPCIONES, CATALOGOS_PERSONAL, ErrorCopia, REDUCCIONES_V23, PERMISOS_ANUALES_ANTERIORES, PERMISOS_API_ANTERIORES, PERMISOS_AUTORIZACIONES, UMBRALES_GRUPOS,
                     auditoria_general, prefijo)
from .cursos import borrar_datos_curso
from .fases_por_defecto import FASES_POR_DEFECTO
from .mead_catalogo import nombre_figura
from .seguridad import auditar


NATURALES = (m.Area, m.Cargo, m.FaseCurso, m.CampusUPM, m.EscuelaUPM, m.DepartamentoCatalogo)


def referencia(mapa, valor, modelo):
    try:
        return mapa[valor]
    except (KeyError, TypeError) as error:
        raise ErrorCopia(f"Falta una referencia a {modelo._meta.verbose_name} ({valor}).") from error


def preparar(modelo, fila, mapas, *, sin_pk=False):
    datos = {}
    for campo in modelo._meta.concrete_fields:
        clave = campo.attname
        if clave not in fila or (sin_pk and campo.primary_key):
            continue
        valor = fila[clave]
        if (campo.related_model is m.Persona and isinstance(valor, str) and valor.startswith("local:")
                and modelo in (m.Auditoria, m.SolicitudDocente, m.CambioTribunal, m.Incidencia)):
            # Restaurar la autoría nunca puede conceder acceso en el destino.
            nombre = valor[6:]
            if not nombre or len(nombre) > 150:
                raise ErrorCopia("Identificador administrativo incorrecto.")
            cuenta = m.Persona.objects.filter(cuenta_administrativa=True, first_name=nombre).order_by("-is_active").first()
            if not cuenta:
                marcador = f"archivo-{uuid4().hex}@local.invalid"
                cuenta = m.Persona.objects.create_user(username=marcador, email=marcador, first_name=nombre,
                                                       cuenta_administrativa=True, colectivo="", is_active=False)
            datos[clave] = cuenta.pk
            continue
        if campo.is_relation and valor is not None:
            valor = referencia(mapas[campo.related_model], valor, campo.related_model)
        elif not campo.is_relation:
            valor = campo.to_python(valor)
            if valor is None and not campo.null:
                raise ErrorCopia(f"El campo {campo.name} necesita un valor.")
            if valor is not None:
                campo.run_validators(valor)
                if campo.choices and valor not in dict(campo.flatchoices):
                    raise ErrorCopia(f"El valor de {campo.name} no está admitido.")
        datos[clave] = valor
    return datos


def insertar(modelo, fila, mapas):
    datos = preparar(modelo, fila, mapas, sin_pk=True)
    objeto = modelo.objects.create(**datos)
    mapas.setdefault(modelo, {})[fila["id"]] = objeto.pk
    fechas = {campo.attname: datos[campo.attname] for campo in modelo._meta.concrete_fields
              if getattr(campo, "auto_now_add", False)}
    if fechas:
        modelo.objects.filter(pk=objeto.pk).update(**fechas)
    return objeto


def cargar_catalogo(modelo, filas, *, retirar=True):
    clave = modelo._meta.pk.attname
    mapas = {}
    if modelo is m.EscuelaUPM:
        mapas[m.CampusUPM] = {pk: pk for pk in m.CampusUPM.objects.values_list("pk", flat=True)}
    if modelo is m.ConfiguracionGeneral:
        mapas[m.EscuelaUPM] = {pk: pk for pk in m.EscuelaUPM.objects.values_list("pk", flat=True)}
    valores = [preparar(modelo, fila, mapas) for fila in filas]
    claves = {fila[clave] for fila in valores}
    if len(claves) != len(valores):
        raise ErrorCopia(f"Hay claves repetidas en {modelo._meta.verbose_name_plural}.")
    if modelo is m.ConfiguracionGeneral and claves - {1}:
        raise ErrorCopia("La copia contiene una configuración general inválida.")
    if modelo is m.ConfiguracionApiUPM:
        for fila in valores:
            try:
                fila["endpoint"] = validar_endpoint(fila["endpoint"])
            except ErrorApiUPM as error:
                raise ErrorCopia("La copia contiene una dirección de ApiUPM que la aplicación no admite.") from error
    if retirar:
        modelo.objects.exclude(**{f"{clave}__in": claves}).delete()
    if modelo is m.FaseCurso and m.FaseCurso.EDICION_INICIAL not in claves:
        raise ErrorCopia("Falta la fase inicial del curso.")
    if modelo is m.FaseCurso or modelo in CATALOGOS_PERSONAL.values():
        # Permite restaurar dos nombres únicos intercambiados.
        nombres = {fila[clave]: fila["nombre"] for fila in valores}
        for valor in modelo.objects.all():
            if valor.nombre != nombres.get(valor.pk):
                modelo.objects.filter(pk=valor.pk).update(nombre=uuid4().hex)
    for fila in valores:
        filtro = {clave: fila.pop(clave)}
        modelo.objects.update_or_create(**filtro, defaults=fila)


def categorias_de_copia(filas):
    ids, nombres, figuras = set(), set(), {}
    for fila in filas:
        datos = preparar(m.Categoria, fila, {})
        datos.setdefault("tutorias", None)
        ids.add(datos["id"])
        nombres.add(datos["nombre"])
        nombre = nombre_figura(datos["nombre"])
        # En copias con ambas denominaciones prevalecen los valores de la corta.
        if nombre not in figuras or nombre == datos["nombre"]:
            figuras[nombre] = datos
    if len(ids) != len(filas) or len(nombres) != len(filas):
        raise ErrorCopia("Hay categorías repetidas en la copia.")
    for nombre, datos in figuras.items():
        m.Categoria.objects.update_or_create(nombre=nombre, defaults={
            k: v for k, v in datos.items() if k in ("maximo", "tras_dos", "tutorias")})
    return set(figuras)


def restaurar_personal(filas, mapas, figuras):
    if len({fila["email"] for fila in filas}) != len(filas):
        raise ErrorCopia("Hay correos repetidos en la copia.")
    categorias = dict(m.Categoria.objects.values_list("nombre", "pk"))
    adscripciones = {modelo: dict(modelo.objects.values_list("nombre", "pk")) for modelo in CATALOGOS_PERSONAL.values()}
    m.PeriodoCategoria.objects.all().delete()
    if m.Persona.objects.filter(cuenta_administrativa=True, email__in=[fila["email"] for fila in filas]).exists():
        raise ErrorCopia("Un correo de la copia pertenece a una cuenta administrativa independiente.")
    m.Persona.objects.filter(cuenta_administrativa=False).exclude(email__in=[fila["email"] for fila in filas]).delete()
    for fila in filas:
        datos = preparar(m.Persona, fila, mapas)
        for campo in ADSCRIPCIONES:
            if campo in fila:
                modelo = m.Persona._meta.get_field(campo).related_model
                nombre = fila[campo]
                datos[campo + "_id"] = None if nombre is None else referencia(adscripciones[modelo], nombre, modelo)
        email = datos.pop("email")
        persona, _ = m.Persona.objects.update_or_create(
            email=email, defaults=datos, create_defaults={
                **datos, "username": email, "password": make_password(None),
            },
        )
        if persona.colectivo != m.Persona.Colectivo.PTGAS:
            m.Persona.objects.filter(pk=persona.pk).update(ptgas_autorizado=False, ptgas_gestiona_fases=False)


    if figuras is None:
        figuras = [{"persona_id": p["email"], "categoria": p["categoria"]} for p in filas if p["categoria"]]
    mapas = mapas_vigentes()
    for fila in figuras:
        periodo = m.PeriodoCategoria(**preparar(m.PeriodoCategoria, fila, mapas, sin_pk=True),
                                     categoria_id=referencia(categorias, nombre_figura(fila["categoria"]), m.Categoria))
        periodo.clean()
        periodo.save()


def restaurar_autorizaciones(admin, mapas):
    filas = admin["responsabilidades"]
    if len(filas) != len(m.Responsabilidad.Tipo.values) or {fila["tipo"] for fila in filas} != set(m.Responsabilidad.Tipo.values):
        raise ErrorCopia("La copia debe definir Dirección y Secretaría.")
    for fila in filas:
        datos = preparar(m.Responsabilidad, fila, mapas)
        tipo, titular = datos["tipo"], datos["titular_id"]
        m.Responsabilidad.objects.update_or_create(pk=tipo, defaults={"titular_id": titular})

    m.Persona.objects.update(ptgas_autorizado=False, ptgas_gestiona_fases=False)
    vistos = set()
    for fila in admin["permisos_ptgas"]:
        email, autorizado, delegado = fila["email"], fila["ptgas_autorizado"], fila["ptgas_gestiona_fases"]
        if email in vistos or type(autorizado) is not bool or type(delegado) is not bool or delegado and not autorizado:
            raise ErrorCopia("Hay permisos de PTGAS incompatibles en la copia.")
        vistos.add(email)
        if autorizado:
            elegible = m.Persona.objects.filter(email=email, colectivo=m.Persona.Colectivo.PTGAS)
            if not elegible.update(ptgas_autorizado=True, ptgas_gestiona_fases=delegado):
                raise ErrorCopia(f"Falta la ficha de PTGAS de {email}. Restaura primero o junto con Personal.")


def revisar_accesos(permisos_previos):
    for responsabilidad in m.Responsabilidad.objects.exclude(titular=None).select_related("titular"):
        persona = responsabilidad.titular
        if not persona.is_active or persona.colectivo != m.Persona.Colectivo.PROFESORADO:
            raise ErrorCopia("Los cargos de Dirección y Secretaría requieren profesorado en activo.")
    for persona in m.Persona.objects.all():
        if (not permisos_previos.get(persona.email) or not persona.administra) and persona.has_usable_password():
            persona.set_unusable_password()
            persona.save(update_fields=["password"])
    m.Persona.objects.update(revision_sesion=F("revision_sesion") + 1)
    m.EnlaceAcceso.objects.all().delete()
    Session.objects.all().delete()


def restaurar_comunes(personal, admin, figuras):
    permisos_previos = {p.email: p.administra for p in m.Persona.objects.all()}
    if admin is not None:
        m.Nombramiento.objects.all().delete()
        categorias = categorias_de_copia(admin["categorias"])
        for clave, modelo in CATALOGOS_PERSONAL.items():
            if clave in admin:
                cargar_catalogo(modelo, admin[clave], retirar=False)
        if "campus_upm" in admin:
            cargar_catalogo(m.CampusUPM, admin["campus_upm"], retirar=False)
        if "escuelas_upm" in admin:
            cargar_catalogo(m.EscuelaUPM, admin["escuelas_upm"], retirar=False)
        for clave, modelo in (("areas", m.Area), ("cargos", m.Cargo), ("fases", m.FaseCurso),
                             ("tipos_asignatura", m.TipoAsignatura), ("departamentos", m.DepartamentoCatalogo),
                             ("general", m.ConfiguracionGeneral), ("apiupm", m.ConfiguracionApiUPM)):
            # Las áreas de las fichas que se van a reemplazar se retiran tras reasignarlas.
            cargar_catalogo(modelo, admin[clave], retirar=modelo not in (m.Area, m.DepartamentoCatalogo))
        auditoria_general().delete()
        m.Responsabilidad.objects.update(titular=None)
    if personal is not None:
        restaurar_personal(personal, mapas_vigentes(), figuras)
    mapas = mapas_vigentes()
    if admin is not None:
        m.Categoria.objects.exclude(nombre__in=categorias).delete()
        for clave, modelo in CATALOGOS_PERSONAL.items():
            if clave in admin:
                modelo.objects.exclude(pk__in=[fila["id"] for fila in admin[clave]]).delete()
        m.Area.objects.exclude(codigo__in=[fila["codigo"] for fila in admin["areas"]]).delete()
        restaurar_autorizaciones(admin, mapas)
        for fila in admin.get("nombramientos", []):
            insertar(m.Nombramiento, fila, mapas).clean()
        for fila in admin["auditoria"]:
            insertar(m.Auditoria, fila, mapas)
        if "incidencias" in admin:
            m.Incidencia.objects.all().delete()
            for fila in admin["incidencias"]:
                autor = fila["autor_id"]
                insertar(m.Incidencia, {**fila, "autor_id": autor if autor in mapas[m.Persona] or str(autor).startswith("local:") else None}, mapas)
    from .historial import aplicar_relevos, directivos_pendientes, validar_cadena
    if admin and "nombramientos" in admin:
        for rol in m.Responsabilidad.objects.all():
            if rol.titular_id or m.Nombramiento.objects.filter(mandato=True, cargo_id=rol.pk).exists():
                validar_cadena(rol.pk)
        aplicar_relevos()
    if directivos_pendientes().exclude(persona__is_active=True, persona__colectivo="pdi").exists():
        raise ErrorCopia("Hay un relevo previsto para una persona sin acceso docente.")
    revisar_accesos(permisos_previos)
    return mapas


def comunes_de_copia(copia, documentos):
    personal = documentos["personal.json"]["personas"] if copia.alcance.personal else None
    admin = documentos.get("administracion.json")
    if admin and "escuelas_upm" in admin and copia.manifiesto["version"] < 24:
        from .campus_inicial import CAMPUS, CENTROS
        admin = {**admin, "campus_upm": [{"codigo": k, "nombre": v} for k, v in CAMPUS.items()],
                 "escuelas_upm": [{**fila, "campus_id": CENTROS.get(fila["codigo"])}
                                  for fila in admin["escuelas_upm"]]}
    if admin is not None and copia.manifiesto["version"] < 3:
        general = m.ConfiguracionGeneral(pk=1)
        configuracion = next((fila for fila in admin["apiupm"] if fila["id"] == 1), None)
        if configuracion:
            general.codigo_departamento = configuracion["departamento"]
        admin = {
            **admin,
            "general": [{campo.attname: getattr(general, campo.attname) for campo in general._meta.concrete_fields}],
            "apiupm": [{"id": fila["id"], "endpoint": fila["endpoint"]} for fila in admin["apiupm"]],
        }
    if copia.manifiesto["version"] == 1 and personal is not None:
        categorias = {fila["id"]: fila["nombre"] for fila in admin["categorias"]}
        permisos = ["ptgas_autorizado", "ptgas_gestiona_fases"]
        admin = {**admin, "permisos_ptgas": [
            {"email": fila["email"], **{campo: fila[campo] for campo in permisos}}
            for fila in personal if fila["colectivo"] == m.Persona.Colectivo.PTGAS
        ]}
        personal = [
            {**{campo: valor for campo, valor in fila.items() if campo not in ("categoria_id", *permisos)},
             "categoria": categorias[fila["categoria_id"]] if fila["categoria_id"] is not None else None}
            for fila in personal
        ]
    if admin is not None and copia.manifiesto["version"] < 4:
        admin = {**admin, "fases": [
            {**{campo: valor for campo, valor in fila.items() if campo not in PERMISOS_ANUALES_ANTERIORES},
             **{campo: FASES_POR_DEFECTO.get(fila["codigo"], {}).get(campo, False) for campo in PERMISOS_AUTORIZACIONES}}
            for fila in admin["fases"]
        ]}
    if admin is not None and 3 <= copia.manifiesto["version"] < 5:
        admin = {**admin, "general": [{**UMBRALES_GRUPOS, **fila} for fila in admin["general"]]}
    if admin is not None and copia.manifiesto["version"] < 16:
        fases = admin["fases"]
        limite = next((fila["orden"] for fila in fases if fila["codigo"] == m.FaseCurso.DEFINICION_COORDINADORES), None)
        admin = {**admin, "fases": [
            {**{campo: valor for campo, valor in fila.items() if campo not in PERMISOS_API_ANTERIORES},
             "publicar_api": limite is not None and fila["orden"] > limite and fila["codigo"] != m.FaseCurso.EDICION_INICIAL}
            for fila in fases
        ]}
    if admin is not None and copia.manifiesto["version"] < 17:
        for fase in admin["fases"]:
            fase["ver_tutorias"] = fase["codigo"] != m.FaseCurso.EDICION_INICIAL
    if admin is not None and copia.manifiesto["version"] < 19:
        for fase in admin["fases"]:
            fase.update(historial_tutorias=False, historial_tutorias_admin=True)
    if admin is not None and copia.manifiesto["version"] < 20:
        for general in admin["general"]:
            general["centro_referencia_id"] = "ETSIINF"
    if admin is not None and copia.manifiesto["version"] < 21:
        for fase in admin["fases"]:
            fase["ver_tft"] = False
        for general in admin["general"]:
            general["modalidad_tft"] = "upm"
    if admin is not None and copia.manifiesto["version"] < 22:
        for fila in admin.get("nombramientos", []):
            fila["mandato"] = fila["cargo_id"] in m.Responsabilidad.Tipo.values
    if admin is not None and copia.manifiesto["version"] < 23:
        for general in admin["general"]:
            general.update(dict.fromkeys(REDUCCIONES_V23, True))
    if admin is not None and copia.manifiesto["version"] < 28:
        for general in admin["general"]:
            general["reparto_docente"] = "proporcional"
    return personal, admin


def mapas_vigentes():
    return {
        m.Persona: dict(m.Persona.objects.filter(cuenta_administrativa=False).values_list("email", "pk")),
        **{modelo: {pk: pk for pk in modelo.objects.values_list("pk", flat=True)} for modelo in NATURALES},
    }


def ajustar_propuesta(fila, mapas):
    cambios = deepcopy(fila["cambios"])
    for detalle in cambios.values():
        for lado in ("anterior", "nuevo"):
            miembro = detalle[lado]
            if miembro["id"] is not None:
                miembro["id"] = referencia(mapas[m.DocenteCurso], miembro["id"], m.DocenteCurso)
    return {**fila, "cambios": cambios}


def ajustar_auditoria(fila, mapas):
    detalle = dict(fila["detalle"])
    tipos = {"propuesta": m.CambioTribunal, "tribunal": m.Tribunal, "docente": m.DocenteCurso, "clase_docente": m.GrupoClase}
    if fila["accion"] == "coordinador_prevision":
        tipos.update(asignatura=m.Asignatura, anterior=m.DocenteCurso, nuevo=m.DocenteCurso)
    if fila["accion"] == "guardar_carga_docente":
        tipos["asignatura"] = m.Asignatura
    if detalle.get("tipo") == "asignaturas":
        tipos["registro"] = m.Asignatura
    elif detalle.get("tipo") == "titulaciones" or fila["accion"] in ("ignorar_titulacion", "incorporar_titulacion"):
        tipos["registro"] = m.Titulacion
    if fila["accion"] in ("guardar_solicitud_docente", "estado_solicitud_docente", "borrar_solicitud_docente", "grupos_docencia"):
        tipos.update(asignatura=m.Asignatura, solicitud=m.SolicitudDocente)
    for clave, modelo in tipos.items():
        if detalle.get(clave) in mapas.get(modelo, {}):
            detalle[clave] = mapas[modelo][detalle[clave]]
    if fila["accion"] == "aceptar_solicitudes_tribunal":
        propuestas = mapas.get(m.CambioTribunal, {})
        detalle["solicitudes_por_puesto"] = {
            papel: propuestas.get(pk, pk) for papel, pk in detalle.get("solicitudes_por_puesto", {}).items()
        }
    return {**fila, "detalle": detalle}


def restaurar_curso(anio, documentos, comunes):
    ruta = prefijo(anio)
    admin = documentos[ruta + "administracion.json"]
    if len(admin["curso"]) != 1 or admin["curso"][0]["inicio"] != anio:
        raise ErrorCopia("El curso del documento no coincide con el manifiesto.")
    curso = m.Curso.objects.filter(pk=anio).first()
    if curso:
        borrar_datos_curso(curso)
    m.Curso.objects.create(**preparar(m.Curso, admin["curso"][0], comunes))
    mapas = {**comunes, m.Curso: {anio: anio}}
    catalogo = documentos[ruta + "asignaturas-y-titulaciones.json"]
    tribunales = documentos[ruta + "coordinadores-y-tribunales.json"]
    solicitudes = documentos.get(ruta + "colaboraciones-y-venias.json", {}).get("solicitudes", [])
    carga = documentos.get(ruta + "carga-docente.json", {})
    tablas = (
        (m.Trabajo, documentos.get(ruta + "trabajos.json", {}).get("trabajos", [])),
        (m.Titulacion, catalogo["titulaciones"]),
        (m.DocenteCurso, tribunales["docentes"]),
        (m.Asignatura, [{campo: valor for campo, valor in fila.items() if campo != "grupos_docencia"}
                        for fila in catalogo["asignaturas"]]),
        (m.VersionHorario, documentos[ruta + "tutorias.json"].get("versiones", [])),
        (m.CargoAnual, admin["cargos"]), (m.Tutoria, documentos[ruta + "tutorias.json"]["tutorias"]),
        (m.Tribunal, tribunales["tribunales"]),
        (m.MiembroComision, tribunales["comision"]), (m.CambioTribunal, tribunales["propuestas"]),
        (m.SolicitudDocente, solicitudes),
        (m.GrupoClase, carga.get("clases", [])), (m.MatriculaEnClase, carga.get("matriculas", [])),
        (m.FusionDeClase, carga.get("fusiones", [])), (m.HorasDeClase, carga.get("horas", [])),
        (m.Auditoria, admin["auditoria"]),
    )
    for modelo, filas in tablas:
        mapas[modelo] = {}
        for fila in filas:
            if fila["id"] in mapas[modelo]:
                raise ErrorCopia("La copia contiene identificadores de registro repetidos.")
            if modelo is m.CambioTribunal:
                fila = ajustar_propuesta(fila, mapas)
            if modelo is m.Auditoria:
                fila = ajustar_auditoria(fila, mapas)
            registro = insertar(modelo, fila, mapas)
            if modelo is m.VersionHorario:
                from .tutorias import recuperar_tramos
                if not isinstance(registro.tramos, list):
                    raise ErrorCopia("El historial de tutorías no contiene una lista de tramos.")
                for tramo in recuperar_tramos(registro.tramos):
                    if (tramo.dia not in dict(m.Tutoria.DIAS) or tramo.inicio >= tramo.fin
                            or tramo.inicio.tzinfo or tramo.fin.tzinfo):
                        raise ErrorCopia("Hay un tramo de tutorías incorrecto en el historial.")
            if modelo is m.SolicitudDocente and registro.beneficiario.tipo not in (
                m.DocenteCurso.Tipo.PRE, m.DocenteCurso.Tipo.POST, m.DocenteCurso.Tipo.VENIA,
            ):
                raise ErrorCopia("Una solicitud docente tiene una persona beneficiaria con una modalidad incompatible.")
    if "ultima_union" not in admin["curso"][0]:
        uniones = m.GrupoClase.objects.filter(curso_id=anio).annotate(total=Count("matriculas")).filter(total__gt=1)
        numero = 0
        for numero, grupo in enumerate(uniones.order_by("pk"), start=1):
            nombre = grupo.matriculas.order_by("asignatura__nombre", "pk").first().asignatura.nombre
            grupo.nombre_union = f"{nombre} union-{numero:02d}"
            grupo.save(update_fields=["nombre_union"])
        m.Curso.objects.filter(pk=anio).update(ultima_union=numero)


def restaurar(copia, documentos, actor):
    """Se ejecuta dentro de la transacción que protege la restauración completa."""
    email = actor.email if actor else None
    alcance = copia.alcance
    if alcance.todos_cursos:
        for curso in m.Curso.objects.all():
            borrar_datos_curso(curso)
    try:
        personal, admin = comunes_de_copia(copia, documentos)
        mapas = mapas_vigentes()
        if personal is not None or admin is not None:
            mapas = restaurar_comunes(personal, admin, documentos.get("personal.json", {}).get("figuras"))
        if admin is not None and copia.manifiesto["version"] < 21:
            from .mead_catalogo import inicializar
            inicializar(m.Categoria, m.Cargo)
            mapas = mapas_vigentes()
        for anio in alcance.cursos:
            restaurar_curso(anio, documentos, mapas)
        if admin is not None:
            if "nombramientos" not in admin:
                from django.apps import apps
                from .historial_inicial import iniciar_cargos
                iniciar_cargos(apps)
                m.Nombramiento.objects.filter(cargo_id__in=m.Responsabilidad.Tipo.values).update(mandato=True)
            if copia.manifiesto["version"] >= 12:
                m.DepartamentoCatalogo.objects.exclude(pk__in=[fila["codigo"] for fila in admin["departamentos"]]).delete()
            if "escuelas_upm" in admin:
                m.EscuelaUPM.objects.exclude(pk__in=[fila["codigo"] for fila in admin["escuelas_upm"]]).delete()
            if "campus_upm" in admin:
                m.CampusUPM.objects.exclude(pk__in=[fila["codigo"] for fila in admin["campus_upm"]]).delete()
        responsable = m.Persona.objects.filter(email=email).first()
        if responsable:
            auditar(responsable, responsable, "restaurar_backup", alcance=alcance.datos(), archivo=copia.nombre)
        else:
            titular = m.Responsabilidad.objects.exclude(titular=None).first()
            if titular:
                auditar(None, titular.titular, "restaurar_backup", alcance=alcance.datos(), archivo=copia.nombre,
                        operador=email or "consola")
        if connection.vendor == "sqlite":
            connection.check_constraints()
    except (AttributeError, KeyError, TypeError, ValueError, ValidationError) as error:
        raise ErrorCopia("Hay valores o referencias no válidos en la copia.") from error
