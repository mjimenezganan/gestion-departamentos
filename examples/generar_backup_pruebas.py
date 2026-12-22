"""Genera el ZIP de demostración en una base SQLite en memoria."""

import os
import shutil
import sys
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

RAIZ = Path(__file__).resolve().parents[1]
CURSOS = {2025: "solo-lectura", 2026: "definicion-coordinadores", 2027: "carga-docente"}
ZIP = RAIZ / "examples" / "backup-prueba-completo.zip"


def materia(m, plan, codigo, nombre, periodo, grupos, *, excluido=None, departamento="D470", **datos):
    periodos = [{"codigo_grupo": grupo, "nombre_grupo": f"Grupo {grupo}", "idioma": "es"} for grupo in grupos]
    if excluido:
        periodos.append({"codigo_grupo": excluido, "nombre_grupo": "Prácticas", "excluido": True})
    return m.Asignatura.objects.create(
        titulacion=plan, codigo=codigo, nombre=nombre, departamento_responsable=departamento, ects=6,
        tipo_asignatura="OB", idiomas="Español", curso_plan="3", imparticion={periodo: periodos}, **datos,
    )


def clase(m, curso, matriculas, aula, *, union="", desdoble=0, centro=None):
    periodo = matriculas[0][0].periodos[0]
    grupo = m.GrupoClase.objects.create(
        curso=curso, periodo=periodo, aula=aula, centro_id=centro, nombre_union=union, subgrupos=desdoble,
        horas_subgrupo=12 if desdoble else 0,
    )
    for ficha, codigo in matriculas:
        m.MatriculaEnClase.objects.create(clase=grupo, asignatura=ficha, periodo=periodo, codigo=codigo)
    return grupo


def preparar_personal(m, direccion, secretaria, coordinacion):
    from personas.mead_catalogo import AYUDANTE_DOCTOR, PREDOCTORAL

    correo = "predoctoral.pruebas@upm.es"
    predoctoral = m.Persona.objects.create_user(username=correo, email=correo, first_name="Predoctoral",
                                               last_name="de Pruebas", area=direccion.area)
    m.PeriodoCategoria.objects.create(persona=predoctoral, categoria=m.Categoria.objects.get(nombre=PREDOCTORAL),
                                       inicio=date(2025, 9, 1))
    # La figura LOU cambia de máximo durante el curso 2026/27.
    coordinacion.periodocategoria_set.update(categoria=m.Categoria.objects.get(nombre=AYUDANTE_DOCTOR + " (LOU)"),
                                             inicio=date(2025, 1, 1))
    for i, (persona, unidad, grupo, gasto) in enumerate((
        (direccion, "Sistemas", "Redes", "Sistemas"),
        (secretaria, "Análisis Numérico", "Numérico", "Análisis Numérico"),
        (coordinacion, "Programación", "Compiladores", "Ingeniería de Software"),
        (predoctoral, "Ingeniería de Software", "IngSW", "Programación"),
    ), start=1):
        persona.unidad_docente = m.UnidadDocente.objects.get(nombre=unidad)
        persona.grupo = m.GrupoDepartamento.objects.get(nombre=grupo)
        persona.unidad_gasto = m.UnidadGasto.objects.get(nombre=gasto)
        persona.despacho = f"DE-{i:02}"
        persona.save(update_fields=["unidad_docente", "grupo", "unidad_gasto", "despacho"])
    for persona, cargo in ((coordinacion, "coordinador_pie"), (secretaria, "participante_pie_financiacion_externa")):
        m.Nombramiento.objects.create(persona=persona, cargo_id=cargo, inicio=date(2026, 9, 1), fin=date(2027, 8, 31))
    return predoctoral


