from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from .mead_catalogo import nombre_figura


class Area(models.Model):
    codigo = models.CharField(max_length=3, primary_key=True)
    nombre = models.CharField(max_length=180)

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"


class ValorDepartamento(models.Model):
    nombre = models.CharField("Nombre", max_length=120, unique=True)

    class Meta:
        abstract = True
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class UnidadDocente(ValorDepartamento):
    pass


class GrupoDepartamento(ValorDepartamento):
    pass


class UnidadGasto(ValorDepartamento):
    pass


class Categoria(models.Model):
    tutorias = models.PositiveSmallIntegerField("Tutorías semanales", null=True, blank=True)

    def clean(self):
        self.nombre = nombre_figura(self.nombre)

    @property
    def horas_tutorias(self):
        if self.tutorias is not None:
            return self.tutorias
        nombre = " ".join(nombre_figura(self.nombre).upper().split()).rstrip(".")
        if nombre.startswith("L.D. PREDOCT") or nombre in {
            "L.D. AYUDANTE", "AYUDANTE", "PREDOCTORAL",
        }:
            return 4
        return 6

    maximo = models.DecimalField("Máximo semanal", max_digits=5, decimal_places=2, default=8,
                                 validators=[MinValueValidator(0)])
    tras_dos = models.DecimalField("Desde el tercer año", max_digits=5, decimal_places=2, blank=True, null=True,
                                 validators=[MinValueValidator(0)])
    nombre = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Cargo(models.Model):
    reduccion = models.DecimalField("Reducción semanal", max_digits=5, decimal_places=2, default=0,
                                 validators=[MinValueValidator(0)])
    limite = models.DecimalField("Tope semanal", max_digits=5, decimal_places=2, blank=True, null=True,
                                 validators=[MinValueValidator(0)])
    codigo = models.SlugField(max_length=100, primary_key=True)
    nombre = models.CharField(max_length=180)
    anexo = models.CharField(max_length=2, blank=True)
    apartado = models.CharField(max_length=1, blank=True)

    class Meta:
        ordering = ["anexo", "apartado", "nombre"]

    def __str__(self):
        return self.nombre


class Persona(AbstractUser):
    class Colectivo(models.TextChoices):
        PROFESORADO = "pdi", "Profesorado"
        PTGAS = "ptgas", "PTGAS"

    email = models.EmailField("correo institucional", unique=True)
    first_name = models.CharField("nombre", max_length=150)
    last_name = models.CharField("apellidos", max_length=150)
    colectivo = models.CharField(max_length=5, choices=Colectivo, default=Colectivo.PROFESORADO)
    area = models.ForeignKey(Area, null=True, blank=True, on_delete=models.PROTECT)
    unidad_docente = models.ForeignKey(UnidadDocente, verbose_name="Unidad docente", null=True, blank=True, on_delete=models.PROTECT)
    grupo = models.ForeignKey(GrupoDepartamento, verbose_name="Grupo", null=True, blank=True, on_delete=models.PROTECT)
    unidad_gasto = models.ForeignKey(UnidadGasto, verbose_name="Unidad de gasto", null=True, blank=True, on_delete=models.PROTECT)
    despacho = models.CharField("Despacho", max_length=80, blank=True)
    cuenta_administrativa = models.BooleanField(default=False, editable=False)
    ptgas_autorizado = models.BooleanField(default=False)
    ptgas_gestiona_fases = models.BooleanField(default=False)
    revision_sesion = models.PositiveBigIntegerField(default=0)
    USERNAME_FIELD = "username"

    class Meta:
        ordering = ["last_name", "first_name", "pk"]

    @property
    def categoria(self):
        return self.categoria_en(timezone.localdate())

    def categoria_en(self, fecha):
        return next((p.categoria for p in self.periodocategoria_set.all() if p.incluye(fecha)), None)

    @property
    def horas_tutorias(self):
        return self.horas_tutorias_en(timezone.localdate())

    def horas_tutorias_en(self, fecha):
        figura = self.categoria_en(fecha)
        return figura.horas_tutorias if figura else 6

    def _get_session_auth_hash(self, secret=None):
        from django.utils.crypto import salted_hmac

        return salted_hmac(
            "personas.Persona.session", f"{self.password}:{self.revision_sesion}",
            secret=secret, algorithm="sha256",
        ).hexdigest()

    @property
    def ocupa_cargo_directivo(self):
        return self.is_active and self.responsabilidades.exists()

    @property
    def modo_profesor(self):
        return getattr(self, "_modo_profesor", False)

    @property
    def dirige(self):
        return self.is_active and not self.modo_profesor and (self.cuenta_administrativa or self.ocupa_cargo_directivo)

    @property
    def administra(self):
        return self.dirige or (self.is_active and not self.modo_profesor and self.es_ptgas_autorizado)

    @property
    def es_ptgas_autorizado(self):
        return self.colectivo == self.Colectivo.PTGAS and self.ptgas_autorizado

    @property
    def cambia_fases(self):
        return self.dirige or (self.administra and self.es_ptgas_autorizado and self.ptgas_gestiona_fases)


