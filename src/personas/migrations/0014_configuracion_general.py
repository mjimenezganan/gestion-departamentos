import django.core.validators
from django.db import migrations, models


def trasladar_codigo(apps, schema_editor):
    using = schema_editor.connection.alias
    apiupm = apps.get_model("personas", "ConfiguracionApiUPM").objects.using(using).filter(pk=1).first()
    general = apps.get_model("personas", "ConfiguracionGeneral").objects.using(using)
    if apiupm:
        general.create(pk=1, codigo_departamento=apiupm.departamento)
    else:
        general.create(pk=1)


def devolver_codigo(apps, schema_editor):
    using = schema_editor.connection.alias
    general = apps.get_model("personas", "ConfiguracionGeneral").objects.using(using).filter(pk=1).first()
    if general:
        apiupm = apps.get_model("personas", "ConfiguracionApiUPM").objects.using(using)
        apiupm.update_or_create(pk=1, defaults={"departamento": general.codigo_departamento})


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0013_permisos_docencia_por_periodo'),
    ]

    operations = [
        migrations.CreateModel(
            name='ConfiguracionGeneral',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nombre_departamento', models.CharField(default='Departamento de Lenguajes y Sistemas Informáticos e Ingeniería de Software', max_length=180, verbose_name='Nombre del Departamento')),
                ('siglas_departamento', models.CharField(default='DLSIIS', max_length=24, verbose_name='Siglas del Departamento')),
                ('codigo_departamento', models.CharField(default='D470', max_length=16, validators=[django.core.validators.RegexValidator('\\A[A-Z0-9]+\\Z', 'Introduce un código alfanumérico.')], verbose_name='Código del Departamento')),
            ],
        ),
        migrations.RunPython(trasladar_codigo, devolver_codigo),
        migrations.RemoveField(
            model_name='configuracionapiupm',
            name='departamento',
        ),
        migrations.AlterField(
            model_name='asignatura',
            name='coordinada',
            field=models.BooleanField(default=True, verbose_name='Coordinada por el Departamento'),
        ),
        migrations.AlterField(
            model_name='asignatura',
            name='responsabilidad',
            field=models.DecimalField(blank=True, decimal_places=2, default=100, max_digits=5, null=True, verbose_name='Responsabilidad del Departamento (%)'),
        ),
    ]
