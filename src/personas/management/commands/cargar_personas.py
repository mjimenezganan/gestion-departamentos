import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from personas.forms import correo_upm
from personas.mead_catalogo import maximos_iniciales, nombre_figura
from personas.models import Area, Auditoria, Cargo, Nombramiento, PeriodoCategoria, Categoria, Curso, DocenteCurso, Persona, Responsabilidad
from personas.seguridad import auditar, bloquear_responsabilidades


class Command(BaseCommand):
    help = "Carga el registro inicial sin modificar cuentas o responsabilidades ya configuradas."

    def add_arguments(self, parser):
        parser.add_argument("archivo", nargs="?", type=str)
        parser.add_argument("--solo-inicial", action="store_true", help="Omitir la carga si ya se inicializó el personal.")
        parser.add_argument("--actualizar-despachos", action="store_true",
                            help="Aplica los despachos indicados en el JSON a los docentes ya registrados.")

    @transaction.atomic
    def handle(self, *args, **options):
        from pathlib import Path

        archivo = Path(options["archivo"]) if options["archivo"] else settings.ROOT / "datos-privados" / "profesorado-inicial.json"
        with archivo.open(encoding="utf-8") as entrada:
            data = json.load(entrada)
        roles = bloquear_responsabilidades()
        if options["solo_inicial"] and (Persona.objects.filter(cuenta_administrativa=False).exists()
                                       or Auditoria.objects.filter(accion="eliminar_persona").exists()):
            self.stdout.write("Se conserva el registro de personal existente.")
            return
        curso = Curso.objects.get(pk=2026)
        if set(roles) != set(Responsabilidad.Tipo.values):
            raise CommandError("Ejecuta migrate para inicializar las responsabilidades.")
        for codigo, datos in data["areasConocimiento"].items():
            Area.objects.get_or_create(codigo=codigo, defaults={"nombre": datos["nombre"]})
        for codigo, datos in data["cargosPosibles"].items():
            if codigo in roles:
                Cargo.objects.filter(pk=codigo, anexo="").update(
                    anexo=datos.get("anexo", ""), apartado=datos.get("apartado", ""),
                )
            Cargo.objects.get_or_create(codigo=codigo, defaults={
                "nombre": datos["nombre"], "anexo": datos.get("anexo", ""), "apartado": datos.get("apartado", ""),
            })
        creadas = 0
        despachos_actualizados = 0
        for origen, colectivo in (("profesorado", Persona.Colectivo.PROFESORADO), ("ptgas", Persona.Colectivo.PTGAS)):
            for registro in data[origen]:
                email = correo_upm(registro["emailUpm"])
                categoria = None
                if registro.get("categoria"):
                    nombre = nombre_figura(registro["categoria"])
                    maximo, tras_dos = maximos_iniciales(nombre)
                    categoria, _ = Categoria.objects.get_or_create(
                        nombre=nombre, defaults={"maximo": maximo, "tras_dos": tras_dos})
                coincidencias = list(Persona.objects.select_for_update().filter(Q(email=email) | Q(username=email))[:2])
                if len(coincidencias) > 1:
                    raise CommandError(f"El correo y el usuario de la ficha {registro['nombreCompleto']} coinciden con cuentas distintas.")
                despacho = registro.get("despacho", "").strip() if colectivo == Persona.Colectivo.PROFESORADO else ""
                if len(despacho) > Persona._meta.get_field("despacho").max_length:
                    raise CommandError(f"El despacho de {registro['nombreCompleto']} supera la longitud admitida.")
                if coincidencias:
                    persona = coincidencias[0]
                    if persona.cuenta_administrativa:
                        raise CommandError("El correo de la ficha pertenece a una cuenta independiente.")
                    if (options["actualizar_despachos"] and despacho and persona.despacho != despacho
                            and persona.colectivo == Persona.Colectivo.PROFESORADO):
                        persona.despacho = despacho
                        persona.save(update_fields=["despacho"])
                        auditar(None, persona, "cargar_despacho")
                        despachos_actualizados += 1
                    continue
                persona = Persona.objects.create_user(
                    username=email, email=email, first_name=registro["nombre"], last_name=registro["apellidos"],
                    colectivo=colectivo, area_id=registro.get("codigoArea"), despacho=despacho,
                    ptgas_autorizado=colectivo == Persona.Colectivo.PTGAS,
                )
                if categoria:
                    PeriodoCategoria.objects.create(persona=persona, categoria=categoria)
                if colectivo == Persona.Colectivo.PROFESORADO:
                    DocenteCurso.objects.create(curso=curso, persona=persona, nombre=persona.get_full_name(),
                                                tipo=DocenteCurso.Tipo.INTERNO)
                for codigo in registro["cargos"]:
                    if codigo in roles:
                        if roles[codigo].titular_id is None and colectivo == Persona.Colectivo.PROFESORADO:
                            Nombramiento.objects.create(persona=persona, cargo_id=codigo, mandato=True)
                            roles[codigo].titular = persona
                            roles[codigo].save(update_fields=["titular"])
                    else:
                        Nombramiento.objects.create(persona=persona, cargo_id=codigo)
                auditar(None, persona, "carga_inicial")
                creadas += 1
        self.stdout.write(self.style.SUCCESS(f"Personas incorporadas: {creadas}."))
        if options["actualizar_despachos"]:
            self.stdout.write(self.style.SUCCESS(f"Despachos actualizados: {despachos_actualizados}."))
