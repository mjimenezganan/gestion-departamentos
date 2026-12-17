from django.db import migrations, models

from personas.exclusiones_matricula import excluir_grupos_iniciales


def aplicar_exclusiones(apps, schema_editor):
    asignaturas = apps.get_model("personas", "Asignatura").objects.using(schema_editor.connection.alias)
    cambios = [
        ficha for ficha in asignaturas.select_related("titulacion")
        if excluir_grupos_iniciales(ficha.imparticion, ficha.titulacion.codigo)
    ]
    asignaturas.bulk_update(cambios, ["imparticion"], batch_size=200)


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0015_solicitudes_docentes'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='asignatura',
            name='grupos_docencia',
        ),
        migrations.AddField(
            model_name='configuraciongeneral',
            name='max_grupos_grado',
            field=models.PositiveSmallIntegerField(default=5, verbose_name='Máximo de grupos sin aviso en grado'),
        ),
        migrations.AddField(
            model_name='configuraciongeneral',
            name='max_grupos_master',
            field=models.PositiveSmallIntegerField(default=1, verbose_name='Máximo de grupos sin aviso en máster'),
        ),
        migrations.RunPython(aplicar_exclusiones, migrations.RunPython.noop),
    ]
