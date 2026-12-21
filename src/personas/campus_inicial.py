"""Distribución inicial del directorio UPM para la migración 0038 y copias anteriores a v24."""

CAMPUS = {"MONCLOA": "Ciudad Universitaria", "MADRID": "Madrid Ciudad",
          "MONTEGANCEDO": "Montegancedo", "SUR": "Sur"}
CENTROS = {
    siglas: campus
    for campus, escuelas in {
        "MONCLOA": "ETSAM ETSEM ETSIAAB ETSIAE ETSICCP ETSIMFMN ETSIN ETSIT INEF",
        "MADRID": "ETSIDI ETSII ETSIME",
        "MONTEGANCEDO": "ETSIINF",
        "SUR": "ETSISI ETSIST ETSITGC CSDMM",
    }.items()
    for siglas in escuelas.split()
}


def iniciar_campus(apps, schema_editor):
    alias = schema_editor.connection.alias
    for codigo, nombre in CAMPUS.items():
        apps.get_model("personas", "CampusUPM").objects.using(alias).create(codigo=codigo, nombre=nombre)
    escuelas = apps.get_model("personas", "EscuelaUPM").objects.using(alias)
    for siglas, campus in CENTROS.items():
        escuelas.filter(pk=siglas).update(campus_id=campus)
