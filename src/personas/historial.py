"""Relevos por días completos. Las escrituras bloquean primero ambas responsabilidades."""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from . import seguridad
from .models import Nombramiento, Persona, Responsabilidad


DIA = timedelta(days=1)


def directivos_pendientes():
    return Nombramiento.objects.filter(mandato=True, cargo_id__in=Responsabilidad.Tipo.values).filter(
        Q(fin=None) | Q(fin__gte=timezone.localdate())
    )


def validar_cadena(tipo):
    periodos = Nombramiento.objects.filter(mandato=True, cargo_id=tipo).reverse()
    anterior = None
    for periodo in periodos:
        if anterior and (not anterior.fin or anterior.fin == date.max or anterior.fin + DIA != periodo.inicio):
            raise ValidationError("Los mandatos deben ser consecutivos, sin solapes ni vacantes.")
        anterior = periodo
    vacante = Responsabilidad.objects.filter(pk=tipo, titular=None).exists()
    if vacante and not periodos.exclude(inicio__gt=timezone.localdate()).exists():
        # Al eliminar al titular se conservan los relevos futuros.
        if not anterior or not anterior.fin:
            return
    if not anterior or anterior.fin or not periodos.vigentes().exists():
        raise ValidationError("Debe haber un titular hoy y un último mandato sin fecha de fin.")


def retirar_mandatos(persona, roles):
    """Desvincular una ficha sin atribuir su pasado a otro titular."""
    hoy = timezone.localdate()
    for rol in roles.values():
        mandatos = Nombramiento.objects.filter(mandato=True, cargo_id=rol.pk)
        eliminados = list(mandatos.filter(persona=persona))
        if rol.titular_id == persona.pk:
            rol.titular = None
            rol.save(update_fields=["titular"])
        for periodo in eliminados:
            if periodo.inicio and periodo.inicio > hoy:
                # Como en la cancelación manual, prolongar el mandato precedente.
                mandatos.filter(fin=periodo.inicio - DIA).update(fin=periodo.fin)
            elif periodo.inicio:
                # Los mandatos anteriores a un hueco siguen siendo historial docente.
                mandatos.filter(fin__lt=periodo.inicio).update(mandato=False)
        if eliminados:
            mandatos.filter(persona=persona).delete()
            validar_cadena(rol.pk)


def activar(rol, nuevo):
    anterior = rol.titular
    rol.titular = nuevo
    rol.save(update_fields=["titular"])
    if anterior and anterior != nuevo:
        seguridad.revocar(anterior, acceso_local=not anterior.administra)
    seguridad.revocar(nuevo)


def aplicar_relevos():
    # Comprobar antes de resolver la sesión, también tras varios días sin peticiones.
    coincidente = Responsabilidad.objects.filter(pk=OuterRef("cargo_id"), titular_id=OuterRef("persona_id"))
    pendientes = Nombramiento.objects.vigentes().filter(
        ~Exists(coincidente), mandato=True, cargo_id__in=Responsabilidad.Tipo.values,
    )
    if not pendientes.exists():
        return
    with transaction.atomic():
        roles = seguridad.bloquear_responsabilidades()
        for periodo in pendientes.select_related("persona"):
            activar(roles[periodo.cargo_id], periodo.persona)
            seguridad.auditar(None, periodo.persona, "activar_relevo", cargo=periodo.cargo_id)


@transaction.atomic
def traspaso(rol, nuevo, fecha):
    hoy = timezone.localdate()
    if rol.titular_id and fecha < hoy:
        raise ValidationError("El relevo debe entrar en vigor hoy o en una fecha posterior.")
    if nuevo == rol.titular:
        raise ValidationError("Selecciona a otra persona para el relevo.")
    if rol.titular_id:
        actual = Nombramiento.objects.vigentes().get(mandato=True, cargo_id=rol.pk)
        if actual.fin:
            raise ValidationError("Ya hay un relevo programado. Cancélalo antes de cambiarlo.")
        actual.fin = fecha - DIA
        actual.clean()
        actual.save(update_fields=["fin"])
    fin = None
    if not rol.titular_id:
        if fecha > hoy:
            raise ValidationError("Para cubrir una vacante indica hoy o una fecha anterior.")
        siguiente = Nombramiento.objects.filter(mandato=True, cargo_id=rol.pk, inicio__gt=hoy).order_by("inicio").first()
        if siguiente:
            fin = siguiente.inicio - DIA
    periodo = Nombramiento.objects.filter(mandato=False, persona=nuevo, cargo_id=rol.pk, inicio=fecha, fin=fin).first()
    if not periodo:
        periodo = Nombramiento(persona=nuevo, cargo_id=rol.pk, inicio=fecha, fin=fin)
    periodo.mandato = True
    periodo.clean()
    periodo.save()
    validar_cadena(rol.pk)
    if fecha <= hoy:
        activar(rol, nuevo)


@transaction.atomic
def guardar_mandato(periodo, rol, sucesor, borrar):
    if borrar:
        if not periodo.inicio or periodo.inicio <= timezone.localdate():
            raise ValidationError("No se puede dejar el cargo vacante.")
        anterior = Nombramiento.objects.filter(mandato=True, cargo_id=rol.pk, fin=periodo.inicio - DIA)
        anterior.update(fin=periodo.fin)
        periodo.delete()
    elif periodo.pk and periodo.fin and not Nombramiento.objects.get(pk=periodo.pk).fin:
        if not sucesor or periodo.fin == date.max:
            raise ValidationError("Indica quién ocupará el cargo al día siguiente del cese.")
        if periodo.persona_id != rol.titular_id:
            raise ValidationError("Cancela primero el relevo previsto.")
        periodo.fin, fecha = None, periodo.fin + DIA
        periodo.save(update_fields=["inicio"])
        traspaso(rol, sucesor, fecha)
    else:
        if sucesor:
            raise ValidationError("Indica sucesor únicamente al cerrar el mandato vigente.")
        periodo.save()
    validar_cadena(rol.pk)
    vigente = Nombramiento.objects.vigentes().filter(mandato=True, cargo_id=rol.pk).first()
    if (vigente.persona_id if vigente else None) != rol.titular_id:
        raise ValidationError("Utiliza el traspaso para cambiar el titular actual.")


def cargos_con_solapes(persona):
    """Comparar los cargos propios y, para Dirección y Secretaría, los de otros titulares."""
    propios = list(persona.nombramiento_set.select_related("cargo"))
    directivos = {fila.cargo_id for fila in propios if fila.directivo}
    otros = list(Nombramiento.objects.filter(cargo_id__in=directivos).exclude(
        persona=persona).select_related("persona", "cargo"))
    for fila in propios:
        fila.solapes = []
        for otro in propios + otros:
            if fila.pk == otro.pk:
                continue
            ajeno = otro.persona_id != persona.pk
            if ajeno and otro.cargo_id != fila.cargo_id:
                continue
            inicio = max(fila.inicio or date.min, otro.inicio or date.min)
            fin = min(fila.fin or date.max, otro.fin or date.max)
            if inicio <= fin:
                fila.solapes.append({
                    "cargo": otro.cargo, "titular": otro.persona.get_full_name() if ajeno else "",
                    "inicio": inicio if inicio != date.min else None, "fin": fin if fin != date.max else None,
                })
    return propios
