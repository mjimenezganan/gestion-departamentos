from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from .models import CambioTribunal, DocenteCurso

PAPELES = ("coordinador", "secretario", "vocal", "suplente")
ETIQUETAS = dict(zip(PAPELES, ("Coordinador/Presidente", "Secretario", "Vocal", "Suplente")))


def tipos_para(papel):
    if papel == "coordinador":
        return (DocenteCurso.Tipo.INTERNO,)
    return (DocenteCurso.Tipo.INTERNO, DocenteCurso.Tipo.EXTERNO)


def titulares(tribunal):
    return {papel: getattr(tribunal, papel) if tribunal else None for papel in PAPELES}


def datos_miembro(docente):
    return {"id": docente.pk, "nombre": str(docente)} if docente else {"id": None, "nombre": "Sin designar"}


def registrar_cambio(tribunal, actor, anteriores, nuevos, estado):
    cambios = {
        papel: {"etiqueta": ETIQUETAS[papel], "anterior": datos_miembro(anteriores[papel]), "nuevo": datos_miembro(nuevos[papel])}
        for papel in PAPELES if anteriores[papel] != nuevos[papel]
    }
    if cambios:
        return CambioTribunal.objects.create(tribunal=tribunal, autor=actor, estado=estado, cambios=cambios)
    return None


def ultimas_solicitudes(solicitudes):
    """Las solicitudes se reciben de la más reciente a la más antigua."""
    ultimas = {}
    for solicitud in solicitudes:
        for papel, detalle in solicitud.cambios.items():
            ultimas.setdefault(papel, (solicitud.pk, detalle))
    return ultimas


def solicitudes_pendientes(tribunal_ids):
    por_tribunal = defaultdict(list)
    for solicitud in CambioTribunal.objects.filter(
        tribunal_id__in=tribunal_ids, estado=CambioTribunal.Estado.PENDIENTE,
    ):
        por_tribunal[solicitud.tribunal_id].append(solicitud)
    return por_tribunal


def aplicar_designaciones(tribunal, cambios):
    actuales = titulares(tribunal)
    solicitados = {cambio["nuevo"]["id"] for _, cambio in cambios.values()} - {None}
    disponibles = DocenteCurso.objects.filter(pk__in=solicitados, curso=tribunal.curso_id, activo=True).filter(
        Q(persona__isnull=True) | Q(persona__is_active=True, persona__colectivo="pdi"),
    )
    personas = {docente.pk: docente for docente in disponibles}
    if personas.keys() != solicitados:
        raise ValidationError("Alguna persona solicitada ya no está disponible en este curso.")
    for papel, (_, cambio) in cambios.items():
        if datos_miembro(actuales[papel])["id"] != cambio["anterior"]["id"]:
            raise ValidationError(f"El puesto de {ETIQUETAS[papel]} ha cambiado desde que se solicitó. Revisa las designaciones.")
        docente = personas.get(cambio["nuevo"]["id"])
        if docente and docente.tipo not in tipos_para(papel):
            raise ValidationError(f"La persona solicitada no puede ocupar el puesto de {ETIQUETAS[papel]}.")
        actuales[papel] = docente
    seleccion = [docente.pk for docente in actuales.values() if docente]
    coordinador = actuales["coordinador"]
    if not coordinador or not coordinador.persona_id or coordinador.tipo != DocenteCurso.Tipo.INTERNO or len(seleccion) != len(set(seleccion)):
        raise ValidationError("El tribunal necesita coordinación y una persona distinta por puesto.")
    for papel, docente in actuales.items():
        setattr(tribunal, papel, docente)
    tribunal.save(update_fields=PAPELES)


def aceptar_solicitudes(tribunal, actor, solicitudes, ultimas):
    aplicar_designaciones(tribunal, ultimas)
    revisado = timezone.now()
    for solicitud in solicitudes:
        aplicados = []
        for papel, detalle in solicitud.cambios.items():
            if solicitud.pk == ultimas[papel][0]:
                detalle["resolucion"] = "Aplicada"
                aplicados.append(papel)
            else:
                detalle["resolucion"] = "Sustituida por una solicitud posterior"
        solicitud.estado = CambioTribunal.Estado.APLICADO if aplicados else CambioTribunal.Estado.RECHAZADO
        solicitud.revisor = actor
        solicitud.revisado = revisado
    CambioTribunal.objects.bulk_update(solicitudes, ["cambios", "estado", "revisor", "revisado"])


def rechazar_solicitud(solicitud, actor):
    if solicitud.estado != CambioTribunal.Estado.PENDIENTE:
        raise ValidationError("La solicitud ya se ha resuelto.")
    solicitud.estado = CambioTribunal.Estado.RECHAZADO
    solicitud.revisor = actor
    solicitud.revisado = timezone.now()
    solicitud.save(update_fields=["estado", "revisor", "revisado"])
