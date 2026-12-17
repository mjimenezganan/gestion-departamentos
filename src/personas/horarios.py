def minutos(hora):
    return hora.hour * 60 + hora.minute


def total_minutos(tutorias):
    return sum(minutos(tutoria.fin) - minutos(tutoria.inicio) for tutoria in tutorias)


def duracion(total):
    horas, resto = divmod(total, 60)
    if not horas and resto:
        return f"{resto} min"
    return f"{horas} h {resto} min" if resto else f"{horas} h"
