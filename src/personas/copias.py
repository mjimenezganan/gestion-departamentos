import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zlib import error as ErrorCompresion

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Q
from django.utils import timezone

from . import models as m


VERSION = 28
CATALOGOS_PERSONAL = {
    "unidades_docentes": m.UnidadDocente, "grupos": m.GrupoDepartamento, "unidades_gasto": m.UnidadGasto,
}
ADSCRIPCIONES = ("unidad_docente", "grupo", "unidad_gasto")
REDUCCIONES_V23 = {"considerar_tft", "considerar_tesis", "considerar_coordinacion_pie", "considerar_participacion_pie"}
UMBRALES_GRUPOS = {"max_grupos_grado": 5, "max_grupos_master": 1}
PERMISOS_AUTORIZACIONES = {
    f"{accion}_autorizaciones_{semestre}"
    for accion in ("ver", "editar", "administrar") for semestre in ("s1", "s2")
}
PERMISOS_ANUALES_ANTERIORES = {"editar_docencia_anual_indeterminada", "administrar_docencia_anual_indeterminada"}
PERMISOS_API_ANTERIORES = {
    "publicar_asignaturas", "publicar_docencia", "publicar_profesorado", "publicar_titulaciones", "publicar_tutorias",
}
MAX_BYTES = 100 * 1024 * 1024
NOMBRE = re.compile(r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}-)?[0-9]{6}(?:-[a-z0-9_-]{1,140})?-[0-9a-f]{32}\.zip")
PERSONAL = {"personas": m.Persona}
ADMINISTRACION = {
    **CATALOGOS_PERSONAL,
    "nombramientos": m.Nombramiento,
    "areas": m.Area, "categorias": m.Categoria, "cargos": m.Cargo, "fases": m.FaseCurso,
    "tipos_asignatura": m.TipoAsignatura, "departamentos": m.DepartamentoCatalogo,
    "general": m.ConfiguracionGeneral, "apiupm": m.ConfiguracionApiUPM,
    "campus_upm": m.CampusUPM,
    "escuelas_upm": m.EscuelaUPM,
    "responsabilidades": m.Responsabilidad, "auditoria": m.Auditoria, "incidencias": m.Incidencia,
}
DOCUMENTOS_CURSO = {
    "trabajos.json": {"trabajos": m.Trabajo},
    "administracion.json": {"curso": m.Curso, "cargos": m.CargoAnual, "auditoria": m.Auditoria},
    "tutorias.json": {"tutorias": m.Tutoria, "versiones": m.VersionHorario},
    "asignaturas-y-titulaciones.json": {"titulaciones": m.Titulacion, "asignaturas": m.Asignatura},
    "coordinadores-y-tribunales.json": {
        "docentes": m.DocenteCurso, "tribunales": m.Tribunal, "propuestas": m.CambioTribunal, "comision": m.MiembroComision,
    },
    "colaboraciones-y-venias.json": {"solicitudes": m.SolicitudDocente},
    "carga-docente.json": {"clases": m.GrupoClase, "matriculas": m.MatriculaEnClase,
                          "fusiones": m.FusionDeClase, "horas": m.HorasDeClase},
}


class ErrorCopia(Exception):
    pass


@dataclass(frozen=True)
class Alcance:
    personal: bool = False
    administracion: bool = False
    todos_cursos: bool = False
    cursos: tuple[int, ...] = ()

    @property
    def completo(self):
        return self.personal and self.administracion and self.todos_cursos

    @property
    def etiqueta(self):
        if self.completo:
            return "Todo"
        partes = []
        if self.personal:
            partes.append("Personal")
        if self.administracion:
            partes.append("Administración")
        if self.todos_cursos:
            partes.append("Todos los cursos")
        elif self.cursos:
            partes.append(", ".join(f"{anio}/{anio + 1}" for anio in self.cursos))
        return " · ".join(partes)

    @property
    def nombre_zip(self):
        if self.completo:
            return "todo"
        partes = []
        if self.personal:
            partes.append("personal")
        if self.administracion:
            partes.append("administracion")
        if self.todos_cursos:
            partes.append("todos-los-cursos")
        elif self.cursos:
            periodos = "_".join(f"{anio}-{anio + 1}" for anio in self.cursos)
            dimension = "curso" if len(self.cursos) == 1 else "cursos"
            partes.append(f"{dimension}-{periodos}" if len(periodos) <= 100 else f"{len(self.cursos)}-cursos-seleccionados")
        return "_".join(partes)

    def datos(self):
        return {"personal": self.personal, "administracion": self.administracion,
                "todos_cursos": self.todos_cursos, "cursos": list(self.cursos)}


