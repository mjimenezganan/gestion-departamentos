from django.db import migrations


def crear_responsabilidades(apps, schema_editor):
    modelo = apps.get_model("personas", "Responsabilidad")
    modelo.objects.get_or_create(tipo="director_departamento")
    modelo.objects.get_or_create(tipo="secretario_academico_departamento")


class Migration(migrations.Migration):
    dependencies = [("personas", "0001_initial")]
    operations = [migrations.RunPython(crear_responsabilidades, migrations.RunPython.noop)]
