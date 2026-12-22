"""Valores iniciales del catálogo MEAD 2020, usados también al recuperar copias antiguas."""
from decimal import Decimal

AYUDANTE_DOCTOR = "L.D. PRF.AYUDANTE DOCTOR"
PREDOCTORAL = "L.D. PREDOCT. INI. CARRERA DOC"
PREDOCTORAL_ANTERIOR = "PREDOCTORAL DE INICIO A LA CARRERA DOCENTE"
FIGURAS = {
    "L.D. AYUDANTE": (2, None),
    PREDOCTORAL: (2, None),
    "L.D. PRF.COLABORADOR": (12, None),
    AYUDANTE_DOCTOR + " (LOU)": (6, 8),
    AYUDANTE_DOCTOR + " (LOSU)": (6, None),
}
ANEXOS = {
    "I": dict(zip("ABCDEFGHIJKLMN", (8, 5, 4, 5, 4, 3, 3, 2, 3, 2, 2, 3, 8, 4))),
    "II": dict(zip("ABCDEFGHIJKL", ("0.5", 1, "1.5", "0.5", 1, 3, "0.5", "0.25", "0.5", "0.25", "0.5", "0.1"))),
}
TESIS = "tutor_tesis_doctoral"
CARGOS = [
    ("coordinador_pie", "Coordinación de PIE durante su ejecución", "II", "A"),
    ('rector', 'Rector', 'I', 'A'),
    ('director_gabinete', 'Director de Gabinete', 'I', 'B'),
    ('secretario_general', 'Secretario General', 'I', 'B'),
    ('vicerrector', 'Vicerrector', 'I', 'B'),
    ('adjunto_vicerrector', 'Adjunto a Vicerrector', 'I', 'C'),
    ('decano_facultad', 'Decano de Facultad', 'I', 'D'),
    ('director_escuela', 'Director de Escuela', 'I', 'D'),
    ('secretario_academico_centro', 'Secretario Académico de Escuela o Facultad', 'I', 'E'),
    ('subdirector_escuela', 'Subdirector de Escuela', 'I', 'E'),
    ('vicedecano_facultad', 'Vicedecano de Facultad', 'I', 'E'),
    ('adjunto_direccion_escuela', 'Adjunto a Dirección de Escuela', 'I', 'F'),
    ('adjunto_direccion_facultad', 'Adjunto a Dirección de Facultad', 'I', 'F'),
    ('director_departamento', 'Dirección', 'I', 'G'),
    ('secretario_academico_departamento', 'Secretaría', 'I', 'H'),
    ('subdirector_departamento', 'Subdirector del Departamento', 'I', 'H'),
    ('director_instituto_centro_investigacion', 'Director de Instituto o Centro de Investigación', 'I', 'I'),
    ('secretario_instituto_centro_investigacion', 'Secretario de Instituto o Centro de Investigación', 'I', 'J'),
    ('subdirector_instituto_centro_investigacion', 'Subdirector de Instituto o Centro de Investigación', 'I', 'K'),
    ('delegado_rector', 'Delegado del Rector', 'I', 'L'),
    ('defensor_universitario', 'Defensor Universitario', 'I', 'M'),
    ('adjunto_defensor_universitario', 'Adjunto al Defensor Universitario', 'I', 'N'),
    ('participante_pie_financiacion_externa', 'Participación en proyectos de innovación educativa con financiación externa', 'II', 'B'),
    ('coordinador_programa_oficial', 'Coordinador de programa oficial de máster, grado o doctorado', 'II', 'C'),
    ('secretario_programa_oficial', 'Secretario de programa oficial de máster, grado o doctorado', 'II', 'D'),
    ('representacion_sindical', 'Representación sindical', 'II', 'E'),
    ('presidente_junta_comite', 'Presidencia de Junta o Comité', 'II', 'F'),
    ('miembro_comite_docentia', 'Miembro del Comité DOCENTIA', 'II', 'G'),
    ('coordinador_semestre_grado', 'Coordinador de semestre en Grado', 'II', 'H'),
    ('miembro_comite_etica', 'Miembro del Comité de Ética', 'II', 'I'),
    ('miembro_comite_prevencion', 'Miembro del Comité de Prevención de Riesgos Laborales', 'II', 'J'),
    ('coordinador_practicas_externas', 'Coordinador de prácticas externas en titulación oficial con un mínimo de 15 alumnos', 'II', 'K'),
    ('tutor_tesis_doctoral', 'Tutor de tesis doctoral', 'II', 'L'),
]


def nombre_figura(nombre):
    if nombre and " ".join(nombre.upper().split()) in (PREDOCTORAL, PREDOCTORAL_ANTERIOR):
        return PREDOCTORAL
    return nombre


def maximos_iniciales(nombre):
    nombre = nombre_figura(nombre)
    if nombre.startswith("L.D. PREDOCT"):
        return 2, None
    return FIGURAS.get(nombre, (8, None))


def inicializar(Categoria, Cargo):
    for nombre in FIGURAS:
        Categoria.objects.get_or_create(nombre=nombre)
    for categoria in Categoria.objects.all():
        horas, posteriores = maximos_iniciales(categoria.nombre)
        Categoria.objects.filter(pk=categoria.pk).update(maximo=horas, tras_dos=posteriores)
    for codigo, nombre, anexo, apartado in CARGOS:
        cargo, _ = Cargo.objects.get_or_create(codigo=codigo, defaults={"nombre": nombre})
        if not cargo.anexo:
            Cargo.objects.filter(pk=codigo).update(anexo=anexo, apartado=apartado)
    for cargo in Cargo.objects.all():
        horas = ANEXOS.get(cargo.anexo, {}).get(cargo.apartado, 0)
        Cargo.objects.filter(pk=cargo.pk).update(
            reduccion=Decimal(horas), limite=Decimal("0.5") if cargo.codigo == TESIS else None,
        )
