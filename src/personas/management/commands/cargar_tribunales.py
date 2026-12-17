import json
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from personas.cambios_tribunal import PAPELES, tipos_para
from personas.cursos import asignaturas_coordinadas
from personas.models import Curso, DocenteCurso, MiembroComision, Persona, Tribunal
from personas.seguridad import bloquear_responsabilidades


class Command(BaseCommand):
    help = "Valida y carga las designaciones iniciales de un curso a partir de un JSON revisado."

    def add_arguments(self, parser):
        parser.add_argument("archivo", type=Path)
        parser.add_argument("--aplicar", action="store_true", help="Guardar los datos tras validarlos.")
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument("--historico", action="store_true", help="Cargar un curso anterior con su catálogo y sus docentes históricos.")
        modo.add_argument("--referencia", action="store_true", help="Incluir las designaciones y los docentes de referencia para pruebas.")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            datos = json.loads(options["archivo"].read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CommandError(f"No se puede leer el fichero de designaciones: {error}") from error
        bloquear_responsabilidades()
        historico = options["historico"]
        referencia = options["referencia"]
        tribunales = {(fila["titulacion"], fila["codigo"]): fila for fila in datos["tribunales"]}
        registros = datos.get("historicos", [])
        if historico:
            if not isinstance(datos.get("curso"), int) or not datos.get("catalogo"):
                raise CommandError("La carga histórica necesita un año de inicio y su catálogo.")
            if datos["catalogo"].get("cursoAcademico") != f'{datos["curso"]}/{datos["curso"] + 1}':
                raise CommandError("El catálogo y las designaciones deben pertenecer al mismo curso.")
            curso, _ = Curso.objects.select_for_update().get_or_create(pk=datos["curso"])
            call_command("cargar_catalogo_docente", options["archivo"], stdout=StringIO())
        else:
            if datos.get("historicos") or datos.get("catalogo"):
                raise CommandError("Añade --historico para validar este conjunto histórico.")
            try:
                curso = Curso.objects.select_for_update().get(pk=datos["curso"])
            except Curso.DoesNotExist as error:
                raise CommandError("Crea primero el curso en Administración.") from error
        if referencia:
            suplemento = datos.get("referencia")
            if not suplemento:
                raise CommandError("El fichero no contiene un suplemento de referencia.")
            for fila in suplemento["tribunales"]:
                clave = fila["titulacion"], fila["codigo"]
                tribunales[clave] = {**tribunales.get(clave, {}), **fila}
            registros = suplemento["docentes"]
        if historico or referencia:
            self.preparar_docentes_referencia(curso, tribunales.values(), datos["comision"], registros)

        for externo in datos["externos"]:
            DocenteCurso.objects.get_or_create(
                curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre=externo["nombre"],
                defaults={"departamento": externo["departamento"], "activo": not historico},
            )
        personas = {}
        for docente in DocenteCurso.objects.filter(curso=curso).select_related("persona"):
            elegible = docente.tipo == DocenteCurso.Tipo.EXTERNO or (
                docente.tipo == DocenteCurso.Tipo.INTERNO and docente.persona_id
                and docente.persona.is_active and docente.persona.colectivo == Persona.Colectivo.PROFESORADO
            )
            if historico or referencia or (docente.activo and elegible):
                personas.setdefault(str(docente).casefold(), []).append(docente)

        def resolver(nombre, papel):
            candidatos = [d for d in personas.get(nombre.casefold(), []) if d.tipo in tipos_para(papel)]
            if len(candidatos) != 1:
                raise CommandError(f"{nombre} no identifica a una única persona elegible para {papel}.")
            return candidatos[0]

        fichas = {(f.titulacion.codigo, f.codigo): f for f in asignaturas_coordinadas(curso).select_related("titulacion")}
        altas = 0
        errores = []
        for clave, fila in tribunales.items():
            ficha = fichas.get(clave)
            if ficha is None:
                errores.append(f"{' / '.join(clave)} no es una asignatura coordinada y activa del catálogo.")
                continue
            miembros = {papel: resolver(fila[papel], papel) if fila.get(papel) else None for papel in PAPELES}
            ids = [docente.pk for docente in miembros.values() if docente]
            parcial = (historico or referencia) and bool(ids)
            if (not miembros["coordinador"] and not parcial) or len(ids) != len(set(ids)):
                errores.append(f"{' / '.join(clave)} no tiene coordinación válida o repite una persona.")
                continue
            _, creado = Tribunal.objects.get_or_create(
                curso=curso, codigo=ficha.codigo, titulacion=ficha.titulacion.codigo,
                defaults={"ficha_asignatura": ficha, "asignatura": ficha.nombre, **miembros},
            )
            altas += creado
        if errores:
            raise CommandError("\n".join(errores))

        altas_comision = 0
        for miembro in datos["comision"]:
            docente = resolver(miembro["nombre"], "vocal")
            _, creado = MiembroComision.objects.get_or_create(
                curso=curso, docente=docente, defaults={"funcion": miembro["funcion"]},
            )
            altas_comision += creado
        if not options["aplicar"]:
            transaction.set_rollback(True)
        estado = "Carga aplicada" if options["aplicar"] else "Simulación sin cambios"
        self.stdout.write(f"{estado} en {curso}. Altas de tribunales: {altas}. Altas de Comisión: {altas_comision}.")

    def preparar_docentes_referencia(self, curso, tribunales, comision, registros):
        referenciados = {
            fila[papel].casefold() for fila in tribunales for papel in PAPELES if fila.get(papel)
        } | {miembro["nombre"].casefold() for miembro in comision} | {
            registro["nombre"].casefold() for registro in registros if registro["tipo"] == DocenteCurso.Tipo.INTERNO
        }
        vinculados = set()
        for persona in Persona.objects.filter(colectivo=Persona.Colectivo.PROFESORADO):
            nombre = persona.get_full_name()
            clave = nombre.casefold()
            if clave in referenciados:
                DocenteCurso.objects.get_or_create(curso=curso, persona=persona, defaults={
                    "tipo": DocenteCurso.Tipo.INTERNO, "nombre": nombre, "activo": persona.is_active,
                })
                vinculados.add(clave)
        for registro in registros:
            nombre, tipo = registro["nombre"], registro["tipo"]
            if tipo not in (DocenteCurso.Tipo.INTERNO, DocenteCurso.Tipo.PRE, DocenteCurso.Tipo.POST, DocenteCurso.Tipo.VENIA):
                raise CommandError(f"Modalidad histórica desconocida para {nombre}.")
            if tipo == DocenteCurso.Tipo.INTERNO and nombre.casefold() in vinculados:
                continue
            DocenteCurso.objects.get_or_create(curso=curso, tipo=tipo, nombre=nombre, persona=None, defaults={
                "activo": False, "departamento": registro.get("departamento", ""),
            })
