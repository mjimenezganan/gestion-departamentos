"""Conversión común a la migración 0030 y las copias anteriores al formato 18."""

from datetime import date

DIRECTIVOS = {
    "director_departamento": "Director de Departamento",
    "secretario_academico_departamento": "Secretario de Departamento",
}


def iniciar_cargos(apps):
    cargo = apps.get_model("personas", "Cargo")
    roles = apps.get_model("personas", "Responsabilidad")
    periodos = apps.get_model("personas", "Nombramiento")
    anuales = apps.get_model("personas", "CargoAnual")
    for codigo, nombre in DIRECTIVOS.items():
        cargo.objects.update_or_create(pk=codigo, defaults={"nombre": nombre})
        rol = roles.objects.filter(pk=codigo).first()
        if rol and rol.titular_id:
            periodos.objects.create(persona_id=rol.titular_id, cargo_id=codigo)
    ultimo = apps.get_model("personas", "Curso").objects.order_by("-inicio").first()
    for fila in anuales.objects.exclude(cargo_id__in=DIRECTIVOS).order_by("curso_id"):
        actual = fila.curso_id == ultimo.pk
        periodos.objects.create(
            persona_id=fila.persona_id, cargo_id=fila.cargo_id, inicio=date(fila.curso_id, 9, 1),
            fin=None if actual else date(fila.curso_id + 1, 8, 30),
        )
