from django.db import migrations, models
from django.db.models import F

from personas.fases_por_defecto import FASES_V1


def actualizar_fases(apps, schema_editor):
    alias = schema_editor.connection.alias
    fases = apps.get_model("personas", "FaseCurso").objects.using(alias)
    cursos = apps.get_model("personas", "Curso").objects.using(alias)
    preparacion = fases.filter(pk="preparacion-coordinadores").first()
    if preparacion:
        cursos.filter(fase=preparacion).update(fase_id="edicion-asignaturas")
        fases.filter(pk="edicion-asignaturas").update(copiar_tribunales=preparacion.copiar_tribunales)
        fases.filter(orden__gt=preparacion.orden).update(orden=F("orden") - 1)
        preparacion.delete(using=alias)
    for codigo, datos in FASES_V1.items():
        fases.filter(pk=codigo, descripcion="").update(descripcion=datos["descripcion"])


class Migration(migrations.Migration):
    dependencies = [("personas", "0011_preparacion_coordinadores")]
    operations = [
        migrations.AddField(
            model_name="fasecurso", name="descripcion",
            field=models.CharField("Descripción", max_length=280, blank=True),
        ),
        migrations.RunPython(actualizar_fases),
    ]
