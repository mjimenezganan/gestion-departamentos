"""Magnitudes semanales del curso. Solo la presentación redondea resultados."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from django.db.models import Prefetch, Q, Sum

from .calculo_docente import SEMANAS, decimal_de_horas
from .mead_catalogo import AYUDANTE_DOCTOR, TESIS
from .models import Cargo, GrupoClase, HorasDeClase, MatriculaEnClase, Trabajo


DIA = timedelta(days=1)
SEMANAS_CURSO = 2 * SEMANAS


def limites(curso):
    return date(curso.inicio, 9, 1), date(curso.inicio + 1, 8, 31)


def tramos_tft(creditos):
    for ancho, factor in ((60, "1"), (24, "0.8"), (36, "0.5"), (creditos, "0.1")):
        if not creditos:
            break
        tramo = min(creditos, ancho)
        yield tramo, Decimal(factor)
        creditos -= tramo


def ects_efectivos(creditos):
    return sum((tramo * factor for tramo, factor in tramos_tft(creditos)), Decimal(0))


def horas_tft(creditos):
    return ects_efectivos(creditos) / 24


def computables(trabajos):
    return (t for t in trabajos if not t.no_presentado and (t.modalidad != "real" or t.aprobado))


def creditos_por_persona(trabajos):
    creditos = defaultdict(Decimal)
    for t in computables(trabajos):
        for pk in (t.tutor_id, t.cotutor_id):
            if pk:
                creditos[pk] += t.parte
    return creditos


def segundo_aniversario(inicio):
    try:
        return inicio.replace(year=inicio.year + 2)
    except ValueError:  # 29 de febrero
        return date(inicio.year + 2, 3, 1)


def tramos_tesis(periodos, regla):
    cambios = defaultdict(int)
    for inicio, fin in periodos:
        cambios[inicio] += 1
        cambios[fin + DIA] -= 1
    fechas = sorted(cambios)
    cantidad = 0
    for inicio, siguiente in zip(fechas, fechas[1:]):
        cantidad += cambios[inicio]
        if cantidad:
            yield inicio, siguiente - DIA, cantidad, aplicar_tope(regla, cantidad)


def aplicar_tope(cargo, cantidad=1):
    horas = cargo.reduccion * cantidad
    return min(horas, cargo.limite) if cargo.limite is not None else horas


def dedicacion(persona, curso, general, figuras, cargos, *, trabajos=None, clases=None, regla_tesis=None):
    if trabajos is None:
        trabajos = list(Trabajo.objects.filter(Q(tutor=persona) | Q(cotutor=persona), curso=curso,
                                               modalidad__in=["tesis", general.modalidad_tft]))
    if clases is None:
        clases = clases_por_persona(curso, [persona.pk])[persona.pk]
    reducciones = dict.fromkeys(("tesis", "pie", "cargos"), Decimal(0))
    primero, ultimo = limites(curso)
    dias = (ultimo - primero).days + 1
    filas, avisos, tesis = [], [], []

    def intervalo(periodo):
        return max(primero, periodo.inicio or primero), min(ultimo, periodo.fin or ultimo)

    def linea(desde, hasta, motivo, semanal, tipo):
        cantidad = (hasta - desde).days + 1
        valor = semanal * cantidad / dias
        filas.append(dict(inicio=desde, fin=hasta, motivo=motivo, semanal=semanal, tipo=tipo,
                          dias=cantidad, valor=valor))
        return semanal * cantidad

    bruto = Decimal(0)
    for figura in figuras:
        a, b = intervalo(figura)
        if b < a:
            continue
        cat = figura.categoria
        horas = cat.maximo
        if cat.nombre == AYUDANTE_DOCTOR:
            avisos.append("Régimen LOU o LOSU pendiente. Se omite este periodo hasta clasificarlo.")
            continue
        if cat.tras_dos is not None:
            if not figura.inicio:
                avisos.append(f"{cat} sin fecha de inicio. Se usa provisionalmente el primer tramo.")
            else:
                cambio = segundo_aniversario(figura.inicio)
                if a < cambio <= b:
                    bruto += linea(a, cambio - DIA, cat.nombre, horas, "Máximo")
                    a = cambio
                if a >= cambio:
                    horas = cat.tras_dos
        bruto += linea(a, b, cat.nombre, horas, "Máximo")
    if not filas:
        avisos.append("Sin figura computable en este curso.")
    por_cargo = defaultdict(list)
    activas = {
        TESIS: general.considerar_tesis,
        "coordinador_pie": general.considerar_coordinacion_pie,
        "participante_pie_financiacion_externa": general.considerar_participacion_pie,
    }
    for registro in cargos:
        if not activas.get(registro.cargo_id, True):
            continue
        a, b = intervalo(registro)
        if a > b:
            continue
        if registro.cargo_id == TESIS:
            tesis.append((a, b))
        else:
            por_cargo[registro.cargo].append((a, b))
    for cargo, periodos in por_cargo.items():
        # Los días comunes del mismo cargo se reconocen una sola vez.
        unidos = []
        for a, b in sorted(periodos):
            if unidos and a <= unidos[-1][1]:
                unidos[-1] = (unidos[-1][0], max(unidos[-1][1], b))
            else:
                unidos.append((a, b))
        for a, b in unidos:
            concepto = "pie" if cargo.pk in activas else "cargos"
            reducciones[concepto] += linea(a, b, cargo.nombre, aplicar_tope(cargo), "Reducción")
    tutelas = [t for t in trabajos if t.modalidad == "tesis" and t.tutor_id == persona.pk]
    if general.considerar_tesis and tutelas:
        if tesis:
            avisos.append("Las tesis detalladas sustituyen el nombramiento genérico de tutoría doctoral.")
        tesis = [intervalo(t) for t in tutelas if intervalo(t)[0] <= intervalo(t)[1]]
    if tesis:
        for a, b, n, horas in tramos_tesis(tesis, regla_tesis or Cargo.objects.get(pk=TESIS)):
            reducciones["tesis"] += linea(a, b, f"Tutoría doctoral ({n})", horas, "Reducción")
    gestion = sum(reducciones.values())
    neto = (bruto - gestion) / dias
    return dict(filas=sorted(filas, key=lambda f: f["inicio"]), avisos=avisos, bruto=bruto / dias,
                gestion=gestion / dias, capacidad=neto, anual=neto * SEMANAS_CURSO,
                reducciones={k: v / dias for k, v in reducciones.items()},
                carga=docencia_registrada(clases, trabajos, general))


def tramos_clase(clase):
    # El destino registra el periodo completo. Los orígenes solo registran sus horas separadas.
    fusion = next(iter(clase.fusiones_entrantes.all()), None)
    if fusion:
        separado = Fraction(fusion.semana - 1, SEMANAS)
        yield clase.centro, separado
        yield fusion.centro, 1 - separado
    else:
        yield clase.centro, 1


def factor_centro(asignatura, centro, referencia):
    if not asignatura or (asignatura.responsabilidad or 0) <= 0:
        return 1, "Sin responsabilidad positiva registrada"
    if centro == referencia:
        return 1, "Centro de referencia"
    if not centro.campus_id or not referencia.campus_id:
        return 1, "Falta asignar campus"
    if centro.campus_id == referencia.campus_id:
        return 1, "Mismo campus"
    return Fraction(3, 2), "Otro centro y campus"


def resumen_horas(base, total, semanas):
    return dict(base=decimal_de_horas(base), total=decimal_de_horas(total),
                media=decimal_de_horas(total / semanas))


def lista_factores(horas_por_factor):
    return [(decimal_de_horas(horas), decimal_de_horas(factor))
            for factor, horas in sorted(horas_por_factor.items())]


def clases_por_persona(curso, personas):
    horas = (HorasDeClase.objects.filter(docente__curso=curso, docente__persona_id__in=personas, clase__curso=curso)
             .values("docente__persona_id", "clase_id").annotate(total=Sum("horas")))
    clases = GrupoClase.objects.filter(pk__in={h["clase_id"] for h in horas}).select_related("centro").prefetch_related(
        Prefetch("matriculas", queryset=MatriculaEnClase.objects.select_related("asignatura__titulacion")),
        "fusiones_entrantes__centro",
    )
    por_id = {clase.pk: clase for clase in clases}
    reparto = defaultdict(list)
    for h in horas:
        reparto[h["docente__persona_id"]].append((por_id[h["clase_id"]], h["total"]))
    return reparto


def carga_asignaturas(clases, referencia):
    por_periodo = defaultdict(lambda: defaultdict(lambda: defaultdict(Fraction)))
    for clase, horas_clase in clases:
        asignaturas = [m.asignatura for m in clase.matriculas.all()] or [None]
        # Mismo reparto por matrícula que en calculo_docente, sin redondear grupos compartidos.
        parte = Fraction(horas_clase) / len(asignaturas)
        for centro, fraccion in tramos_clase(clase):
            centro = centro or referencia
            for asignatura in asignaturas:
                factor, motivo = factor_centro(asignatura, centro, referencia)
                por_periodo[clase.periodo][asignatura][factor, centro.pk, motivo] += parte * fraccion

    bloques = []
    curso_completo = defaultdict(Fraction)
    periodos = (("1S", "Primer semestre"), ("2S", "Segundo semestre"),
                ("A", "Anual"), ("I", "Indeterminada"))
    for periodo, nombre in periodos:
        subtotal = defaultdict(Fraction)
        semanas = SEMANAS if periodo in ("1S", "2S") else SEMANAS_CURSO
        filas = []
        base = total = Fraction()
        for asignatura, reparto in por_periodo[periodo].items():
            detalle = []
            registradas = computadas = Fraction()
            for (factor, centro, motivo), horas in sorted(reparto.items()):
                detalle.append((centro, motivo, decimal_de_horas(horas), decimal_de_horas(factor)))
                registradas += horas
                computadas += horas * factor
                subtotal[factor] += horas
                curso_completo[factor] += horas
            base += registradas
            total += computadas
            filas.append(dict(nombre=str(asignatura) if asignatura else "Sin asignatura",
                              detalle=detalle, **resumen_horas(registradas, computadas, semanas)))
        if filas or semanas == SEMANAS:
            bloques.append(dict(nombre=nombre, filas=sorted(filas, key=lambda f: f["nombre"]),
                                semanas=semanas, factores=lista_factores(subtotal), **resumen_horas(base, total, semanas)))
    anual = sum((factor * horas for factor, horas in curso_completo.items()), Fraction())
    return bloques, lista_factores(curso_completo), decimal_de_horas(anual)


def docencia_registrada(clases, trabajos_curso, general):
    bloques, factores, clases = carga_asignaturas(clases, general.centro_referencia)
    trabajos = [t for t in computables(trabajos_curso)
                if general.considerar_tft and t.modalidad == general.modalidad_tft]
    ects = sum((t.parte for t in trabajos), Decimal(0))
    tft = horas_tft(ects)
    total = clases + tft * SEMANAS_CURSO
    return {
        "bloques": bloques, "factores": factores, "trabajos": trabajos, "tramos": list(tramos_tft(ects)),
        "sin_semestre": sum(b["total"] for b in bloques[2:]), "semanas_curso": SEMANAS_CURSO,
        "ects": ects, "tft": tft, "horas_tft": tft * SEMANAS_CURSO,
        "total": total, "media": total / SEMANAS_CURSO,
    }
