from django import forms
from django.core.validators import RegexValidator

from .models import Cargo, CargoAnual, Persona, Responsabilidad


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
    cargos_anuales = forms.ModelMultipleChoiceField(
        label="Cargos del curso", queryset=Cargo.objects.none(), required=False, widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = Persona
        fields = ["first_name", "last_name", "email", "colectivo", "categoria", "area", "despacho", "cargos_anuales", "is_active"]
        labels = {"is_active": "Acceso habilitado", "area": "Área de conocimiento", "categoria": "Categoría"}

    def __init__(self, *args, curso, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].max_length = 150
        self.fields["is_active"].help_text = "Al desmarcarlo se da de baja el acceso, se cierran las sesiones y se conserva la ficha y su historial."
        if curso is None:
            del self.fields["cargos_anuales"]
            return
        self.fields["cargos_anuales"].disabled = not curso.fase.editar_cargos
        self.fields["cargos_anuales"].queryset = Cargo.objects.exclude(
            pk__in=[*Responsabilidad.Tipo.values, "coordinador_pie"],
        )
        if self.instance.pk:
            self.initial["cargos_anuales"] = list(CargoAnual.objects.filter(
                persona=self.instance, curso=curso,
            ).values_list("cargo_id", flat=True))

    def clean_email(self):
        email = correo_upm(self.cleaned_data["email"])
        if len(email) > 150:
            raise forms.ValidationError("El correo debe tener como máximo 150 caracteres.")
        if email in Responsabilidad.CORREOS.values():
            raise forms.ValidationError("Introduce el correo nominativo de la persona.")
        if Persona.objects.exclude(pk=self.instance.pk).filter(username=email).exists():
            raise forms.ValidationError("Ese correo ya está reservado como usuario de otra cuenta.")
        return email

    def clean(self):
        datos = super().clean()
        if datos.get("colectivo") == Persona.Colectivo.PTGAS:
            datos.update(categoria=None, area=None, despacho="", cargos_anuales=[])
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


class TraspasoForm(CredencialForm):
    titular = forms.ModelChoiceField(label="Titular", queryset=Persona.objects.none())
    field_order = ["titular", "clave", "repetir"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["titular"].queryset = Persona.objects.filter(is_active=True, colectivo=Persona.Colectivo.PROFESORADO)
        self.fields["titular"].label_from_instance = lambda persona: persona.get_full_name()