class Incidencia(models.Model):
    autor = models.ForeignKey(Persona, null=True, blank=True, on_delete=models.SET_NULL)
    autor_nombre = models.CharField(max_length=302)
    titulo = models.CharField("Título", max_length=180)
    texto = models.TextField("Texto", max_length=10000)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]


class Responsabilidad(models.Model):
    class Tipo(models.TextChoices):
        DIRECCION = "director_departamento", "Director del Departamento"
        SECRETARIA = "secretario_academico_departamento", "Secretario del Departamento"

    tipo = models.CharField(choices=Tipo, max_length=40, primary_key=True)
    titular = models.ForeignKey(
        Persona, null=True, blank=True, on_delete=models.PROTECT, related_name="responsabilidades",
    )


class FaseCurso(models.Model):
    EDICION_INICIAL = "edicion-asignaturas"
    DEFINICION_COORDINADORES = "definicion-coordinadores"
    SOLO_LECTURA = "solo-lectura"

    codigo = models.SlugField(max_length=60, primary_key=True)
    nombre = models.CharField(max_length=80, unique=True)
    descripcion = models.CharField("Descripción", max_length=280, blank=True)
    orden = models.PositiveSmallIntegerField()
    ver_asignaturas = models.BooleanField("Mostrar asignaturas al profesorado", default=False)
    editar_asignaturas = models.BooleanField("Permitir gestión del catálogo a administración", default=False)
    importar_asignaturas = models.BooleanField("Importar asignaturas", default=False)
    ver_tribunales = models.BooleanField("Mostrar tribunales al profesorado", default=False)
    proponer_tribunales = models.BooleanField("Permitir propuestas al tribunal del curso", default=False)
    editar_tribunales = models.BooleanField("Permitir cambios de tribunales a administración", default=False)
    copiar_tribunales = models.BooleanField("Copiar tribunales del curso anterior al entrar por primera vez", default=False)
    ver_tft = models.BooleanField("TFTs y tesis", default=False)
    ver_tutorias = models.BooleanField("Consultar tutorías del profesorado", default=False)
    historial_tutorias = models.BooleanField("Consultar tutorías por fecha como docente", default=False)
    historial_tutorias_admin = models.BooleanField("Consultar tutorías por fecha como administración", default=True)
    editar_tutorias = models.BooleanField("Permitir que cada docente edite sus tutorías", default=False)
    administrar_tutorias = models.BooleanField("Permitir gestionar tutorías a administración", default=False)
    editar_docencia_s1 = models.BooleanField("Editar carga docente del primer semestre", default=False)
    editar_docencia_s2 = models.BooleanField("Editar carga docente del segundo semestre", default=False)
    administrar_docencia_s1 = models.BooleanField("Gestionar carga docente del primer semestre", default=False)
    administrar_docencia_s2 = models.BooleanField("Gestionar carga docente del segundo semestre", default=False)
    ver_autorizaciones_s1 = models.BooleanField(default=False)
    ver_autorizaciones_s2 = models.BooleanField(default=False)
    editar_autorizaciones_s1 = models.BooleanField(default=False)
    editar_autorizaciones_s2 = models.BooleanField(default=False)
    administrar_autorizaciones_s1 = models.BooleanField(default=False)
    administrar_autorizaciones_s2 = models.BooleanField(default=False)
    publicar_api = models.BooleanField("Publicar curso en la API", default=False)

    class Meta:
        ordering = ["orden", "codigo"]

    def __str__(self):
        return self.nombre

    def permite_copiar_tribunales(self, actor):
        return actor.administra and self.copiar_tribunales

    def permite_importar_asignaturas(self, actor):
        return actor.administra and self.importar_asignaturas

    def permite_editar_tutorias(self, actor):
        if actor.administra:
            return self.administrar_tutorias
        return actor.is_active and actor.colectivo == Persona.Colectivo.PROFESORADO and self.editar_tutorias

    def periodos_editables_docencia(self, actor):
        if self.pk == self.SOLO_LECTURA:
            return ()
        if actor.administra:
            return self.periodos_por_semestre(self.administrar_docencia_s1, self.administrar_docencia_s2)
        if actor.is_active and actor.colectivo == Persona.Colectivo.PROFESORADO:
            return self.periodos_por_semestre(self.editar_docencia_s1, self.editar_docencia_s2)
        return ()

    @staticmethod
    def periodos_por_semestre(s1, s2):
        return tuple(periodo for periodo, habilitado in (
            ("1S", s1), ("2S", s2), ("A", s1 or s2), ("I", s1 or s2),
        ) if habilitado)

    def periodos_autorizaciones(self, actor, *, editar=False):
        if actor.administra:
            return self.periodos_por_semestre(
                not editar or self.administrar_autorizaciones_s1, not editar or self.administrar_autorizaciones_s2,
            )
        if not actor.is_active or actor.colectivo != Persona.Colectivo.PROFESORADO:
            return ()
        if editar:
            return self.periodos_por_semestre(self.editar_autorizaciones_s1, self.editar_autorizaciones_s2)
        return self.periodos_por_semestre(
            self.ver_autorizaciones_s1 or self.editar_autorizaciones_s1,
            self.ver_autorizaciones_s2 or self.editar_autorizaciones_s2,
        )


