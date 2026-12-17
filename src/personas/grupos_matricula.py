from django import forms

from .models import Asignatura


class GrupoMatriculaForm(forms.Form):
    periodo = forms.ChoiceField(choices=Asignatura.PERIODOS, label="Impartición")
    codigo_grupo = forms.CharField(max_length=32, label="Código")
    nombre_grupo = forms.CharField(max_length=200, label="Nombre")
    idioma = forms.CharField(max_length=32, required=False, label="Idioma")
    excluido = forms.BooleanField(required=False, label="Excluir del cómputo")


class GruposMatriculaBase(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        codigos = set()
        for form in self.forms:
            datos = form.cleaned_data
            if not datos or datos.get("DELETE"):
                continue
            clave = (datos["periodo"], datos["codigo_grupo"].casefold())
            if clave in codigos:
                form.add_error("codigo_grupo", "Ya existe ese grupo en el mismo periodo.")
            codigos.add(clave)

    def grupos(self):
        resultado = {}
        for form in self.forms:
            datos = form.cleaned_data
            if datos and not datos.get("DELETE"):
                grupo = {
                    campo: datos[campo] for campo in ("codigo_grupo", "nombre_grupo", "idioma")
                }
                if datos["excluido"]:
                    grupo["excluido"] = True
                resultado.setdefault(datos["periodo"], []).append(grupo)
        return resultado


def claves_grupos_computables(asignatura):
    for periodo in asignatura.periodos:
        for grupo in asignatura.imparticion.get(periodo, []):
            if isinstance(grupo, dict):
                if grupo.get("excluido"):
                    continue
                codigo = grupo.get("codigo_grupo") or "Sin código"
            else:
                codigo = str(grupo)
            yield periodo, codigo


def grupos_computables(asignatura):
    return [f"{codigo} ({periodo})" for periodo, codigo in claves_grupos_computables(asignatura)]


GruposMatricula = forms.formset_factory(
    GrupoMatriculaForm, formset=GruposMatriculaBase, extra=0, can_delete=True, max_num=150, validate_max=True,
)


def formulario_grupos(request, asignatura):
    datos = request.POST if request.method == "POST" and "grupos-TOTAL_FORMS" in request.POST else None
    inicial = [
        {**grupo, "periodo": periodo}
        for periodo, grupos in (asignatura.imparticion if asignatura else {}).items()
        for grupo in grupos
    ]
    return GruposMatricula(datos, initial=inicial, prefix="grupos")
