import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def permisos_iniciales(apps, schema_editor):
    fases = apps.get_model("personas", "FaseCurso").objects.using(schema_editor.connection.alias)
    fases.filter(pk__in=("edicion-asignaturas", "definicion-coordinadores", "carga-docente")).update(
        administrar_autorizaciones_s1=True, administrar_autorizaciones_s2=True,
    )
    fases.filter(pk__in=("definicion-coordinadores", "carga-docente", "solo-lectura")).update(
        ver_autorizaciones_s1=True, ver_autorizaciones_s2=True,
    )
    fases.filter(pk__in=("definicion-coordinadores", "carga-docente")).update(
        editar_autorizaciones_s1=True, editar_autorizaciones_s2=True,
    )


def restaurar_permisos_anuales(apps, schema_editor):
    fases = apps.get_model("personas", "FaseCurso").objects.using(schema_editor.connection.alias)
    for colectivo in ("editar", "administrar"):
        fases.filter(models.Q(**{f"{colectivo}_docencia_s1": True}) | models.Q(**{f"{colectivo}_docencia_s2": True})).update(
            **{f"{colectivo}_docencia_anual_indeterminada": True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0014_configuracion_general'),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop, restaurar_permisos_anuales),
        migrations.RemoveField(
            model_name='fasecurso',
            name='administrar_docencia_anual_indeterminada',
        ),
        migrations.RemoveField(
            model_name='fasecurso',
            name='editar_docencia_anual_indeterminada',
        ),
        migrations.AddField(
            model_name='asignatura',
            name='grupos_docencia',
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Grupos de docencia'),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='administrar_autorizaciones_s1',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='administrar_autorizaciones_s2',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='editar_autorizaciones_s1',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='editar_autorizaciones_s2',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='ver_autorizaciones_s1',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='fasecurso',
            name='ver_autorizaciones_s2',
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name='SolicitudDocente',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('horas', models.DecimalField(decimal_places=2, max_digits=7)),
                ('estado', models.CharField(choices=[('solicitada', 'Pendiente del Departamento'), ('departamento', 'Aprobada por el Departamento'), ('upm', 'Aprobada por la UPM')], default='solicitada', max_length=12)),
                ('asignatura', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='solicitudes_docentes', to='personas.asignatura')),
                ('autor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('beneficiario', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='personas.docentecurso')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('asignatura', 'beneficiario'), name='solicitud_docente_por_asignatura'), models.CheckConstraint(condition=models.Q(('horas__gt', 0)), name='solicitud_docente_horas_positivas')],
            },
        ),
        migrations.RunPython(permisos_iniciales, migrations.RunPython.noop),
    ]