class Curso(models.Model):
    inicio = models.PositiveSmallIntegerField(primary_key=True)
    fase = models.ForeignKey(FaseCurso, default=FaseCurso.EDICION_INICIAL, on_delete=models.PROTECT)
    tribunales_preparados = models.BooleanField(default=False)
    ultima_union = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-inicio"]

    def __str__(self):
        return f"{self.inicio}/{self.inicio + 1}"


class Titulacion(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    codigo = models.CharField("Código", max_length=32)
    acronimo = models.CharField("Acrónimo", max_length=32)
    nombre = models.CharField("Nombre oficial", max_length=240)
    borrada = models.BooleanField(default=False)
    ignorada = models.BooleanField(default=False)

    class Meta:
        ordering = ["nombre", "codigo"]
        constraints = [models.UniqueConstraint(fields=["curso", "codigo"], name="titulacion_codigo_curso")]

    def __str__(self):
        return f"{self.acronimo} · {self.nombre}"


class ConfiguracionGeneral(models.Model):
    considerar_tft = models.BooleanField("Considerar carga por TFTs", default=True)
    reparto_docente = models.CharField("Reparto de referencia del panel de gestión", max_length=12,
                                        default="proporcional", choices=[
        ("proporcional", "Proporcional a la capacidad disponible"),
        ("igual", "Media común menos las reducciones individuales"),
    ])
    modalidad_tft = models.CharField("Cómo considerar carga por TFTs", max_length=4, default="upm", choices=[
        ("upm", "Datos UPM del curso anterior"),
        ("real", "Datos reales del curso actual"),
    ])
    considerar_tesis = models.BooleanField("Considerar reducción por tesis doctorales", default=True)
    considerar_coordinacion_pie = models.BooleanField("Considerar reducción por coordinación de PIE", default=True)
    considerar_participacion_pie = models.BooleanField(
        "Considerar reducción por participación en PIE con financiación externa", default=True,
    )
    nombre_departamento = models.CharField(
        "Nombre del Departamento", max_length=180,
        default="Departamento de Lenguajes y Sistemas Informáticos e Ingeniería de Software",
    )
    siglas_departamento = models.CharField("Siglas del Departamento", max_length=24, default="DLSIIS")
    codigo_departamento = models.CharField(
        "Código del Departamento", max_length=16, default="D470",
        validators=[RegexValidator(r"\A[A-Z0-9]+\Z", "Introduce un código alfanumérico.")],
    )
    centro_referencia = models.ForeignKey("EscuelaUPM", verbose_name="Centro de referencia",
                                          on_delete=models.PROTECT, default="ETSIINF")
    max_grupos_master = models.PositiveSmallIntegerField("Máximo de grupos sin aviso en máster", default=1)
    max_grupos_grado = models.PositiveSmallIntegerField("Máximo de grupos sin aviso en grado", default=5)

    @property
    def marca_dlsiis(self):
        return self.codigo_departamento == "D470" and self.siglas_departamento == "DLSIIS"


class ConfiguracionApiUPM(models.Model):
    endpoint = models.URLField(default="https://www.upm.es/wapi_upm/academico/comun/index.upm/v2/")


class TipoAsignatura(models.Model):
    codigo = models.CharField("Código", max_length=16, primary_key=True)
    nombre = models.CharField("Nombre", max_length=180)

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"


class DepartamentoCatalogo(models.Model):
    codigo = models.CharField("Código", max_length=16, primary_key=True)
    nombre = models.CharField("Nombre", max_length=180)

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"


def validar_responsabilidades_externas(valores):
    if not isinstance(valores, dict):
        raise ValidationError("Introduce los porcentajes de responsabilidad por departamento.")
    for valor in valores.values():
        try:
            porcentaje = Decimal(valor)
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError("Introduce porcentajes de responsabilidad válidos.") from None
        if not porcentaje.is_finite() or not 0 <= porcentaje <= 100:
            raise ValidationError("Los porcentajes de responsabilidad deben estar entre 0 y 100.")


class Asignatura(models.Model):
    PERIODOS = [("1S", "Primer semestre"), ("2S", "Segundo semestre"), ("I", "Indefinida"), ("A", "Anual")]

    titulacion = models.ForeignKey(Titulacion, on_delete=models.PROTECT)
    codigo = models.CharField("Código", max_length=32)
    nombre = models.CharField("Nombre", max_length=180)
    curso_plan = models.CharField("Curso", max_length=16, blank=True)
    tipo_asignatura = models.CharField("Tipo de asignatura", max_length=16, blank=True)
    nombre_tipo_api = models.CharField(max_length=180, blank=True)
    departamento_responsable = models.CharField("Departamento responsable", max_length=100, blank=True)
    departamentos_participantes = models.JSONField(default=list, blank=True)
    idiomas = models.CharField("Idiomas", max_length=180, blank=True)
    imparticion = models.JSONField(default=dict, blank=True)
    ects = models.DecimalField("ECTS", max_digits=5, decimal_places=2, null=True, blank=True)
    responsabilidad = models.DecimalField("Responsabilidad del Departamento (%)", max_digits=5, decimal_places=2, default=100, null=True, blank=True)
    reporte_docencia_habilitado = models.BooleanField("Reporte de docencia habilitado", default=True)
    responsabilidades_externas = models.JSONField(default=dict, blank=True, validators=[validar_responsabilidades_externas])
    coordinada = models.BooleanField("Coordinada por el Departamento", default=True)
    borrada = models.BooleanField(default=False)
    coordinador_prevision = models.ForeignKey("DocenteCurso", null=True, blank=True,
                                             on_delete=models.SET_NULL, related_name="previsiones")

    def se_reporta_en_apolo(self, departamento):
        return self.coordinada and (not self.responsables or departamento in self.responsables)

    @property
    def admite_prevision(self):
        return not self.coordinada and (self.ects_departamento or 0) > 0

    @property
    def maximo_prevision(self):
        from .calculo_docente import HORAS_POR_ECTS
        return (self.ects_departamento or 0) * HORAS_POR_ECTS

    @property
    def coordinador_carga(self):
        if not self.coordinada:
            return self.coordinador_prevision if self.admite_prevision else None
        tribunal = getattr(self, "tribunal", None)
        if tribunal and tribunal.curso_id == self.titulacion.curso_id:
            return tribunal.coordinador
        return None

    class Meta:
        ordering = ["nombre", "codigo"]
        constraints = [models.UniqueConstraint(fields=["titulacion", "codigo"], name="asignatura_codigo_titulacion")]

    def __str__(self):
        return f"{self.codigo} · {self.nombre} ({self.titulacion.acronimo})"

    @property
    def periodos(self):
        return [codigo for codigo, _ in self.PERIODOS if codigo in self.imparticion] or ["I"]

    @property
    def responsables(self):
        return [codigo.strip() for codigo in self.departamento_responsable.split(",") if codigo.strip()]

    @property
    def departamentos_implicados(self):
        return set(self.responsables) | set(self.departamentos_participantes)

    @property
    def ects_departamento(self):
        if self.ects is None or self.responsabilidad is None:
            return None
        return self.ects * self.responsabilidad / 100


class GrupoClase(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    periodo = models.CharField(max_length=2, choices=Asignatura.PERIODOS)
    aula = models.CharField(max_length=100, blank=True)
    centro = models.ForeignKey("EscuelaUPM", null=True, blank=True, on_delete=models.PROTECT)
    nombre_union = models.CharField(max_length=205, blank=True)
    subgrupos = models.PositiveSmallIntegerField(default=0)
    horas_subgrupo = models.DecimalField(max_digits=7, decimal_places=2, default=0)


class MatriculaEnClase(models.Model):
    clase = models.ForeignKey(GrupoClase, on_delete=models.CASCADE, related_name="matriculas")
    asignatura = models.ForeignKey(Asignatura, on_delete=models.PROTECT, related_name="matriculas_en_clase")
    periodo = models.CharField(max_length=2, choices=Asignatura.PERIODOS)
    codigo = models.CharField(max_length=32)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["asignatura", "periodo", "codigo"], name="matricula_clase_unica")]