TODO = Alcance(personal=True, administracion=True, todos_cursos=True)


def campos(modelo):
    if modelo is m.Persona:
        return ("email", "first_name", "last_name", "colectivo", "area_id",
                "despacho", "is_active", "ptgas_autorizado", "ptgas_gestiona_fases")
    if modelo is m.Nombramiento:
        return ("id", "persona_id", "cargo_id", "inicio", "fin", "mandato")
    if modelo is m.Responsabilidad:
        return ("tipo", "titular_id")
    return tuple(campo.attname for campo in modelo._meta.concrete_fields if not campo.generated)


def filas(modelo, personas, **filtro):
    return [referencias_personales(modelo, fila, personas)
            for fila in modelo.objects.filter(**filtro).order_by("pk").values(*campos(modelo))]


def referencias_personales(modelo, fila, personas):
    for campo in modelo._meta.concrete_fields:
        if campo.related_model is m.Persona and fila.get(campo.attname) is not None:
            fila[campo.attname] = personas[fila[campo.attname]]
    return fila


def auditoria_curso(curso):
    propuestas = list(m.CambioTribunal.objects.filter(tribunal__curso=curso).values_list("pk", flat=True))
    return Q(detalle__curso=str(curso)) | Q(
        accion="resolver_cambio_tribunal", detalle__curso__isnull=True, detalle__propuesta__in=propuestas,
    )


def auditoria_general():
    propuestas = list(m.CambioTribunal.objects.values_list("pk", flat=True))
    return m.Auditoria.objects.filter(detalle__curso__isnull=True).exclude(
        accion="resolver_cambio_tribunal", detalle__propuesta__in=propuestas,
    )


def registros_auditoria(registros, personas):
    return [referencias_personales(m.Auditoria, fila, personas)
            for fila in registros.order_by("pk").values(*campos(m.Auditoria))]


def prefijo(curso):
    return f"cursos/{curso}-{curso + 1}/"


def documentos_curso(curso, personas):
    def del_curso(modelo, **filtro):
        return filas(modelo, personas, **filtro)

    return {
        "administracion.json": {"curso": del_curso(m.Curso, pk=curso.pk), "cargos": del_curso(m.CargoAnual, curso=curso),
                                "auditoria": registros_auditoria(m.Auditoria.objects.filter(auditoria_curso(curso)), personas)},
        "trabajos.json": {"trabajos": del_curso(m.Trabajo, curso=curso)},
        "tutorias.json": {"tutorias": del_curso(m.Tutoria, curso=curso),
                          "versiones": del_curso(m.VersionHorario, curso=curso)},
        "asignaturas-y-titulaciones.json": {
            "titulaciones": del_curso(m.Titulacion, curso=curso),
            "asignaturas": del_curso(m.Asignatura, titulacion__curso=curso),
        },
        "coordinadores-y-tribunales.json": {
            "docentes": del_curso(m.DocenteCurso, curso=curso), "tribunales": del_curso(m.Tribunal, curso=curso),
            "propuestas": del_curso(m.CambioTribunal, tribunal__curso=curso),
            "comision": del_curso(m.MiembroComision, curso=curso),
        },
        "colaboraciones-y-venias.json": {
            "solicitudes": del_curso(m.SolicitudDocente, asignatura__titulacion__curso=curso),
        },
        "carga-docente.json": {
            "clases": del_curso(m.GrupoClase, curso=curso),
            "matriculas": del_curso(m.MatriculaEnClase, clase__curso=curso),
            "fusiones": del_curso(m.FusionDeClase, origen__curso=curso),
            "horas": del_curso(m.HorasDeClase, clase__curso=curso),
        },
    }


class CodificadorCopia(DjangoJSONEncoder):
    def default(self, dato):
        if isinstance(dato, (datetime, time)):
            return dato.isoformat()
        return super().default(dato)


