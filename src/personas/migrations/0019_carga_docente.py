import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0018_etiquetas_aprobacion_solicitudes'),
    ]

    operations = [
        migrations.CreateModel(
            name='GrupoClase',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('periodo', models.CharField(choices=[('1S', 'Primer semestre'), ('2S', 'Segundo semestre'), ('I', 'Indefinida'), ('A', 'Anual')], max_length=2)),
                ('aula', models.CharField(blank=True, max_length=100)),
                ('subgrupos', models.PositiveSmallIntegerField(default=0)),
                ('horas_subgrupo', models.DecimalField(decimal_places=2, default=0, max_digits=7)),
                ('curso', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='personas.curso')),
            ],
        ),
        migrations.CreateModel(
            name='FusionDeClase',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('semana', models.PositiveSmallIntegerField()),
                ('destino', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='fusion_entrante', to='personas.grupoclase')),
                ('origen', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='fusion_saliente', to='personas.grupoclase')),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('semana__range', (2, 15))), name='fusion_de_clase_semana'), models.CheckConstraint(condition=models.Q(('origen', models.F('destino')), _negated=True), name='fusion_de_clase_distinta')],
            },
        ),
        migrations.CreateModel(
            name='HorasDeClase',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('subgrupo', models.PositiveSmallIntegerField(default=0)),
                ('horas', models.DecimalField(decimal_places=2, max_digits=7)),
                ('clase', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='horas', to='personas.grupoclase')),
                ('docente', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='personas.docentecurso')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('clase', 'docente', 'subgrupo'), name='horas_docente_subgrupo'), models.CheckConstraint(condition=models.Q(('horas__gt', 0)), name='horas_de_clase_positivas')],
            },
        ),
        migrations.CreateModel(
            name='MatriculaEnClase',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('periodo', models.CharField(choices=[('1S', 'Primer semestre'), ('2S', 'Segundo semestre'), ('I', 'Indefinida'), ('A', 'Anual')], max_length=2)),
                ('codigo', models.CharField(max_length=32)),
                ('asignatura', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='matriculas_en_clase', to='personas.asignatura')),
                ('clase', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='matriculas', to='personas.grupoclase')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('asignatura', 'periodo', 'codigo'), name='matricula_clase_unica')],
            },
        ),
    ]