class FusionDeClase(models.Model):
    origen = models.OneToOneField(GrupoClase, on_delete=models.CASCADE, related_name="fusion_saliente")
    destino = models.ForeignKey(GrupoClase, on_delete=models.PROTECT, related_name="fusiones_entrantes")
    semana = models.PositiveSmallIntegerField()
    aula = models.CharField(max_length=100, blank=True)
    centro = models.ForeignKey("EscuelaUPM", null=True, blank=True, on_delete=models.PROTECT)

    @property
    def aula_final(self):
        return self.aula or self.destino.aula

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(semana__range=(2, 15)), name="fusion_de_clase_semana"),
            models.CheckConstraint(condition=~models.Q(origen=models.F("destino")), name="fusion_de_clase_distinta"),
        ]


class HorasDeClase(models.Model):
    clase = models.ForeignKey(GrupoClase, on_delete=models.CASCADE, related_name="horas")
    docente = models.ForeignKey("DocenteCurso", on_delete=models.PROTECT)
    subgrupo = models.PositiveSmallIntegerField(default=0)
    horas = models.DecimalField(max_digits=7, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["clase", "docente", "subgrupo"], name="horas_docente_subgrupo"),
            models.CheckConstraint(condition=models.Q(horas__gt=0), name="horas_de_clase_positivas"),
        ]