def serializar(datos):
    return json.dumps(datos, cls=CodificadorCopia, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


def crear_copias(alcances, *, motivo="manual"):
    """La llamada se hace con los bloqueos de escritura de la aplicación adquiridos."""
    if not alcances:
        return []
    personas = {pk: "local:" + nombre if local else correo
                for pk, correo, local, nombre in m.Persona.objects.values_list(
                    "pk", "email", "cuenta_administrativa", "first_name",
                )}
    comunes = {}
    if any(alcance.personal for alcance in alcances):
        categorias = dict(m.Categoria.objects.values_list("pk", "nombre"))
        # Los nombres permiten restaurar Personal aunque cambien los identificadores locales.
        personal = list(m.Persona.objects.filter(cuenta_administrativa=False).order_by("pk").values(
            *campos(m.Persona), *(campo + "__nombre" for campo in ADSCRIPCIONES)))
        figuras = filas(m.PeriodoCategoria, personas)
        for fila in figuras:
            fila["categoria"] = categorias[fila.pop("categoria_id")]
        for fila in personal:
            for campo in ADSCRIPCIONES:
                fila[campo] = fila.pop(campo + "__nombre")
            fila.pop("ptgas_autorizado")
            fila.pop("ptgas_gestiona_fases")
        comunes["personal.json"] = serializar({"personas": personal, "figuras": figuras})
    if any(alcance.administracion for alcance in alcances):
        comunes["administracion.json"] = serializar({
            **{clave: filas(modelo, personas) for clave, modelo in ADMINISTRACION.items() if clave != "auditoria"},
            "auditoria": registros_auditoria(auditoria_general(), personas),
            "permisos_ptgas": list(m.Persona.objects.filter(colectivo=m.Persona.Colectivo.PTGAS).order_by("email").values(
                "email", "ptgas_autorizado", "ptgas_gestiona_fases",
            )),
        })
    cursos = {}
    incluidos = {anio for alcance in alcances for anio in alcance.cursos}
    if any(alcance.todos_cursos for alcance in alcances):
        seleccion = m.Curso.objects.all()
    else:
        seleccion = m.Curso.objects.filter(pk__in=incluidos)
    for curso in seleccion:
        cursos[curso.pk] = {prefijo(curso.pk) + nombre: serializar(datos)
                           for nombre, datos in documentos_curso(curso, personas).items()}

    if incluidos - cursos.keys():
        raise ErrorCopia("Alguno de los cursos seleccionados ya no existe.")
    guardadas = []
    ahora = timezone.localtime()
    try:
        for alcance in alcances:
            if alcance.todos_cursos:
                alcance = replace(alcance, cursos=tuple(sorted(cursos)))
            documentos = {nombre: comunes[nombre] for nombre, incluido in (
                ("personal.json", alcance.personal), ("administracion.json", alcance.administracion),
            ) if incluido}
            for anio in alcance.cursos:
                documentos.update(cursos[anio])
            guardadas.append(guardar_zip(alcance, motivo, ahora, documentos))
    except (OSError, ErrorCopia) as error:
        for ruta in guardadas:
            try:
                ruta.unlink(missing_ok=True)
            except OSError:
                continue
        raise ErrorCopia("No se pudieron guardar todas las copias. Comprueba el espacio y los permisos de backup/.") from error
    return guardadas


def guardar_zip(alcance, motivo, ahora, documentos):
    raiz = Path(settings.BACKUP_ROOT)
    raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
    destino = raiz / ahora.date().isoformat()
    destino.mkdir(mode=0o700, exist_ok=True)
    if destino.is_symlink():
        raise ErrorCopia("La carpeta de fecha no puede ser un enlace simbólico.")
    ruta = destino / f"{ahora:%Y-%m-%d-%H%M%S}-{alcance.nombre_zip}-{uuid4().hex}.zip"
    manifiesto = {
        "version": VERSION, "alcance": alcance.datos(), "creado": ahora.isoformat(), "motivo": motivo,
        "documentos": {nombre: sha256(contenido).hexdigest() for nombre, contenido in documentos.items()},
    }
    cabecera = serializar(manifiesto)
    if len(cabecera) + sum(map(len, documentos.values())) > MAX_BYTES:
        raise ErrorCopia("Los datos superan el tamaño admitido por copia.")
    with tempfile.NamedTemporaryFile(dir=destino, delete=False) as archivo:
        temporal = Path(archivo.name)
        try:
            with ZipFile(archivo, "w", compression=ZIP_DEFLATED) as zip_copia:
                zip_copia.writestr("manifiesto.json", cabecera)
                for nombre, datos in documentos.items():
                    zip_copia.writestr(nombre, datos)
            archivo.flush()
            os.fsync(archivo.fileno())
            temporal.replace(ruta)
            for directorio in (destino, raiz):
                descriptor = os.open(directorio, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError:
            ruta.unlink(missing_ok=True)
            raise
        finally:
            temporal.unlink(missing_ok=True)
    return ruta


@dataclass(frozen=True)
class Copia:
    dia: str
    nombre: str
    manifiesto: dict

    @property
    def clave(self):
        return f"{self.dia}/{self.nombre}"

    @property
    def alcance(self):
        return alcance_manifiesto(self.manifiesto)

    @property
    def etiqueta(self):
        return self.alcance.etiqueta

    @property
    def periodos(self):
        return ", ".join(f"{anio}/{anio + 1}" for anio in self.alcance.cursos)

    @property
    def creado(self):
        return datetime.fromisoformat(self.manifiesto["creado"])


def esquema_documentos(alcance, version):
    esquema = {}
    if alcance.personal:
        esquema["personal.json"] = PERSONAL.copy()
        if version >= 18:
            esquema["personal.json"]["figuras"] = m.PeriodoCategoria
    if alcance.administracion:
        admin = ADMINISTRACION.copy()
        if version < 27:
            for clave in CATALOGOS_PERSONAL:
                del admin[clave]
        if version < 18:
            del admin["nombramientos"]
        if version < 3:
            del admin["general"]
        if version > 1:
            admin["permisos_ptgas"] = None
        if version < 10:
            del admin["incidencias"]
        if version < 24:
            del admin["campus_upm"]
        if version < 11:
            del admin["escuelas_upm"]
        esquema["administracion.json"] = admin
    for curso in alcance.cursos:
        esquema.update({
            prefijo(curso) + nombre: modelos for nombre, modelos in DOCUMENTOS_CURSO.items()
            if version >= 4 or nombre != "colaboraciones-y-venias.json"
            if version >= 21 or nombre != "trabajos.json"
            if version >= 7 or nombre != "carga-docente.json"
        })
    if version < 17:
        for curso in alcance.cursos:
            esquema[prefijo(curso) + "tutorias.json"] = {"tutorias": m.Tutoria}
    return esquema


def alcance_manifiesto(datos):
    if datos["version"] == 1:
        tipo, cursos = datos["tipo"], datos["cursos"]
        if tipo not in ("todo", "general", "curso") or (tipo == "general" and cursos) or (
            tipo == "curso" and len(cursos) != 1
        ):
            raise ErrorCopia("El alcance de la copia anterior no es válido.")
        return Alcance(tipo != "curso", tipo != "curso", tipo == "todo", tuple(cursos))
    alcance = datos["alcance"]
    if set(alcance) != {"personal", "administracion", "todos_cursos", "cursos"} or not all(
        type(alcance[campo]) is bool for campo in ("personal", "administracion", "todos_cursos")
    ):
        raise ErrorCopia("El alcance de la copia no es válido.")
    if not isinstance(alcance["cursos"], list):
        raise ErrorCopia("La relación de cursos no es válida.")
    return Alcance(alcance["personal"], alcance["administracion"], alcance["todos_cursos"], tuple(alcance["cursos"]))


def validar_manifiesto(datos, dia=None):
    version = datos.get("version") if isinstance(datos, dict) else None
    if type(version) is not int or not 1 <= version <= VERSION:
        raise ErrorCopia("La versión de la copia no es compatible.")
    alcance = alcance_manifiesto(datos)
    cursos = alcance.cursos
    creado = datetime.fromisoformat(datos["creado"])
    if (not (alcance.personal or alcance.administracion or alcance.todos_cursos or cursos)
            or any(type(curso) is not int or not 1 <= curso <= 9998 for curso in cursos)
            or len(cursos) != len(set(cursos)) or creado.utcoffset() is None
            or (dia is not None and creado.date().isoformat() != dia)
            or datos.get("motivo") not in ("manual", "cambio_fase", "restauracion")):
        raise ErrorCopia("El manifiesto de la copia no es válido.")
    esquema = esquema_documentos(alcance, datos["version"])
    documentos = datos["documentos"]
    if not isinstance(documentos, dict) or documentos.keys() != esquema.keys():
        raise ErrorCopia("El contenido de la copia no coincide con su alcance.")
    return esquema


def ruta_copia(dia, nombre):
    try:
        if date.fromisoformat(dia).isoformat() != dia or not NOMBRE.fullmatch(nombre):
            raise ErrorCopia("Copia no encontrada.")
        carpeta = Path(settings.BACKUP_ROOT) / dia
        ruta = carpeta / nombre
        if carpeta.is_symlink() or ruta.is_symlink() or not ruta.is_file() or ruta.stat().st_size > MAX_BYTES:
            raise ErrorCopia("Copia no disponible.")
        return ruta
    except (OSError, ValueError) as error:
        raise ErrorCopia("Copia no disponible.") from error


@contextmanager
def validar_zip(archivo, dia=None):
    try:
        with ZipFile(archivo) as zip_copia:
            entradas = zip_copia.infolist()
            nombres = zip_copia.namelist()
            if len(set(nombres)) != len(nombres) or sum(e.file_size for e in entradas) > MAX_BYTES:
                raise ErrorCopia("El ZIP contiene entradas repetidas o supera el tamaño admitido.")
            if zip_copia.getinfo("manifiesto.json").file_size > 256 * 1024:
                raise ErrorCopia("El manifiesto supera el tamaño admitido.")
            manifiesto = json.loads(zip_copia.read("manifiesto.json"))
            esquema = validar_manifiesto(manifiesto, dia)
            if set(nombres) != {"manifiesto.json", *esquema}:
                raise ErrorCopia("Faltan documentos o hay entradas ajenas a la copia.")
            yield manifiesto, esquema, zip_copia
    except (BadZipFile, OSError, KeyError, ValueError, TypeError, RuntimeError, ErrorCompresion) as error:
        raise ErrorCopia("No se pudo leer el ZIP o su manifiesto.") from error


@contextmanager
def abrir_zip(dia, nombre):
    ruta = ruta_copia(dia, nombre)
    with validar_zip(ruta, dia) as (manifiesto, esquema, zip_copia):
        yield Copia(dia, nombre, manifiesto), esquema, zip_copia


def listar_copias():
    raiz = Path(settings.BACKUP_ROOT)
    if not raiz.exists():
        return [], 0
    copias, invalidas = [], 0
    for carpeta in raiz.iterdir():
        if carpeta.is_dir() and not carpeta.is_symlink():
            for ruta in carpeta.glob("*.zip"):
                try:
                    with abrir_zip(carpeta.name, ruta.name) as (copia, _, __):
                        copias.append(copia)
                except ErrorCopia:
                    invalidas += 1
    return sorted(copias, key=lambda copia: copia.creado, reverse=True), invalidas


def leer_copia(dia, nombre):
    with abrir_zip(dia, nombre) as (copia, esquema, zip_copia):
        return copia, dict(documentos_validados(copia.manifiesto, esquema, zip_copia))


def documentos_validados(manifiesto, esquema, zip_copia):
    for ruta, modelos in esquema.items():
        contenido = zip_copia.read(ruta)
        if sha256(contenido).hexdigest() != manifiesto["documentos"][ruta]:
            raise ErrorCopia(f"El documento {ruta} no coincide con el manifiesto.")
        datos = json.loads(contenido)
        if not isinstance(datos, dict) or datos.keys() != modelos.keys():
            raise ErrorCopia(f"El esquema de {ruta} no coincide con la versión de la copia.")
        for clave, modelo in modelos.items():
            esperados = set(campos(modelo)) if modelo else {"email", "ptgas_autorizado", "ptgas_gestiona_fases"}
            if modelo is m.Persona and manifiesto["version"] >= 27:
                esperados.update(ADSCRIPCIONES)
            if modelo is m.ConfiguracionGeneral and manifiesto["version"] < 28:
                esperados.remove("reparto_docente")
            if modelo is m.Trabajo and manifiesto["version"] < 28:
                esperados.remove("finalizado")
            if modelo is m.Categoria and manifiesto["version"] < 26:
                esperados.remove("tutorias")
            if modelo is m.EscuelaUPM and manifiesto["version"] < 24:
                esperados.remove("campus_id")
            if modelo is m.ConfiguracionGeneral and manifiesto["version"] < 23:
                esperados -= REDUCCIONES_V23
            if modelo is m.Nombramiento and manifiesto["version"] < 22:
                esperados.remove("mandato")
            if manifiesto["version"] < 21:
                esperados -= {m.Categoria: {"maximo", "tras_dos"}, m.Cargo: {"reduccion", "limite"},
                              m.ConfiguracionGeneral: {"modalidad_tft"}, m.FaseCurso: {"ver_tft"}}.get(modelo, set())
            if modelo is m.Persona and manifiesto["version"] > 1:
                esperados -= {"categoria_id", "ptgas_autorizado", "ptgas_gestiona_fases"}
                if manifiesto["version"] < 18:
                    esperados.add("categoria")
            elif modelo is m.Persona:
                esperados.add("categoria_id")
            if modelo is m.PeriodoCategoria:
                esperados.remove("categoria_id")
                esperados.add("categoria")
            if modelo is m.ConfiguracionApiUPM and manifiesto["version"] < 3:
                esperados.add("departamento")
            if manifiesto["version"] < 20:
                if modelo is m.ConfiguracionGeneral:
                    esperados.remove("centro_referencia_id")
                if modelo in (m.GrupoClase, m.FusionDeClase):
                    esperados.remove("centro_id")
            if modelo is m.ConfiguracionGeneral and manifiesto["version"] < 5:
                esperados.difference_update(UMBRALES_GRUPOS)
            if modelo is m.FaseCurso and manifiesto["version"] < 4:
                esperados = (esperados - PERMISOS_AUTORIZACIONES) | PERMISOS_ANUALES_ANTERIORES
            if modelo is m.FaseCurso and manifiesto["version"] < 19:
                esperados.difference_update({"historial_tutorias", "historial_tutorias_admin"})
            if modelo is m.FaseCurso and manifiesto["version"] < 18:
                esperados.add("editar_cargos")
            if modelo is m.FaseCurso and manifiesto["version"] < 17:
                esperados.remove("ver_tutorias")
            if modelo is m.FaseCurso and manifiesto["version"] < 16:
                esperados.remove("publicar_api")
                if manifiesto["version"] == 15:
                    esperados.update(PERMISOS_API_ANTERIORES)
            if modelo is m.Asignatura:
                if manifiesto["version"] < 25:
                    esperados.remove("coordinador_prevision_id")
                if manifiesto["version"] < 14:
                    esperados.remove("reporte_docencia_habilitado")
                if manifiesto["version"] < 13:
                    esperados.remove("responsabilidades_externas")
                if manifiesto["version"] == 4:
                    esperados.add("grupos_docencia")
            if modelo is m.DocenteCurso:
                if manifiesto["version"] < 12:
                    esperados.remove("departamento_upm_id")
                if manifiesto["version"] < 11:
                    esperados.remove("escuela_id")
            if modelo is m.FusionDeClase and manifiesto["version"] < 9:
                esperados.remove("aula")
            if manifiesto["version"] < 8:
                if modelo is m.Curso:
                    esperados.remove("ultima_union")
                if modelo is m.GrupoClase:
                    esperados.remove("nombre_union")
            if not isinstance(datos[clave], list) or any(
                not isinstance(fila, dict) or fila.keys() != esperados for fila in datos[clave]
            ):
                raise ErrorCopia(f"Hay filas con campos inesperados en {ruta}, sección {clave}.")
        yield ruta, datos


def subir_zip(archivo):
    if archivo.size > MAX_BYTES:
        raise ErrorCopia("El ZIP supera el tamaño admitido.")
    raiz = Path(settings.BACKUP_ROOT)
    try:
        with validar_zip(archivo) as (manifiesto, esquema, zip_copia):
            for _ in documentos_validados(manifiesto, esquema, zip_copia):
                pass
        fecha = datetime.fromisoformat(manifiesto["creado"])
        alcance = alcance_manifiesto(manifiesto)
        destino = raiz / fecha.date().isoformat()
        destino.mkdir(mode=0o700, parents=True, exist_ok=True)
        if destino.is_symlink():
            raise ErrorCopia("La carpeta de fecha no puede ser un enlace simbólico.")
        ruta = destino / f"{fecha.date().isoformat()}-{fecha:%H%M%S}-{alcance.nombre_zip}-{uuid4().hex}.zip"
        with tempfile.NamedTemporaryFile(dir=destino, delete=False) as salida:
            temporal = Path(salida.name)
            try:
                for bloque in archivo.chunks():
                    salida.write(bloque)
                salida.flush()
                os.fsync(salida.fileno())
                temporal.replace(ruta)
            finally:
                temporal.unlink(missing_ok=True)
    except OSError as error:
        raise ErrorCopia("No se pudo guardar el ZIP en backup/.") from error
    return ruta
