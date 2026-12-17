from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0017_denegacion_solicitudes_docentes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='solicituddocente',
            name='estado',
            field=models.CharField(choices=[('solicitada', 'Pendiente de aprobación por el Departamento'), ('departamento', 'Pendiente de aprobación por UPM'), ('upm', 'Aprobada por la UPM'), ('denegada', 'Denegada')], default='solicitada', max_length=12),
        ),
    ]
