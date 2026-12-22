from django import forms
from django.core.validators import RegexValidator
from django.utils import timezone

from .models import Nombramiento, PeriodoCategoria, Persona, Responsabilidad


def correo_upm(valor):
    email = valor.strip().lower()
    if not email.endswith("@upm.es"):
        raise forms.ValidationError("Introduce una dirección institucional @upm.es.")
    return email


class SolicitudAcceso(forms.Form):
    email = forms.EmailField(label="Correo UPM", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))

    def clean_email(self):
        return correo_upm(self.cleaned_data["email"])


class ConfirmacionAcceso(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput, validators=[RegexValidator(r"\A[A-Za-z0-9_-]{43}\Z")])


class AccesoLocal(forms.Form):
    usuario = forms.CharField(label="Usuario", max_length=150, widget=forms.TextInput(attrs={"autocomplete": "username"}))
    contrasena = forms.CharField(label="Contraseña", max_length=512, strip=False,
                                widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class PersonaForm(forms.ModelForm):
    campos_profesorado = ("area", "despacho", "unidad_docente", "grupo", "unidad_gasto")

    class Meta:
        model = Persona
        fields = ["first_name", "last_name", "email", "despacho", "colectivo", "area",
                  "unidad_docente", "grupo", "unidad_gasto", "is_active"]
        labels = {"is_active": "Acceso habilitado", "area": "Área de conocimiento"}

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].max_length = 150
        self.fields["is_active"].help_text = "Al desmarcarlo se da de baja el acceso, se cierran las sesiones y se conserva la ficha y su historial."

    def clean_email(self):
        email = correo_upm(self.cleaned_data["email"])
        if len(email) > 150:
            raise forms.ValidationError("El correo debe tener como máximo 150 caracteres.")
        if Persona.objects.exclude(pk=self.instance.pk).filter(username=email).exists():
            raise forms.ValidationError("Ese correo ya está reservado como usuario de otra cuenta.")
        return email

    def clean(self):
        datos = super().clean()
        if datos.get("colectivo") == Persona.Colectivo.PTGAS:
            datos.update(area=None, despacho="", unidad_docente=None, grupo=None, unidad_gasto=None)
        return datos


class CredencialForm(forms.Form):
    clave = forms.CharField(label="Nueva contraseña local", max_length=512, strip=False,
                            widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    repetir = forms.CharField(label="Repetir contraseña", max_length=512, strip=False,
                              widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def clean(self):
        data = super().clean()
        if data.get("clave") != data.get("repetir"):
            self.add_error("repetir", "Las contraseñas deben coincidir.")
        return data


class CuentaForm(CredencialForm):
    email = forms.EmailField(label="Correo de la cuenta", max_length=150)
    field_order = ["email", "clave", "repetir"]

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class TraspasoForm(forms.Form):
    titular = forms.ModelChoiceField(label="Titular", queryset=Persona.objects.none())
    fecha = forms.DateField(label="Primer día del nuevo titular", initial=timezone.localdate,
                            widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["titular"].queryset = Persona.objects.filter(is_active=True, colectivo=Persona.Colectivo.PROFESORADO)
        self.fields["titular"].label_from_instance = lambda persona: persona.get_full_name()


class FiguraForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        from .mead_catalogo import AYUDANTE_DOCTOR
        super().__init__(*args, **kwargs)
        campo = self.fields["categoria"]
        campo.queryset = campo.queryset.exclude(nombre=AYUDANTE_DOCTOR)
        if self.instance.pk and self.instance.categoria.nombre == AYUDANTE_DOCTOR:
            campo.help_text = "El contrato no indica el régimen. Selecciona LOU o LOSU antes de guardar."

    class Meta:
        model = PeriodoCategoria
        fields = ["categoria", "inicio", "fin"]
        widgets = {campo: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}) for campo in ("inicio", "fin")}


class NombramientoForm(forms.ModelForm):
    sucesor = forms.ModelChoiceField(label="Titular al día siguiente", queryset=Persona.objects.none(), required=False)

    class Meta:
        model = Nombramiento
        fields = ["cargo", "inicio", "fin"]
        widgets = FiguraForm.Meta.widgets

    def __init__(self, *args, dirige, **kwargs):
        super().__init__(*args, **kwargs)
        cargo = self.fields["cargo"]
        if self.instance.cargo_id != "tutor_tesis_doctoral":
            cargo.queryset = cargo.queryset.exclude(pk="tutor_tesis_doctoral")
        if self.instance.mandato:
            cargo.disabled = True
            cargo.help_text = "Este mandato controla el acceso administrativo. Para cambiar el titular, usa Traspasar."
        elif dirige:
            cargo.help_text = ("Los cargos pueden coincidir en fechas. Registrar Dirección o Secretaría aquí "
                               "no concede acceso administrativo. Para cambiar el titular, usa Traspasar.")
        else:
            cargo.queryset = cargo.queryset.exclude(pk__in=Responsabilidad.Tipo.values)
        if self.instance.mandato and self.instance.vigente and not self.instance.fin:
            campo = self.fields["sucesor"]
            campo.queryset = Persona.objects.filter(is_active=True, colectivo="pdi").exclude(pk=self.instance.persona_id)
            campo.label_from_instance = lambda p: p.get_full_name()
            campo.help_text = "Obligatorio al fijar el último día."
        else:
            del self.fields["sucesor"]
