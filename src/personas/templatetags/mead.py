from decimal import Decimal

from django import template
from django.utils.formats import number_format

from ..dedicacion import ects_efectivos

register = template.Library()
register.filter("ects_efectivos", ects_efectivos)


@register.filter
def cifra_mead(valor):
    """Hasta cuatro decimales, sin ceros finales ni notación científica."""
    return number_format(round(Decimal(valor), 4).normalize())