def horarios(m, curso, persona, horas):
    if not horas:
        return
    for dia, duracion in ((2, horas // 2), (4, horas - horas // 2)):
        m.Tutoria.objects.create(curso=curso, persona=persona, dia=dia, inicio=time(10), fin=time(10 + duracion))
    if curso.pk == 2026:
        m.VersionHorario.objects.create(
            curso=curso, persona=persona, cambio=timezone.make_aware(datetime(2026, 10, 5, 12)),
            tramos=[[1, "09:00:00", "11:00:00"], [3, "09:00:00", "11:00:00"]],
        )


def trabajos(m, curso, grado, master, direccion, secretaria, coordinacion):
    # Se usa el código del plan para mantener la asociación al restaurar la copia.
    for numero, (plan, titulo, tutor, cotutor, aprobado, ausente) in enumerate((
        (grado, "Monitor de redes", coordinacion, None, True, False),
        (grado, "Intérprete de expresiones", coordinacion, direccion, True, False),
        (grado, "Pruebas de aplicaciones web", coordinacion, None, False, False),
        (grado, "Mapa de servicios", secretaria, None, True, True),
        (master, "Planificación de sistemas distribuidos", secretaria, coordinacion, True, False),
    ), start=1):
        m.Trabajo.objects.create(
            curso=curso, modalidad="real", alumno=f"Estudiante {curso.pk}-{numero}", titulo=titulo,
            titulacion=plan.codigo, ects=12 if plan == grado else 24, tutor=tutor, cotutor=cotutor,
            aprobado=aprobado, finalizado=numero in (1, 5), no_presentado=ausente, bloqueado=ausente,
        )
    m.Trabajo.objects.create(curso=curso, modalidad="upm", alumno=f"Estudiante Apolo {curso.pk - 1}",
                             titulo="Análisis de trazas", titulacion=grado.codigo, ects=12,
                             director=direccion.get_full_name(), tutor=direccion)
    m.Trabajo.objects.create(curso=curso, modalidad="upm", alumno=f"Pendiente de asociar {curso.pk - 1}",
                             titulo="Diseño de interfaces", titulacion=grado.codigo, ects=12,
                             director="Docente sin asociar de Pruebas")
    for numero, mes in enumerate((9, 12), start=1):
        m.Trabajo.objects.create(curso=curso, modalidad="tesis", alumno=f"Doctorando {curso.pk}-{numero}",
                                 titulo=f"Modelos de computación {numero}", tutor=coordinacion,
                                 inicio=date(curso.pk, mes, 1), fin=date(curso.pk + 1, 8, 31))


def prevision_externa(m, curso, grado, responsable, apoyo):
    compartida = materia(
        m, grado, "DE401", "Computación interdisciplinar", "2S", ("A", "B"), coordinada=False,
        departamento="D520", departamentos_participantes=["D470"], responsabilidad=50,
        responsabilidades_externas={"D520": "50"}, coordinador_prevision=responsable,
    )
    materia(m, grado, "DE402", "Fundamentos de electrónica", "1S", ("1",), coordinada=False,
            departamento="D540", responsabilidad=0, responsabilidades_externas={"D540": "100"})
    for codigo, docente in (("A", responsable), ("B", apoyo)):
        grupo = clase(m, curso, [(compartida, codigo)], f"SUR-{codigo}", centro="ETSISI")
        m.HorasDeClase.objects.create(clase=grupo, docente=docente, horas=18)


def sembrar(m):
    from personas.calculo_docente import validar_carga

    call_command("cargar_personas", str(RAIZ / "src/operacion/personas-pruebas.json"), verbosity=0)
    direccion = m.Persona.objects.get(email="direccion.pruebas@upm.es")
    secretaria = m.Persona.objects.get(email="secretaria.pruebas@upm.es")
    coordinacion = m.Persona.objects.get(email="docente.pruebas@upm.es")
    predoctoral = preparar_personal(m, direccion, secretaria, coordinacion)
    m.ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"modalidad_tft": "real"})
    m.FaseCurso.objects.filter(pk__in=["definicion-coordinadores", "carga-docente"]).update(ver_tft=True)
    baja = m.Persona.objects.create_user(
        username="baja.gestion.docencia.pruebas@upm.es", email="baja.gestion.docencia.pruebas@upm.es",
        first_name="Docente de baja", last_name="de Pruebas",
        area=direccion.area, is_active=False,
    )
    m.PeriodoCategoria.objects.create(persona=baja, categoria=direccion.categoria)
    m.Incidencia.objects.create(autor=coordinacion, autor_nombre=coordinacion.get_full_name(),
                                titulo="Incidencia de demostración", texto="Ejemplo de mensaje para Administración.")
    for anio, fase in CURSOS.items():
        curso, _ = m.Curso.objects.update_or_create(pk=anio, defaults={"fase_id": fase, "tribunales_preparados": True})
        internos = {}
        registradas = {direccion: 6, secretaria: 6, coordinacion: 6, predoctoral: 4}
        if anio == 2026:
            registradas.update({direccion: 7, secretaria: 5, predoctoral: 0})
        for persona in (direccion, secretaria, coordinacion, predoctoral, baja):
            internos[persona], _ = m.DocenteCurso.objects.get_or_create(
                curso=curso, persona=persona, defaults={
                    "tipo": "interno", "nombre": persona.get_full_name(), "activo": persona.is_active,
                },
            )
            if persona.is_active:
                horarios(m, curso, persona, registradas[persona])
        externo = m.DocenteCurso.objects.create(
            curso=curso, tipo="externo", nombre="Docente externo de Pruebas", escuela_id="ETSIT",
            departamento_upm_id="D520",
        )
        for funcion, docente in zip(("Presidente", "Secretario", "Vocal", "Suplente"),
                                    (internos[direccion], internos[secretaria], internos[coordinacion], externo)):
            m.MiembroComision.objects.create(curso=curso, docente=docente, funcion=funcion)

        grado = m.Titulacion.objects.create(curso=curso, codigo="10DE", acronimo="GDS",
                                            nombre="Grado de demostración en Sistemas")
        recorrido = m.Titulacion.objects.create(curso=curso, codigo="10DP", acronimo="PARS-DS",
                                                nombre="Recorrido sucesivo de demostración en Sistemas")
        master = m.Titulacion.objects.create(curso=curso, codigo="09DE", acronimo="MDS",
                                             nombre="Máster de demostración en Sistemas")
        trabajos(m, curso, grado, master, direccion, secretaria, coordinacion)
        responsable = internos[direccion if anio == 2025 else coordinacion]
        prevision_externa(m, curso, grado, responsable, internos[secretaria])
        redes = materia(m, grado, "DE101", "Redes de sistemas", "1S", ("4F1M", "5S2T-B"))
        redes_pars = materia(m, recorrido, "DE201", "Redes de sistemas para el PARS", "1S",
                             ("4F1MPARS", "5S2T-BPARS"))
        proyectos = materia(m, master, "DE301", "Proyectos de sistemas", "2S", ("1",), excluido="P2S")
        fichas = [redes, redes_pars, proyectos]
        if anio < 2027:
            fichas.append(materia(m, grado, "DE102", "Sistemas heredados", "1S", ("4F1M",),
                                  reporte_docencia_habilitado=False))
        if anio >= 2026:
            observabilidad = materia(m, grado, "DE103", "Observabilidad de servicios", "2S", ("4F1M", "4F2T"))
            fichas.append(observabilidad)
        for ficha in fichas:
            vocal = internos[baja if anio == 2025 else secretaria] if ficha == redes and anio != 2026 else externo
            tribunal = m.Tribunal.objects.create(
                curso=curso, ficha_asignatura=ficha, codigo=ficha.codigo, asignatura=ficha.nombre,
                titulacion=ficha.titulacion.codigo,
                coordinador=internos[direccion if ficha.codigo == "DE103" else coordinacion],
                secretario=internos[secretaria if vocal != internos[secretaria] else direccion],
                vocal=vocal, suplente=None if ficha.codigo == "DE103" else internos[predoctoral],
            )
            if ficha == redes and anio == 2026:
                m.CambioTribunal.objects.create(
                    tribunal=tribunal, autor=coordinacion, cambios={
                        "vocal": {"etiqueta": "Vocal", "anterior": {"id": vocal.pk, "nombre": str(vocal)},
                                  "nuevo": {"id": internos[direccion].pk, "nombre": direccion.get_full_name()}},
                    },
                )

        autorizaciones = {}
        for tipo, nombre, estado in (("pre", "Colaboración predoctoral", "upm"),
                                      ("post", "Colaboración posdoctoral", "departamento"),
                                      ("venia", "Venia docendi", "solicitada")):
            beneficiario = m.DocenteCurso.objects.create(curso=curso, tipo=tipo, nombre=f"{nombre} de Pruebas")
            m.SolicitudDocente.objects.create(asignatura=proyectos, autor=coordinacion,
                                             beneficiario=beneficiario, horas=12, estado=estado)
            autorizaciones[tipo] = beneficiario

        if anio >= 2026:
            # Una venia aprobada tras una primera solicitud denegada. El otro grupo queda sin carga.
            for estado in ("denegada", "upm"):
                m.SolicitudDocente.objects.create(asignatura=observabilidad, autor=direccion,
                                                 beneficiario=autorizaciones["venia"], horas=6, estado=estado)
            clase_manana = clase(m, curso, [(observabilidad, "4F1M")], "LAB-DE05")
            m.HorasDeClase.objects.create(clase=clase_manana, docente=internos[direccion], horas=48)
            m.HorasDeClase.objects.create(clase=clase_manana, docente=autorizaciones["venia"], horas=6)

        destino = clase(m, curso, [(redes, "4F1M"), (redes_pars, "4F1MPARS")], "LAB-DE01",
                        union="Redes de sistemas union-01", desdoble=2)
        origen = clase(m, curso, [(redes, "5S2T-B"), (redes_pars, "5S2T-BPARS")], "LAB-DE02",
                       union="Redes de sistemas union-02")
        curso.ultima_union = 2
        curso.save(update_fields=["ultima_union"])
        m.FusionDeClase.objects.create(origen=origen, destino=destino, semana=5, aula="LAB-DE03", centro_id="ETSISI")
        laboratorio = clase(m, curso, [(proyectos, "1")], "LAB-DE04")
        docente_subgrupos = internos[secretaria]
        for grupo, docente, subgrupo, horas in (
            (destino, internos[coordinacion], 0, 42), (destino, docente_subgrupos, 1, 12),
            (destino, externo, 2, 12), (origen, internos[coordinacion], 0, 12),
            (laboratorio, docente_subgrupos, 0, 30), (laboratorio, internos[predoctoral], 0, 12),
            (laboratorio, autorizaciones["pre"], 0, 12),
        ):
            m.HorasDeClase.objects.create(clase=grupo, docente=docente, subgrupo=subgrupo, horas=horas)
        validar_carga(curso, m.GrupoClase.objects.filter(curso=curso).values_list("pk", flat=True))

    # La fecha de creación del ZIP puede cambiar sin alterar los documentos de prueba.
    m.Auditoria.objects.filter(accion="carga_inicial").update(fecha=timezone.make_aware(datetime(2025, 9, 1, 9)))
    m.Incidencia.objects.update(fecha=timezone.make_aware(datetime(2026, 10, 7, 11)))
    m.CambioTribunal.objects.update(fecha=timezone.make_aware(datetime(2026, 10, 8, 12)))


def main():
    sys.path.insert(0, str(RAIZ / "src"))
    os.environ.update(DJANGO_SETTINGS_MODULE="gestion.settings", DLSIIS_ENV="development",
                      DLSIIS_BASE_URL="http://localhost:8000", DLSIIS_MYSQL_HOST="")
    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
    django.setup()
    from django.db import transaction
    from personas import models
    from personas.copias import TODO, crear_copias

    call_command("migrate", interactive=False, verbosity=0)
    sembrar(models)
    with TemporaryDirectory(dir=ZIP.parent) as temporal, override_settings(BACKUP_ROOT=Path(temporal)):
        with transaction.atomic():
            ruta, = crear_copias([TODO])
        shutil.copyfile(ruta, ZIP)
    print(f"Copia creada en {ZIP.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
