from django.db import migrations, models
from django.db.models import F


DESCRIPCION_ANTERIOR = (
    "Cierra las propuestas de tribunales para el profesorado y habilita la edición de la futura herramienta de carga docente."
)
DESCRIPCION_NUEVA = (
    "Cierra las propuestas de tribunales para el profesorado y permite configurar la edición de carga docente "
    "por semestre y para asignaturas anuales o indeterminadas."
)


def separar_permisos(apps, schema_editor):
    fases = apps.get_model("personas", "FaseCurso").objects.using(schema_editor.connection.alias)
    fases.update(
        editar_docencia_s1=F("editar_docencia_anual_indeterminada"),
        editar_docencia_s2=F("editar_docencia_anual_indeterminada"),
        administrar_docencia_s1=F("administrar_docencia_anual_indeterminada"),
        administrar_docencia_s2=F("administrar_docencia_anual_indeterminada"),
    )
    fases.filter(pk="carga-docente", descripcion=DESCRIPCION_ANTERIOR).update(descripcion=DESCRIPCION_NUEVA)


def restaurar_descripcion(apps, schema_editor):
    fases = apps.get_model("personas", "FaseCurso").objects.using(schema_editor.connection.alias)
    fases.filter(pk="carga-docente", descripcion=DESCRIPCION_NUEVA).update(descripcion=DESCRIPCION_ANTERIOR)


class Migration(migrations.Migration):
    dependencies = [("personas", "0012_fases_configurables")]

    operations = [
        migrations.RenameField(
            model_name="fasecurso", old_name="editar_docencia", new_name="editar_docencia_anual_indeterminada",
        ),
        migrations.RenameField(
            model_name="fasecurso", old_name="administrar_docencia", new_name="administrar_docencia_anual_indeterminada",
        ),
        migrations.AlterField(
            model_name="fasecurso", name="editar_docencia_anual_indeterminada",
            field=models.BooleanField("Editar carga docente anual o indeterminada", default=False),
        ),
        migrations.AlterField(
            model_name="fasecurso", name="administrar_docencia_anual_indeterminada",
            field=models.BooleanField("Gestionar carga docente anual o indeterminada", default=False),
        ),
        migrations.AddField(
            model_name="fasecurso", name="editar_docencia_s1",
            field=models.BooleanField("Editar carga docente del primer semestre", default=False),
        ),
        migrations.AddField(
            model_name="fasecurso", name="editar_docencia_s2",
            field=models.BooleanField("Editar carga docente del segundo semestre", default=False),
        ),
        migrations.AddField(
            model_name="fasecurso", name="administrar_docencia_s1",
            field=models.BooleanField("Gestionar carga docente del primer semestre", default=False),
        ),
        migrations.AddField(
            model_name="fasecurso", name="administrar_docencia_s2",
            field=models.BooleanField("Gestionar carga docente del segundo semestre", default=False),
        ),
        migrations.RunPython(separar_permisos, restaurar_descripcion),
    ]
