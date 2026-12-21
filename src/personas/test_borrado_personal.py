from datetime import time, timedelta
from io import StringIO

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from . import models as m
from .historial import aplicar_relevos, validar_cadena


class BorradoPersonal(TestCase):
    archivo = settings.ROOT / "src/operacion/personas-pruebas.json"

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_personas", str(cls.archivo), stdout=StringIO())
        cls.director = m.Persona.objects.get(email="direccion.pruebas@upm.es")
        cls.secretaria = m.Persona.objects.get(email="secretaria.pruebas@upm.es")
        cls.docente = m.Persona.objects.get(email="docente.pruebas@upm.es")
        cls.tipo = m.Responsabilidad.Tipo.DIRECCION

    def eliminar(self, persona):
        url = reverse("eliminar_persona", args=[persona.pk])
        self.assertRedirects(self.client.post(url, {"nombre": persona.get_full_name()}), reverse("directorio"))
        self.assertFalse(m.Persona.objects.filter(pk=persona.pk).exists())

    def test_confirmacion_y_permisos(self):
        url = reverse("eliminar_persona", args=[self.director.pk])
        for actor in (self.director, self.docente, m.Persona.objects.get(colectivo="ptgas")):
            self.client.force_login(actor)
            self.assertEqual(self.client.post(url, {"nombre": self.director.get_full_name()}).status_code, 403)
        self.client.force_login(self.secretaria)
        self.assertContains(self.client.get(reverse("editar", args=[self.director.pk])), url)
        self.assertContains(self.client.get(url), "Se borrarán definitivamente")
        self.assertContains(self.client.post(url, {"nombre": "Dirección"}), "El nombre no coincide")
        self.assertTrue(self.director.dirige)

    def test_eliminar_director_anterior_permite_corregir_inicio(self):
        hoy = timezone.localdate()
        self.client.force_login(self.secretaria)
        self.assertRedirects(self.client.post(reverse("traspasar", args=[self.tipo]),
                                            {"titular": self.docente.pk, "fecha": hoy}), reverse("directorio"))
        self.docente.refresh_from_db()
        self.client.force_login(self.docente)
        self.eliminar(self.director)
        mandato = self.docente.nombramiento_set.get(mandato=True)
        inicio = hoy - timedelta(days=500)
        enlace = reverse("periodo", args=[self.docente.pk, "cargo", mandato.pk])
        self.assertEqual(self.client.post(enlace, {"inicio": inicio}).status_code, 302)
        mandato.refresh_from_db()
        self.assertEqual(mandato.inicio, inicio)
        self.assertTrue(self.docente.dirige)
        call_command("cargar_personas", str(self.archivo), solo_inicial=True, stdout=StringIO())
        self.assertFalse(m.Persona.objects.filter(email=self.director.email).exists())

    def test_vacante_con_relevo_previsto(self):
        hoy = timezone.localdate()
        futuro = hoy + timedelta(days=5)
        self.client.force_login(self.secretaria)
        url = reverse("traspasar", args=[self.tipo])
        self.assertRedirects(self.client.post(url, {"titular": self.docente.pk, "fecha": futuro}), reverse("directorio"))
        self.eliminar(self.director)
        aplicar_relevos()
        self.assertIsNone(m.Responsabilidad.objects.get(pk=self.tipo).titular)
        self.assertFalse(self.docente.dirige)
        self.assertRedirects(self.client.post(url, {"titular": self.secretaria.pk, "fecha": hoy - timedelta(days=40)}),
                             reverse("directorio"), fetch_redirect_response=False)
        self.assertEqual(self.secretaria.nombramiento_set.get(cargo_id=self.tipo).fin, futuro - timedelta(days=1))
        validar_cadena(self.tipo)

    def test_datos_vinculados_y_compartidos(self):
        self.client.force_login(self.secretaria)
        anterior = Client()
        anterior.force_login(self.docente)
        sesion = anterior.session.session_key
        curso = m.Curso.objects.get(pk=2026)
        docente = m.DocenteCurso.objects.get(curso=curso, persona=self.docente)
        otro = m.DocenteCurso.objects.get(curso=curso, persona=self.director)
        tribunal = m.Tribunal.objects.create(curso=curso, coordinador=docente, vocal=otro)
        m.CambioTribunal.objects.create(autor=self.director, tribunal=tribunal, cambios={
            "vocal": {"anterior": {"id": otro.pk}, "nuevo": {"id": docente.pk}}})
        m.MiembroComision.objects.create(curso=curso, docente=docente)
        grupo = m.GrupoClase.objects.create(curso=curso, periodo="1S")
        m.HorasDeClase.objects.create(clase=grupo, docente=docente, horas=3)
        m.Tutoria.objects.create(curso=curso, persona=self.docente, dia=1, inicio=time(9), fin=time(10))
        m.Trabajo.objects.create(curso=curso, modalidad="tesis", alumno="Tesis", tutor=self.docente)
        for tutor, cotutor in [(self.director, self.docente), (self.docente, self.director)]:
            m.Trabajo.objects.create(curso=curso, modalidad="real", tutor=tutor, cotutor=cotutor, ects=12, aprobado=True)
        self.eliminar(self.docente)
        self.assertFalse(m.DocenteCurso.objects.filter(pk=docente.pk).exists())
        self.assertFalse(Session.objects.filter(pk=sesion).exists())
        self.assertFalse(grupo.horas.exists())
        tribunal.refresh_from_db()
        self.assertIsNone(tribunal.coordinador)
        self.assertEqual(tribunal.vocal, otro)
        self.assertFalse(tribunal.cambios.exists())
        self.assertEqual([t.parte for t in m.Trabajo.objects.all()], [6, 6])
        self.assertTrue(m.Auditoria.objects.filter(accion="eliminar_persona", actor=self.secretaria).exists())

    def test_borrar_sucesor_conserva_titular(self):
        self.client.force_login(self.secretaria)
        self.client.post(reverse("traspasar", args=[self.tipo]),
                         {"titular": self.docente.pk, "fecha": timezone.localdate() + timedelta(days=3)})
        self.assertIsNotNone(self.director.nombramiento_set.get(mandato=True).fin)
        self.eliminar(self.docente)
        self.assertIsNone(self.director.nombramiento_set.get(mandato=True).fin)
        self.assertTrue(self.director.dirige)

    def test_borrar_titular_sin_relevo(self):
        self.client.force_login(self.secretaria)
        self.eliminar(self.director)
        self.assertIsNone(m.Responsabilidad.objects.get(pk=self.tipo).titular)
        self.assertTrue(self.secretaria.dirige)
        self.assertRedirects(self.client.post(reverse("traspasar", args=[self.tipo]), {
            "titular": self.docente.pk, "fecha": timezone.localdate() - timedelta(days=300),
        }), reverse("directorio"))
        self.assertTrue(self.docente.dirige)
