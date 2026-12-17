from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0016_unificar_grupos_docencia'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='solicituddocente',
            name='solicitud_docente_por_asignatura',
        ),
        migrations.AddField(
            model_name='solicituddocente',
            name='vigente',
            field=models.GeneratedField(db_persist=False, expression=models.Case(models.When(estado='denegada', then=models.Value(None)), default=models.Value(True)), null=True, output_field=models.BooleanField()),
        ),
        migrations.AlterField(
            model_name='solicituddocente',
            name='estado',
            field=models.CharField(choices=[('solicitada', 'Pendiente del Departamento'), ('departamento', 'Aprobada por el Departamento'), ('upm', 'Aprobada por la UPM'), ('denegada', 'Denegada')], default='solicitada', max_length=12),
        ),
        migrations.AddConstraint(
            model_name='solicituddocente',
            constraint=models.UniqueConstraint(fields=('asignatura', 'beneficiario', 'vigente'), name='solicitud_docente_vigente'),
        ),
    ]
