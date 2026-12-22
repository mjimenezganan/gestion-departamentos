from django.db import migrations


def unificar(apps, schema_editor):
    alias = schema_editor.connection.alias
    categorias = apps.get_model("personas", "Categoria").objects.using(alias)
    periodos = apps.get_model("personas", "PeriodoCategoria").objects.using(alias)
    larga = categorias.filter(nombre="PREDOCTORAL DE INICIO A LA CARRERA DOCENTE").first()
    if larga is None:
        return
    nombre = "L.D. PREDOCT. INI. CARRERA DOC"
    corta = categorias.filter(nombre=nombre).first()
    if corta is None:
        categorias.filter(pk=larga.pk).update(nombre=nombre)
        return
    periodos.filter(categoria_id=larga.pk).update(categoria_id=corta.pk)
    categorias.filter(pk=larga.pk).delete()


class Migration(migrations.Migration):
    dependencies = [("personas", "0040_tutorias_por_categoria")]
    operations = [migrations.RunPython(unificar, migrations.RunPython.noop, atomic=True)]
