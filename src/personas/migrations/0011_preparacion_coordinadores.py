import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F


def separar_fases(apps, schema_editor):
    fases = apps.get_model("personas", "FaseCurso").objects.using(schema_editor.connection.alias)
    definicion = fases.get(pk="definicion-coordinadores")
    fases.filter(orden__gte=definicion.orden).update(orden=F("orden") + 1)
    fases.create(
        codigo="preparacion-coordinadores", nombre="Preparación de coordinadores", orden=definicion.orden,
        ver_asignaturas=definicion.ver_asignaturas, editar_asignaturas=True, editar_tribunales=True,
        copiar_tribunales=True, editar_cargos=definicion.editar_cargos,
        editar_tutorias=definicion.editar_tutorias, administrar_tutorias=definicion.administrar_tutorias,
    )
    fases.filter(pk=definicion.pk).update(nombre="Definición de tribunales", copiar_tribunales=False)


def unir_fases(apps, schema_editor):
    alias = schema_editor.connection.alias
    fases = apps.get_model("personas", "FaseCurso").objects.using(alias)
    preparacion = fases.get(pk="preparacion-coordinadores")
    apps.get_model("personas", "Curso").objects.using(alias).filter(fase=preparacion).update(
        fase="definicion-coordinadores",
    )
    preparacion.delete(using=alias)
    fases.filter(orden__gt=preparacion.orden).update(orden=F("orden") - 1)
    fases.filter(pk="definicion-coordinadores").update(nombre="Definición de coordinadores", copiar_tribunales=True)


class Migration(migrations.Migration):
    dependencies = [("personas", "0010_ects_asignatura")]
    operations = [
        migrations.RunPython(separar_fases, unir_fases),
        migrations.AlterField(
            model_name="tribunal",
            name="coordinador",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="coordina", to="personas.docentecurso"),
        ),
    ]
