# Estos valores son también la configuración histórica de la migración 0012.
FASES_V1 = {
    "edicion-asignaturas": {
        "nombre": "Edición de asignaturas", "orden": 10,
        "descripcion": "Prepara el catálogo, importa asignaturas y revisa los tribunales antes de publicarlos. Puedes copiar las designaciones de otro curso.",
        "editar_asignaturas": True, "importar_asignaturas": True, "editar_tribunales": True, "copiar_tribunales": True,
        "editar_cargos": True, "editar_tutorias": True, "administrar_tutorias": True,
    },
    "definicion-coordinadores": {
        "nombre": "Definición de tribunales", "orden": 20,
        "descripcion": "Publica el catálogo y los tribunales. Sus integrantes pueden proponer cambios y Administración puede revisar y resolver las propuestas.",
        "ver_asignaturas": True, "editar_asignaturas": True, "ver_tribunales": True, "proponer_tribunales": True,
        "editar_tribunales": True, "editar_cargos": True, "editar_tutorias": True, "administrar_tutorias": True,
    },
    "carga-docente": {
        "nombre": "Carga docente", "orden": 30,
        "descripcion": "Cierra las propuestas de tribunales para el profesorado y habilita la edición de la futura herramienta de carga docente.",
        "ver_asignaturas": True, "ver_tribunales": True, "editar_tribunales": True, "editar_cargos": True,
        "editar_tutorias": True, "administrar_tutorias": True, "editar_docencia": True, "administrar_docencia": True,
    },
    "solo-lectura": {
        "nombre": "Sólo lectura", "orden": 40,
        "descripcion": "Cierra la edición de los datos del curso y conserva el catálogo, los tribunales y las tutorías para consulta.",
        "ver_asignaturas": True, "ver_tribunales": True,
    },
}

FASES_POR_DEFECTO = {
    **FASES_V1,
    "edicion-asignaturas": {
        **FASES_V1["edicion-asignaturas"],
        "administrar_autorizaciones_s1": True, "administrar_autorizaciones_s2": True,
    },
    "definicion-coordinadores": {
        "ver_tutorias": True,
        **FASES_V1["definicion-coordinadores"],
        "ver_autorizaciones_s1": True, "ver_autorizaciones_s2": True,
        "editar_autorizaciones_s1": True, "editar_autorizaciones_s2": True,
        "administrar_autorizaciones_s1": True, "administrar_autorizaciones_s2": True,
    },
    "carga-docente": {
        "ver_tutorias": True,
        **{campo: valor for campo, valor in FASES_V1["carga-docente"].items()
           if campo not in {"editar_docencia", "administrar_docencia"}},
        "publicar_api": True,
        "descripcion": "Cierra las propuestas de tribunales para el profesorado y habilita la edición de carga docente por semestre.",
        "editar_docencia_s1": True, "editar_docencia_s2": True,
        "administrar_docencia_s1": True, "administrar_docencia_s2": True,
        "ver_autorizaciones_s1": True, "ver_autorizaciones_s2": True,
        "editar_autorizaciones_s1": True, "editar_autorizaciones_s2": True,
        "administrar_autorizaciones_s1": True, "administrar_autorizaciones_s2": True,
    },
    "solo-lectura": {
        "ver_tutorias": True,
        **FASES_V1["solo-lectura"],
        "publicar_api": True,
        "ver_autorizaciones_s1": True, "ver_autorizaciones_s2": True,
    },
}

for valores in FASES_POR_DEFECTO.values():
    valores.pop("editar_cargos", None)