class Periodos(models.QuerySet):
    def vigentes(self, fecha=None):
        fecha = fecha or timezone.localdate()
        return self.filter(
            models.Q(inicio__isnull=True) | models.Q(inicio__lte=fecha),
            models.Q(fin__isnull=True) | models.Q(fin__gte=fecha),
        )


class Periodo(models.Model):
    persona = models.ForeignKey(Persona, on_delete=models.PROTECT)
    inicio = models.DateField("Fecha de inicio", null=True, blank=True)
    fin = models.DateField("Último día", null=True, blank=True)
    objects = Periodos.as_manager()

    class Meta:
        abstract = True
        ordering = [models.F("inicio").desc(nulls_last=True), "-pk"]

    def incluye(self, fecha):
        return (not self.inicio or self.inicio <= fecha) and (not self.fin or self.fin >= fecha)

    @property
    def vigente(self):
        return self.incluye(timezone.localdate())

    def clean(self):
        if self.inicio and self.fin and self.fin < self.inicio:
            raise ValidationError("El fin no puede ser anterior al inicio.")
        otros = self.incompatibles().exclude(pk=self.pk)
        if self.inicio:
            otros = otros.exclude(fin__lt=self.inicio)
        if self.fin:
            otros = otros.exclude(inicio__gt=self.fin)
        if otros.exists():
            raise ValidationError("El intervalo se solapa con otro periodo. Las dos fechas son inclusivas.")


class PeriodoCategoria(Periodo):
    categoria = models.ForeignKey(Categoria, verbose_name="Categoría", on_delete=models.PROTECT)

    def incompatibles(self):
        return PeriodoCategoria.objects.filter(persona_id=self.persona_id)


