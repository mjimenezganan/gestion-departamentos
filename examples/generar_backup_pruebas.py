"""Genera el ZIP de demostración en una base SQLite en memoria."""

import os
import shutil
import sys
from datetime import time
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings

RAIZ = Path(__file__).resolve().parents[1]
CURSOS = {2025: "solo-lectura", 2026: "definicion-coordinadores", 2027: "carga-docente"}
ZIP = RAIZ / "examples" / "backup-prueba-completo.zip"


def materia(m, plan, codigo, nombre, periodo, grupos, *, excluido=None):
    periodos = [{"codigo_grupo": grupo, "nombre_grupo": f"Grupo {grupo}", "idioma": "es"} for grupo in grupos]
    if excluido:
        periodos.append({"codigo_grupo": excluido, "nombre_grupo": "Prácticas", "excluido": True})
    return m.Asignatura.objects.create(
        titulacion=plan, codigo=codigo, nombre=nombre, departamento_responsable="D470", ects=6,
        tipo_asignatura="OB", idiomas="Español", curso_plan="3", imparticion={periodo: periodos},
    )


def clase(m, curso, matriculas, aula, *, union="", desdoble=0):
    periodo = matriculas[0][0].periodos[0]
    grupo = m.GrupoClase.objects.create(
        curso=curso, periodo=periodo, aula=aula, nombre_union=union, subgrupos=desdoble,
        horas_subgrupo=12 if desdoble else 0,
    )
    for ficha, codigo in matriculas:
        m.MatriculaEnClase.objects.create(clase=grupo, asignatura=ficha, periodo=periodo, codigo=codigo)
    return grupo


def sembrar(m):
    from personas.calculo_docente import validar_carga

    call_command("cargar_personas", str(RAIZ / "src/operacion/personas-pruebas.json"), verbosity=0)
    direccion = m.Persona.objects.get(email="direccion.pruebas@upm.es")
    secretaria = m.Persona.objects.get(email="secretaria.pruebas@upm.es")
    coordinacion = m.Persona.objects.get(email="docente.pruebas@upm.es")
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
        for persona in (direccion, secretaria, coordinacion, baja):
            internos[persona], _ = m.DocenteCurso.objects.get_or_create(
                curso=curso, persona=persona, defaults={
                    "tipo": "interno", "nombre": persona.get_full_name(), "activo": persona.is_active,
                },
            )
            if persona.is_active:
                for dia in (2, 4):
                    m.Tutoria.objects.create(curso=curso, persona=persona, dia=dia, inicio=time(10), fin=time(13))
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
        redes = materia(m, grado, "DE101", "Redes de sistemas", "1S", ("4F1M", "5S2T-B"))
        redes_pars = materia(m, recorrido, "DE201", "Redes de sistemas para el PARS", "1S",
                             ("4F1MPARS", "5S2T-BPARS"))
        proyectos = materia(m, master, "DE301", "Proyectos de sistemas", "2S", ("1",), excluido="P2S")
        fichas = [redes, redes_pars, proyectos]
        if anio < 2027:
            fichas.append(materia(m, grado, "DE102", "Sistemas heredados", "1S", ("4F1M",)))
        if anio >= 2026:
            fichas.append(materia(m, grado, "DE103", "Observabilidad de servicios", "2S", ("4F1M",)))
        for ficha in fichas:
            vocal = internos[baja if anio == 2025 else secretaria] if ficha == redes and anio != 2026 else externo
            tribunal = m.Tribunal.objects.create(
                curso=curso, ficha_asignatura=ficha, codigo=ficha.codigo, asignatura=ficha.nombre,
                titulacion=ficha.titulacion.codigo, coordinador=internos[coordinacion],
                secretario=internos[secretaria if vocal != internos[secretaria] else direccion],
                vocal=vocal, suplente=internos[direccion] if ficha != redes and ficha.codigo != "DE103" else None,
            )
            if ficha == redes and anio == 2026:
                m.CambioTribunal.objects.create(
                    tribunal=tribunal, autor=coordinacion, cambios={
                        "vocal": {"etiqueta": "Vocal", "anterior": {"id": vocal.pk, "nombre": str(vocal)},
                                  "nuevo": {"id": internos[direccion].pk, "nombre": str(direccion)}},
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

        destino = clase(m, curso, [(redes, "4F1M"), (redes_pars, "4F1MPARS")], "LAB-DE01",
                        union="Redes de sistemas union-01", desdoble=2)
        origen = clase(m, curso, [(redes, "5S2T-B"), (redes_pars, "5S2T-BPARS")], "LAB-DE02",
                       union="Redes de sistemas union-02")
        curso.ultima_union = 2
        curso.save(update_fields=["ultima_union"])
        m.FusionDeClase.objects.create(origen=origen, destino=destino, semana=5, aula="LAB-DE03")
        laboratorio = clase(m, curso, [(proyectos, "1")], "LAB-DE04")
        docente_subgrupos = internos[secretaria]
        for grupo, docente, subgrupo, horas in (
            (destino, internos[coordinacion], 0, 42), (destino, docente_subgrupos, 1, 12),
            (destino, externo, 2, 12), (origen, internos[coordinacion], 0, 12),
            (laboratorio, docente_subgrupos, 0, 42), (laboratorio, autorizaciones["pre"], 0, 12),
        ):
            m.HorasDeClase.objects.create(clase=grupo, docente=docente, subgrupo=subgrupo, horas=horas)
        validar_carga(curso, (destino.pk, origen.pk, laboratorio.pk))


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
