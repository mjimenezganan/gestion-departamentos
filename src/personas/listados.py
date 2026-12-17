from unicodedata import combining, normalize

from django.urls import reverse


def texto_busqueda(texto):
    normalizado = normalize("NFKD", texto.casefold())
    return " ".join("".join(letra for letra in normalizado if not combining(letra)).split())


def coincide_busqueda(texto, terminos):
    normalizado = texto_busqueda(texto)
    return all(termino in normalizado for termino in terminos)


def url_con_filtros(request, vista, **kwargs):
    return reverse(vista, kwargs=kwargs, query=request.GET)


def ordenar(request, registros, criterios, *, inicial, segundo_inicial="", un_criterio=False):
    opciones = {clave: (etiqueta, campo) for clave, etiqueta, campo in criterios}
    opciones.update({f"-{clave}": (f"{etiqueta} (descendente)", f"-{campo}")
                     for clave, etiqueta, campo in criterios})
    primero = request.GET.get("orden", inicial)
    segundo = segundo_inicial if un_criterio else request.GET.get("desempate", segundo_inicial)
    primero = primero if primero in opciones else inicial
    campos = [opciones[primero][1]]
    if segundo in opciones and segundo.lstrip("-") != primero.lstrip("-"):
        campos.append(opciones[segundo][1])
    else:
        segundo = ""
    if isinstance(registros, list):
        for campo in reversed(campos):
            nombre = campo.lstrip("-")
            registros.sort(key=lambda registro: getattr(registro, nombre).casefold(), reverse=campo.startswith("-"))
    else:
        registros = registros.order_by(*campos, "pk")
    return registros, {
        "criterios_orden": [(clave, etiqueta) for clave, (etiqueta, _) in opciones.items()],
        "orden": primero, "desempate": segundo,
    }