class Nombramiento(Periodo):
    mandato = models.BooleanField("Gestiona el acceso del titular", default=False)
    cargo = models.ForeignKey(Cargo, on_delete=models.PROTECT)

    @property
    def directivo(self):
        return self.cargo_id in Responsabilidad.Tipo.values

    def incompatibles(self):
        if not self.mandato:
            return Nombramiento.objects.none()
        if not self.directivo:
            raise ValidationError("Solo Dirección y Secretaría admiten mandatos de acceso.")
        return Nombramiento.objects.filter(cargo_id=self.cargo_id, mandato=True)


class CargoAnual(models.Model):
    """Archivo de las asignaciones por curso anteriores al historial."""
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    persona = models.ForeignKey(Persona, on_delete=models.PROTECT)
    cargo = models.ForeignKey(Cargo, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["curso", "persona", "cargo"], name="cargo_por_persona_y_curso")]


class CampusUPM(models.Model):
    codigo = models.CharField("Código", max_length=16, primary_key=True)
    nombre = models.CharField("Nombre", max_length=180, unique=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name_plural = "campus de la UPM"

    def __str__(self):
        return self.nombre


class EscuelaUPM(models.Model):
    campus = models.ForeignKey(CampusUPM, verbose_name="Campus", null=True, blank=True, on_delete=models.PROTECT)
    codigo = models.CharField("Siglas", max_length=16, primary_key=True)
    nombre = models.CharField("Nombre", max_length=180)

    class Meta:
        ordering = ["codigo"]
        verbose_name = "escuela o centro de la UPM"
        verbose_name_plural = "escuelas y centros de la UPM"

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"


class DocenteCurso(models.Model):
    class Tipo(models.TextChoices):
        INTERNO = "interno", "Profesorado del Departamento"
        EXTERNO = "externo", "Docente externo"
        PRE = "pre", "Colaborador pre-doctoral"
        POST = "post", "Colaborador post-doctoral"
        VENIA = "venia", "Venia docendi"

    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=7, choices=Tipo)
    persona = models.ForeignKey(Persona, null=True, blank=True, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=200)
    departamento = models.CharField(max_length=180, blank=True)
    departamento_upm = models.ForeignKey(
        DepartamentoCatalogo, verbose_name="Departamento", null=True, blank=True, on_delete=models.PROTECT,
    )
    escuela = models.ForeignKey(EscuelaUPM, verbose_name="Escuela", null=True, blank=True, on_delete=models.PROTECT)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre", "pk"]
        constraints = [models.UniqueConstraint(fields=["curso", "persona"], name="docente_interno_por_curso")]

    def __str__(self):
        return self.persona.get_full_name() if self.persona_id else self.nombre


class Tribunal(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    codigo = models.CharField(max_length=32)
    asignatura = models.CharField(max_length=180)
    titulacion = models.CharField(max_length=180)
    ficha_asignatura = models.OneToOneField(Asignatura, null=True, blank=True, on_delete=models.PROTECT)
    coordinador = models.ForeignKey(DocenteCurso, null=True, blank=True, on_delete=models.PROTECT, related_name="coordina")
    secretario = models.ForeignKey(DocenteCurso, null=True, blank=True, on_delete=models.PROTECT, related_name="secretarias")
    vocal = models.ForeignKey(DocenteCurso, null=True, blank=True, on_delete=models.PROTECT, related_name="vocalias")
    suplente = models.ForeignKey(DocenteCurso, null=True, blank=True, on_delete=models.PROTECT, related_name="suplencias")

    class Meta:
        ordering = ["asignatura", "titulacion", "codigo"]
        constraints = [models.UniqueConstraint(fields=["curso", "codigo", "titulacion"], name="tribunal_por_curso_y_asignatura")]


class SolicitudDocente(models.Model):
    class Estado(models.TextChoices):
        SOLICITADA = "solicitada", "Pendiente de aprobación por el Departamento"
        DEPARTAMENTO = "departamento", "Pendiente de aprobación por UPM"
        UPM = "upm", "Aprobada por la UPM"
        DENEGADA = "denegada", "Denegada"

    asignatura = models.ForeignKey(Asignatura, on_delete=models.PROTECT, related_name="solicitudes_docentes")
    beneficiario = models.ForeignKey(DocenteCurso, on_delete=models.PROTECT)
    autor = models.ForeignKey(Persona, on_delete=models.PROTECT)
    horas = models.DecimalField(max_digits=7, decimal_places=2)
    estado = models.CharField(max_length=12, choices=Estado, default=Estado.SOLICITADA)
    vigente = models.GeneratedField(
        expression=models.Case(models.When(estado="denegada", then=models.Value(None)), default=models.Value(True)),
        output_field=models.BooleanField(), db_persist=False, null=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["asignatura", "beneficiario", "vigente"], name="solicitud_docente_vigente"),
            models.CheckConstraint(condition=models.Q(horas__gt=0), name="solicitud_docente_horas_positivas"),
        ]


