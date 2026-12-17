from dataclasses import dataclass

from .cambios_tribunal import ETIQUETAS, PAPELES, titulares
from .cursos import acceso_tribunales
from .listados import texto_busqueda
from .models import Asignatura, Curso, DocenteCurso, Tribunal


@dataclass(frozen=True)
class Puesto:
    etiqueta: str
    actual: DocenteCurso | None
    anterior: DocenteCurso | None
    cambiado: bool
    solicitud: dict | None = None


class ComparacionTribunales:
    def __init__(self, curso, actor, *, antiguedad=1):
        anterior = Curso.objects.select_related("fase").filter(pk=curso.pk - antiguedad).first()
        self.curso_anterior = anterior if anterior and acceso_tribunales(actor, anterior) else None
        self.fichas = set()
        self.tribunales = {}
        self.alias = {}
        if self.curso_anterior:
            for codigo, plan, acronimo, nombre in Asignatura.objects.filter(titulacion__curso=anterior).values_list(
                "codigo", "titulacion__codigo", "titulacion__acronimo", "titulacion__nombre",
            ):
                self.fichas.add((plan, codigo))
                for alias in (acronimo, nombre):
                    if alias:
                        self.alias.setdefault(texto_busqueda(alias), set()).add(plan)
            for tribunal in Tribunal.objects.filter(curso=anterior).select_related(
                "ficha_asignatura__titulacion", *PAPELES, *(f"{papel}__persona" for papel in PAPELES),
            ):
                clave = self.clave(tribunal)
                if tribunal.ficha_asignatura_id or clave not in self.tribunales:
                    self.tribunales[clave] = tribunal

    def clave(self, tribunal):
        if tribunal.ficha_asignatura_id:
            ficha = tribunal.ficha_asignatura
            return (ficha.titulacion.codigo, ficha.codigo)
        plan = tribunal.titulacion
        alias = self.alias.get(texto_busqueda(plan), set())
        if (plan, tribunal.codigo) not in self.fichas and len(alias) == 1:
            plan = next(iter(alias))
        return (plan, tribunal.codigo)

    def puestos(self, tribunal, solicitudes=None):
        clave = self.clave(tribunal)
        previo = self.tribunales.get(clave)
        nueva = bool(self.curso_anterior and clave not in self.fichas and previo is None)
        anteriores = titulares(previo)
        solicitudes = solicitudes or {}
        return [
            Puesto(ETIQUETAS[papel], actual, anteriores[papel],
                   bool(self.curso_anterior and (nueva or identidad(actual) != identidad(anteriores[papel]))),
                   solicitudes.get(papel, (None, None))[1])
            for papel, actual in titulares(tribunal).items()
        ], nueva


def identidad(docente):
    if docente is None:
        return None
    if docente.persona_id:
        return ("interno", docente.persona_id)
    return (docente.tipo, texto_busqueda(docente.nombre))