class MiembroComision(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    docente = models.ForeignKey(DocenteCurso, on_delete=models.PROTECT)
    funcion = models.CharField(max_length=120, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["curso", "docente"], name="miembro_comision_por_curso")]


class CambioTribunal(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        APLICADO = "aplicado", "Aplicado"
        RECHAZADO = "rechazado", "Rechazado"

    tribunal = models.ForeignKey(Tribunal, on_delete=models.PROTECT, related_name="cambios")
    autor = models.ForeignKey(Persona, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=9, choices=Estado, default=Estado.PENDIENTE)
    cambios = models.JSONField()
    revisor = models.ForeignKey(Persona, null=True, blank=True, on_delete=models.PROTECT, related_name="cambios_revisados")
    revisado = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-fecha", "-pk"]


class VersionHorario(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE)
    persona = models.ForeignKey(Persona, on_delete=models.PROTECT)
    cambio = models.DateTimeField(db_index=True)
    tramos = models.JSONField()

    class Meta:
        ordering = ["-cambio", "-pk"]


class Tutoria(models.Model):
    DIAS = [(1, "Lunes"), (2, "Martes"), (3, "Miércoles"), (4, "Jueves"), (5, "Viernes")]
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT)
    persona = models.ForeignKey(Persona, on_delete=models.PROTECT)
    dia = models.PositiveSmallIntegerField("Día", choices=DIAS)
    inicio = models.TimeField("Hora de inicio")
    fin = models.TimeField("Hora de fin")

    class Meta:
        ordering = ["dia", "inicio", "pk"]
        constraints = [models.CheckConstraint(condition=models.Q(fin__gt=models.F("inicio")), name="tutoria_horario_valido")]


class EnlaceAcceso(models.Model):
    huella = models.CharField(max_length=64, primary_key=True)
    persona = models.ForeignKey(Persona, on_delete=models.CASCADE)
    caduca = models.DateTimeField(db_index=True)


class LimiteAcceso(models.Model):
    clave = models.CharField(max_length=64, primary_key=True)
    inicio = models.DateTimeField(db_index=True)
    intentos = models.PositiveIntegerField(default=0)


class Auditoria(models.Model):
    fecha = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(Persona, on_delete=models.PROTECT, null=True, related_name="acciones")
    persona = models.ForeignKey(Persona, on_delete=models.PROTECT, related_name="cambios")
    accion = models.CharField(max_length=40)
    detalle = models.JSONField(default=dict)


class Trabajo(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE)
    modalidad = models.CharField(max_length=5, choices=[("upm", "UPM"), ("real", "Real"), ("tesis", "Tesis")])
    alumno = models.CharField("Alumno", max_length=240)
    titulo = models.TextField("Título", blank=True)
    titulacion = models.CharField("Titulación", max_length=32, blank=True)
    ects = models.DecimalField("ECTS", max_digits=6, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(Decimal("0.01"))])
    director = models.CharField("Director en Apolo", max_length=240, blank=True)
    codirector = models.CharField("Codirector en Apolo", max_length=240, blank=True)
    tutor = models.ForeignKey(Persona, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    cotutor = models.ForeignKey(Persona, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    inicio = models.DateField(null=True, blank=True)
    fin = models.DateField(null=True, blank=True)
    aprobado = models.BooleanField(default=False)
    finalizado = models.BooleanField(default=False)
    no_presentado = models.BooleanField(default=False)
    bloqueado = models.BooleanField(default=False)

    class Meta:
        ordering = ["alumno", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(finalizado=False) | models.Q(modalidad="real", aprobado=True, no_presentado=False),
                name="tft_finalizado_aprobado",
            ),
        ]

    @property
    def parte(self):
        return self.ects / (2 if self.cotutor_id or self.codirector else 1)
