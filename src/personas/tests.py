import csv
import io
import json
import secrets
import smtplib
import ssl
import tempfile
from collections import defaultdict
from datetime import time, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile
from xml.etree import ElementTree

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase
from django.urls import get_script_prefix, reverse, set_script_prefix
from django.utils import timezone
from django.utils.html import strip_tags

from correo_local import ErrorDirectorioCorreo, Solicitud, descontar_cuota, mensaje, resolver_destino
from .apiupm import ApiUPM, ErrorApiUPM
from .cotejo_apolo import CABECERA
from .copias import (TODO, Alcance, PERMISOS_ANUALES_ANTERIORES, PERMISOS_AUTORIZACIONES, crear_copias, filas,
                     guardar_zip, leer_copia, listar_copias, serializar)
from .models import (Area, Asignatura, Auditoria, CambioTribunal, Cargo, CargoAnual, Nombramiento, PeriodoCategoria, Categoria, ConfiguracionApiUPM,
                     ConfiguracionGeneral, Curso, DepartamentoCatalogo, GrupoDepartamento, UnidadDocente, UnidadGasto,
                     DocenteCurso, EnlaceAcceso, EscuelaUPM, FaseCurso, MiembroComision, Persona, Responsabilidad, SolicitudDocente,
                     FusionDeClase, GrupoClase, HorasDeClase, Incidencia, MatriculaEnClase, Titulacion, Trabajo, Tribunal, Tutoria)
from .seguridad import huella


def color_fondo_excel(estilos, indice, ns):
    relleno = int(estilos.find("x:cellXfs", ns)[int(indice)].get("fillId"))
    return estilos.find("x:fills", ns)[relleno].find("x:patternFill/x:fgColor", ns).get("rgb")


class AccesoYAdministracion(TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory(dir=settings.ROOT / "private")
        self.addCleanup(temporal.cleanup)
        self.backup = Path(temporal.name) / "backup"
        configuracion = self.settings(BACKUP_ROOT=self.backup)
        configuracion.enable()
        self.addCleanup(configuracion.disable)

    @classmethod
    def setUpTestData(cls):
        fixture = settings.ROOT / "src" / "operacion" / "personas-pruebas.json"
        call_command("cargar_personas", str(fixture), stdout=io.StringIO())
        cls.director = Persona.objects.get(username="direccion.pruebas@upm.es")
        cls.secretaria = Persona.objects.get(username="secretaria.pruebas@upm.es")
        cls.docente = Persona.objects.get(username="docente.pruebas@upm.es")
        cls.ptgas = Persona.objects.get(username="ptgas.pruebas@upm.es")
        cls.clave = "Bosque de Olmos 739 Azul!"
        cls.director.set_password(cls.clave)
        cls.director.save(update_fields=["password"])

    def test_incidencias_envio_buzon_y_borrado_con_permisos(self):
        enviar = reverse("enviar_incidencia")
        buzon = reverse("incidencias")
        self.assertRedirects(self.client.get(enviar), f'{reverse("acceso")}?next={enviar}')
        self.client.force_login(self.docente)
        inicio = self.client.get(reverse("inicio"))
        html = inicio.content.decode()
        self.assertLess(html.index('aria-label="Enviar incidencia"'), html.index('aria-label="Salir"'))
        self.assertNotContains(inicio, f'href="{buzon}"')
        self.assertContains(self.client.post(enviar, {"titulo": " ", "texto": " "}), "Este campo es obligatorio")
        self.assertRedirects(self.client.post(enviar, {
            "titulo": "Error de prueba", "texto": "Primera línea\n<script>texto literal</script>", "autor": self.director.pk,
        }), reverse("inicio"))
        incidencia = Incidencia.objects.get()
        self.assertEqual((incidencia.autor, incidencia.autor_nombre), (self.docente, self.docente.get_full_name()))
        detalle = reverse("incidencia", args=[incidencia.pk])
        borrar = reverse("borrar_incidencia", args=[incidencia.pk])
        for ruta in (buzon, detalle, borrar):
            self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.post(borrar, {"confirmar": "1"}).status_code, 403)
        self.client.force_login(self.director)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        self.assertEqual(self.client.get(buzon).status_code, 403)
        self.client.force_login(self.ptgas)
        with patch("personas.views.curso_actual", return_value=None):
            self.assertContains(self.client.get(reverse("inicio")), "<strong>1</strong> incidencia en el buzón.")
        vista = self.client.get(buzon)
        self.assertContains(vista, "Error de prueba")
        self.assertContains(vista, self.docente.get_full_name())
        self.assertNotContains(vista, "Primera línea")
        self.assertContains(self.client.get(detalle), "&lt;script&gt;texto literal&lt;/script&gt;")
        self.assertContains(self.client.get(borrar), "¿Quieres borrar")
        self.assertTrue(Incidencia.objects.exists())
        self.assertRedirects(self.client.post(borrar, {"confirmar": "1"}), buzon)
        self.assertFalse(Incidencia.objects.exists())

    def test_backup_de_administracion_restaura_el_buzon(self):
        incidencia = Incidencia.objects.create(autor=self.docente, autor_nombre=self.docente.get_full_name(),
                                               titulo="Incidencia en la copia", texto="Texto original")
        archivo, = crear_copias([Alcance(administracion=True)])
        _, documentos = leer_copia(archivo.parent.name, archivo.name)
        self.assertEqual(documentos["administracion.json"]["incidencias"][0]["autor_id"], self.docente.email)
        fecha = incidencia.fecha
        incidencia.delete()
        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("acceso"))
        recuperada = Incidencia.objects.get()
        self.assertEqual((recuperada.autor_id, recuperada.fecha, recuperada.texto), (self.docente.pk, fecha, "Texto original"))

    def test_borrar_curso_elimina_solo_los_datos_del_curso_confirmado(self):
        curso = Curso.objects.get(pk=2026)
        anterior = Curso.objects.create(inicio=2025)
        titulo = Titulacion.objects.create(curso=curso, codigo="10AA", borrada=True)
        materia = Asignatura.objects.create(titulacion=titulo, codigo="001", borrada=True, imparticion={"1S": ["A"]})
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Externo")
        for tipo in (DocenteCurso.Tipo.PRE, DocenteCurso.Tipo.POST, DocenteCurso.Tipo.VENIA):
            DocenteCurso.objects.create(curso=curso, tipo=tipo)
        tribunal = Tribunal.objects.create(curso=curso, ficha_asignatura=materia, coordinador=docente, vocal=externo)
        propuesta = CambioTribunal.objects.create(tribunal=tribunal, autor=self.docente, cambios={})
        resolucion = Auditoria.objects.create(actor=self.director, persona=self.director,
                                             accion="resolver_cambio_tribunal", detalle={"propuesta": propuesta.pk})
        cargo = Cargo.objects.create(codigo="prueba", nombre="Cargo de prueba")
        CargoAnual.objects.create(curso=curso, persona=self.docente, cargo=cargo)
        MiembroComision.objects.create(curso=curso, docente=externo)
        Tutoria.objects.create(curso=curso, persona=self.docente, dia=1, inicio=time(10), fin=time(12))
        otra_tutoria = Tutoria.objects.create(curso=anterior, persona=self.docente, dia=1, inicio=time(9), fin=time(11))
        otro_titulo = Titulacion.objects.create(curso=anterior, codigo=titulo.codigo)
        otra_materia = Asignatura.objects.create(titulacion=otro_titulo, codigo=materia.codigo)
        Auditoria.objects.create(persona=self.director, accion="guardar_tribunal", detalle={"curso": str(curso)})
        otra_auditoria = Auditoria.objects.create(persona=self.director, accion="importar_catalogo",
                                                 detalle={"curso": str(anterior), "origen": str(curso)})

        enlace = reverse("borrar_curso", args=[curso.pk])
        self.client.force_login(self.director)
        self.assertContains(self.client.get(reverse("gestion_cursos")), enlace)
        self.assertContains(self.client.get(enlace), "El borrado es definitivo")
        self.assertContains(self.client.post(enlace, {"confirmacion": str(anterior)}), "Escribe 2026/2027")
        self.assertTrue(Tribunal.objects.filter(pk=tribunal.pk).exists())
        self.assertRedirects(self.client.post(enlace, {"confirmacion": str(curso)}), reverse("gestion_cursos"))
        for registro in (curso, titulo, materia, docente, externo, tribunal, propuesta, resolucion):
            self.assertFalse(type(registro).objects.filter(pk=registro.pk).exists())
        for modelo in (DocenteCurso, CargoAnual, MiembroComision, Tutoria):
            self.assertFalse(modelo.objects.filter(curso_id=curso.pk).exists())
        self.assertFalse(Auditoria.objects.filter(detalle__curso=str(curso)).exists())
        for registro in (anterior, otra_tutoria, otro_titulo, otra_materia, otra_auditoria, cargo, self.docente):
            self.assertTrue(type(registro).objects.filter(pk=registro.pk).exists())
        self.assertTrue(Auditoria.objects.filter(actor=self.director, accion="borrar_curso",
                                                 detalle={"curso_eliminado": str(curso)}).exists())
        self.assertEqual(self.client.session["curso"], anterior.pk)

    def test_borrar_curso_requiere_administracion_y_csrf(self):
        enlace = reverse("borrar_curso", args=[2026])
        datos = {"confirmacion": "2026/2027"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(enlace).status_code, 403)
        self.assertEqual(self.client.post(enlace, datos).status_code, 403)
        self.client.force_login(self.director)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        self.assertEqual(self.client.post(enlace, datos).status_code, 403)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.ptgas)
        self.assertContains(client.get(enlace), "El borrado es definitivo")
        self.assertEqual(client.post(enlace, datos).status_code, 403)
        self.assertTrue(Curso.objects.filter(pk=2026).exists())

    def test_conflicto_de_borrado_conserva_los_datos_del_curso(self):
        curso = Curso.objects.get(pk=2026)
        otro_curso = Curso.objects.create(inicio=2027)
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        comision = MiembroComision.objects.create(curso=curso, docente=docente)
        otro_tribunal = Tribunal.objects.create(curso=otro_curso, coordinador=docente)
        self.client.force_login(self.director)
        respuesta = self.client.post(reverse("borrar_curso", args=[curso.pk]), {"confirmacion": str(curso)})
        self.assertContains(respuesta, "Sus datos siguen disponibles")
        for registro in (curso, comision, docente, otro_tribunal):
            self.assertTrue(type(registro).objects.filter(pk=registro.pk).exists())
        self.assertFalse(Auditoria.objects.filter(accion="borrar_curso").exists())

    def test_puede_borrar_el_ultimo_curso_y_crear_otro(self):
        self.client.force_login(self.director)
        self.assertRedirects(self.client.post(reverse("borrar_curso", args=[2026]), {
            "confirmacion": "2026/2027",
        }), reverse("gestion_cursos"))
        self.assertFalse(Curso.objects.exists())
        self.assertContains(self.client.get(reverse("inicio")), "Crea un curso en Administración")
        self.assertContains(self.client.get(reverse("gestion_cursos")), "No hay cursos académicos")
        self.assertEqual(self.client.get(reverse("directorio")).status_code, 200)
        self.assertEqual(self.client.get(reverse("mi_ficha")).status_code, 200)
        self.assertEqual(self.client.get(reverse("tutorias")).status_code, 404)
        self.assertRedirects(self.client.post(reverse("nuevo_curso"), {"inicio": 2027}), reverse("gestion_cursos"))
        self.assertTrue(Curso.objects.filter(pk=2027).exists())

    def enlace(self, persona, minutos=30):
        token = secrets.token_urlsafe(32)
        EnlaceAcceso.objects.create(huella=huella(token), persona=persona,
                                    caduca=timezone.now() + timedelta(minutes=minutos))
        return token

    def test_captura_sqlite_genera_enlace_util_solo_para_personal_activo(self):
        from email import policy
        from email.parser import BytesParser

        capturas = self.backup / "capturas"
        cuenta = Persona.objects.create_user(username="local", email="local@upm.es", cuenta_administrativa=True)
        self.ptgas.is_active = False
        self.ptgas.save(update_fields=["is_active"])
        with self.settings(MAIL_CAPTURE_DIR=capturas), patch(
            "personas.seguridad.correo.submit", side_effect=lambda tarea, email: tarea(email)
        ), patch("personas.seguridad.urlopen") as proxy, patch("correo_local.smtplib.SMTP") as smtp:
            for email in (cuenta.email, self.ptgas.email, "no-existe@upm.es", self.docente.email):
                respuesta = self.client.post(reverse("acceso"), {"email": email})
                self.assertContains(respuesta, "private/correo-previa/capturas/")
            proxy.assert_not_called()
            smtp.assert_not_called()
        archivo, = capturas.glob("*.eml")
        self.assertEqual(archivo.stat().st_mode & 0o077, 0)
        carta = BytesParser(policy=policy.default).parsebytes(archivo.read_bytes())
        self.assertEqual(carta["To"], self.docente.email)
        token = carta.get_body(("plain",)).get_content().split("#token=")[1].split()[0]
        self.assertRedirects(self.client.post(reverse("confirmar"), {"token": token}), reverse("inicio"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.docente.pk)

    def test_solicitud_responde_igual_y_aplica_frecuencia(self):
        with patch("personas.seguridad.solicitar_enlace") as enviar:
            respuestas = [self.client.post(reverse("acceso"), {"email": self.director.email}) for _ in range(5)]
            desconocida = self.client.post(reverse("acceso"), {"email": "inexistente.pruebas@upm.es"})
        self.assertEqual(enviar.call_count, 5)
        for respuesta in respuestas:
            self.assertEqual(respuesta.content, desconocida.content)

    def test_confirmacion_get_y_consumo_unico_con_rotacion_de_sesion(self):
        token = self.enlace(self.docente)
        anterior = self.client.session.session_key
        confirmacion = reverse("confirmar")
        self.assertEqual(self.client.get(confirmacion).status_code, 200)
        self.assertTrue(EnlaceAcceso.objects.filter(huella=huella(token)).exists())
        self.assertRedirects(self.client.post(confirmacion, {"token": token}), reverse("inicio"))
        self.assertNotEqual(self.client.session.session_key, anterior)
        self.assertFalse(Session.objects.filter(session_key=anterior).exists())
        self.assertEqual(Client().post(confirmacion, {"token": token}).status_code, 400)

    def test_confirmacion_requiere_csrf(self):
        token = self.enlace(self.docente)
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("confirmar"), {"token": token}).status_code, 403)
        self.assertTrue(EnlaceAcceso.objects.filter(huella=huella(token)).exists())

    def test_enlace_caducado_y_cuenta_inactiva(self):
        caducado = self.enlace(self.docente, minutos=-1)
        self.assertEqual(self.client.post(reverse("confirmar"), {"token": caducado}).status_code, 400)
        self.docente.is_active = False
        self.docente.save(update_fields=["is_active"])
        vigente = self.enlace(self.docente)
        self.assertEqual(self.client.post(reverse("confirmar"), {"token": vigente}).status_code, 400)

    def test_sesion_persistente_de_siete_dias_y_cierre(self):
        respuesta = self.client.post(reverse("confirmar"), {"token": self.enlace(self.docente)})
        cookie = respuesta.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertGreaterEqual(int(cookie["max-age"]), 7 * 86400 - 5)
        clave = self.client.session.session_key
        otro_navegador = Client()
        otro_navegador.cookies[settings.SESSION_COOKIE_NAME] = clave
        self.assertEqual(otro_navegador.get(reverse("inicio")).status_code, 200)
        self.assertEqual(self.client.get(reverse("salir")).status_code, 405)
        self.client.post(reverse("salir"))
        self.assertFalse(Session.objects.filter(session_key=clave).exists())
        self.assertEqual(otro_navegador.get(reverse("inicio")).status_code, 302)

    def test_sesion_caducada_en_servidor(self):
        self.client.post(reverse("confirmar"), {"token": self.enlace(self.docente)})
        Session.objects.filter(session_key=self.client.session.session_key).update(expire_date=timezone.now())
        self.assertEqual(self.client.get(reverse("inicio")).status_code, 302)

    def test_restauracion_invalida_sesiones_y_enlaces(self):
        self.client.force_login(self.docente)
        self.enlace(self.docente)
        call_command("limpiar_accesos", "--tras-restaurar", stdout=io.StringIO())
        self.assertFalse(Session.objects.exists())
        self.assertFalse(EnlaceAcceso.objects.exists())

    def test_contrasena_local_independiente_del_correo(self):
        with patch("personas.seguridad.solicitar_enlace", side_effect=AssertionError("correo indisponible")):
            respuesta = self.client.post(reverse("acceso_local"), {"usuario": self.director.username, "contrasena": self.clave})
        self.assertRedirects(respuesta, reverse("inicio"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("directorio")).status_code, 200)
        self.docente.set_password(self.clave)
        self.docente.save(update_fields=["password"])
        respuesta = Client().post(reverse("acceso_local"), {"usuario": self.docente.username, "contrasena": self.clave})
        self.assertContains(respuesta, "No se pudo iniciar sesión")

    def test_formulario_administrativo_acepta_el_origen_del_sitio(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse("acceso_local")
        respuesta = client.get(url)
        self.assertEqual(respuesta["Referrer-Policy"], "same-origin")
        datos = {"usuario": self.director.username, "contrasena": self.clave,
                 "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value}
        self.assertEqual(client.post(url, datos, HTTP_ORIGIN="null").status_code, 403)
        respuesta = client.post(url, datos, HTTP_ORIGIN="http://testserver")
        self.assertRedirects(respuesta, reverse("inicio"), fetch_redirect_response=False)

    def test_consulta_de_profesorado_sin_edicion_y_sin_ptgas(self):
        self.client.force_login(self.docente)
        respuesta = self.client.get(reverse("profesorado"))
        self.assertContains(respuesta, self.director.email)
        self.assertNotContains(respuesta, self.ptgas.email)
        self.assertNotContains(respuesta, reverse("alta"))
        ficha = reverse("ficha_docente", args=[self.director.pk])
        self.assertContains(self.client.get(ficha), self.director.email)
        self.assertEqual(self.client.post(ficha, {}).status_code, 405)
        self.assertEqual(self.client.get(reverse("ficha_docente", args=[self.ptgas.pk])).status_code, 404)

    def test_filtros_y_permiso_de_fecha_de_administracion(self):
        self.client.force_login(self.ptgas)
        ruta = reverse("tutorias")
        self.assertContains(self.client.get(ruta), 'name="fecha"')
        self.assertFalse(FaseCurso.objects.filter(historial_tutorias=True).exists())
        self.assertFalse(FaseCurso.objects.filter(historial_tutorias_admin=False).exists())
        FaseCurso.objects.update(historial_tutorias_admin=False)
        self.assertNotContains(self.client.get(ruta), 'name="fecha"')
        docente = self.docente
        docente.first_name = "Ángela"
        docente.save()
        def filtrados(horas):
            respuesta = self.client.get(ruta, {"q": "ANGELA", "horas": horas})
            return [fila[0] for fila in respuesta.context["filas"]]
        self.assertEqual(filtrados("cero"), [docente])
        tramo = Tutoria.objects.create(curso_id=2026, persona=docente, dia=1, inicio=time(9), fin=time(14))
        self.assertEqual(filtrados("menos"), [docente])
        self.assertEqual(filtrados("cero"), [])
        tramo.fin = time(15)
        tramo.save()
        self.assertEqual(filtrados("distintas"), [])
        tramo.fin = time(15, 1)
        tramo.save()
        self.assertEqual(filtrados("mas"), [docente])
        self.assertEqual(filtrados("distintas"), [docente])

    def test_tutorias_por_fecha_y_permiso_independiente(self):
        from .models import VersionHorario
        docente = self.docente
        ruta = reverse("editar_tutorias", args=[docente.pk])
        self.client.force_login(self.ptgas)
        for hora in ("09:00", "10:00", "11:00"):
            self.client.post(ruta, self.datos_horario(ruta, (1, hora, "13:00")))
        VersionHorario.objects.filter(pk=VersionHorario.objects.last().pk).update(cambio=timezone.now()-timedelta(days=2))
        ayer = (timezone.localdate()-timedelta(days=1)).isoformat()
        self.client.force_login(self.director)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        listado = reverse("horarios")
        self.assertEqual(self.client.get(listado).status_code, 403)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        for url in (listado, ruta, reverse("tutorias")):
            respuesta = self.client.get(url, {"fecha": ayer})
            self.assertNotContains(respuesta, 'name="fecha"')
            self.assertIsNone(respuesta.context["fecha"])
        self.assertContains(self.client.get(ruta, {"fecha": ayer}), "11:00–13:00")
        FaseCurso.objects.filter(pk="carga-docente").update(historial_tutorias=True)
        self.assertContains(self.client.get(listado, {"fecha": ayer}), "09:00–13:00")
        pasado = self.client.get(ruta, {"fecha": ayer})
        self.assertContains(pasado, ">Ahora</a>")
        self.assertContains(pasado, "09:00–13:00")
        actual = self.client.get(ruta)
        self.assertContains(actual, "11:00–13:00")
        self.assertNotContains(actual, ">Ahora</a>")
        self.assertNotContains(actual, "Guardar horario")
        self.assertEqual(self.client.post(ruta, {}).status_code, 403)

    def test_docente_ve_su_ficha_sin_acceso_a_edicion(self):
        self.client.force_login(self.docente)
        inicio = self.client.get(reverse("inicio"))
        self.assertContains(inicio, "Horarios de tutorías")
        ficha = self.client.get(reverse("mi_ficha"))
        self.assertContains(ficha, self.docente.email)
        self.assertContains(ficha, "Mi ficha")
        self.assertNotContains(ficha, reverse("administracion"))
        self.assertNotContains(ficha, reverse("tribunales"))
        self.assertEqual(self.client.get(reverse("directorio")).status_code, 403)
        self.assertEqual(self.client.get(reverse("editar", args=[self.docente.pk])).status_code, 403)

    def test_solo_titulares_directivos_pueden_cambiar_el_modo(self):
        ruta = reverse("modo_profesor")
        for persona in (self.docente, self.ptgas):
            cliente = Client(enforce_csrf_checks=True)
            cliente.force_login(persona)
            vista = cliente.get(reverse("inicio"), follow=True)
            self.assertNotContains(vista, "Modo profesor")
            csrf = cliente.cookies[settings.CSRF_COOKIE_NAME].value
            for activar in ("1", ""):
                with self.subTest(persona=persona.pk, activar=activar):
                    respuesta = cliente.post(ruta, {"activar": activar, "csrfmiddlewaretoken": csrf})
                    self.assertEqual(respuesta.status_code, 403)
                    self.assertNotIn("modo_profesor", cliente.session)

    def test_modo_profesor_es_reversible_y_propio_de_cada_sesion(self):
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        ruta = reverse("modo_profesor")
        for titular in (self.director, self.secretaria):
            with self.subTest(titular=titular.pk):
                cliente = Client(enforce_csrf_checks=True)
                cliente.force_login(titular)
                otra_sesion = Client()
                otra_sesion.force_login(titular)
                self.assertContains(cliente.get(reverse("directorio")), "Modo profesor")
                csrf = cliente.cookies[settings.CSRF_COOKIE_NAME].value
                self.assertEqual(cliente.get(ruta).status_code, 405)
                self.assertEqual(cliente.post(ruta, {"activar": "1"}).status_code, 403)
                vista = cliente.post(ruta, {"activar": "1", "csrfmiddlewaretoken": csrf}, follow=True)
                self.assertContains(cliente.get(reverse("mi_ficha")), titular.email)
                self.assertContains(vista, 'name="activar" value="1" checked')
                self.assertContains(vista, reverse("tribunales"))
                self.assertNotContains(vista, reverse("administracion"))
                self.assertNotContains(vista, self.docente.email)
                self.assertEqual(cliente.get(reverse("directorio")).status_code, 403)
                self.assertEqual(otra_sesion.get(reverse("directorio")).status_code, 200)
                self.assertIs(cliente.session["modo_profesor"], True)
                self.assertRedirects(cliente.post(ruta, {"csrfmiddlewaretoken": csrf}), reverse("inicio"),
                                     fetch_redirect_response=False)
                self.assertNotIn("modo_profesor", cliente.session)
                self.assertEqual(cliente.get(reverse("directorio")).status_code, 200)

    def test_modo_profesor_conserva_la_pestana_y_vuelve_al_listado_si_no_ve_la_ficha(self):
        primera, segunda, *_ = self.preparar_asignaturas_autorizaciones()
        director = DocenteCurso.objects.get(curso_id=2026, persona=self.director)
        Tribunal.objects.filter(ficha_asignatura=primera).update(coordinador=director)
        propia = reverse("carga_asignatura", args=[primera.pk])
        ajena = reverse("carga_asignatura", args=[segunda.pk])
        horas = reverse("carga_docente") + "?semestre=1S"
        ruta = reverse("modo_profesor")
        self.client.force_login(self.director)
        self.assertContains(self.client.get(horas), f'name="volver" value="{horas}"')
        self.assertRedirects(self.client.post(ruta, {"activar": "1", "volver": horas}), horas)
        self.assertRedirects(self.client.post(ruta, {"volver": horas}), horas)
        self.assertRedirects(self.client.post(ruta, {"activar": "1", "volver": propia}), propia)
        self.assertRedirects(self.client.post(ruta, {"volver": propia}), propia)
        self.assertRedirects(self.client.post(ruta, {"activar": "1", "volver": ajena}), reverse("carga_docente"))
        self.client.post(ruta)
        self.assertRedirects(self.client.post(ruta, {"activar": "1", "volver": reverse("valores_formularios")}),
                             reverse("inicio"))
        self.assertRedirects(self.client.post(ruta, {"volver": "//otro.example/carga-docente/horas/"}), reverse("inicio"))

    def test_acciones_administrativas_directas_rechazadas_sin_permiso_efectivo(self):
        for persona in (self.docente, self.director):
            cliente = Client(enforce_csrf_checks=True)
            cliente.force_login(persona)
            cliente.get(reverse("inicio"), follow=True)
            csrf = cliente.cookies[settings.CSRF_COOKIE_NAME].value
            if persona == self.director:
                cliente.post(reverse("modo_profesor"), {"activar": "1", "csrfmiddlewaretoken": csrf})
            peticiones = [
                ("alta", [], {"email": "alta.pruebas@upm.es"}),
                ("editar", [persona.pk], {"colectivo": "ptgas", "ptgas_autorizado": "1", "is_superuser": "1"}),
                ("ptgas", [persona.pk], {"accion": "autorizar"}),
                ("credencial", [self.ptgas.pk], {"accion": "revocar"}),
                ("traspasar", [Responsabilidad.Tipo.DIRECCION], {"titular": persona.pk}),
                ("nuevo_curso", [], {"inicio": 2027}),
                ("cambiar_fase", ["definicion-coordinadores"], {}),
                ("configurar_fases", [], {"nombre": "Fase fraudulenta", "orden": 30}),
                ("delegar_fases", [self.ptgas.pk], {"delegar": "1"}),
                ("alta_catalogo_docente", ["titulaciones"], {"codigo": "FALSO"}),
                ("catalogo", ["categorias"], {"nombre": "Categoría añadida"}),
                ("docentes_adicionales", ["externos"], {"nombre": "Docente ficticio", "departamento": "Otro"}),
                ("comision", [], {}),
                ("nuevo_tribunal", [], {}),
            ]
            for ruta, args, datos in peticiones:
                with self.subTest(persona=persona.pk, ruta=ruta):
                    respuesta = cliente.post(reverse(ruta, args=args), {**datos, "csrfmiddlewaretoken": csrf})
                    self.assertEqual(respuesta.status_code, 403)
            persona.refresh_from_db()
            self.assertEqual(persona.colectivo, Persona.Colectivo.PROFESORADO)
            self.assertFalse(persona.ptgas_autorizado)
            self.assertFalse(persona.is_superuser)
            self.assertEqual(Curso.objects.get(pk=2026).fase_id, FaseCurso.EDICION_INICIAL)
            self.assertFalse(Curso.objects.filter(pk=2027).exists())
            self.assertEqual(Responsabilidad.objects.get(pk=Responsabilidad.Tipo.DIRECCION).titular, self.director)

    def test_modo_profesor_restringe_la_edicion_tras_recargar_el_actor(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = "definicion-coordinadores"
        curso.save(update_fields=["fase"])
        coordinador = DocenteCurso.objects.get(curso=curso, persona=self.director)
        otro = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        propio = Tribunal.objects.create(curso=curso, codigo="PROPIO", titulacion="GII", asignatura="Programación",
                                         coordinador=coordinador)
        ajeno = Tribunal.objects.create(curso=curso, codigo="AJENO", titulacion="GII", asignatura="Redes", coordinador=otro)
        self.client.force_login(self.director)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        self.assertContains(self.client.get(reverse("tribunales")), "Programación")
        self.assertNotContains(self.client.get(reverse("tribunales")), "Redes")
        self.assertEqual(self.client.get(reverse("historial_tribunal", args=[ajeno.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editar_tribunal", args=[propio.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("editar_tribunal", args=[ajeno.pk]), {}).status_code, 403)
        self.assertRedirects(self.client.post(reverse("editar_tribunal", args=[propio.pk]), {
            "codigo": "IGNORADO", "titulacion": "GMI", "asignatura": "Nombre ignorado",
            "coordinador": coordinador.pk, "vocal": otro.pk,
        }), reverse("tribunales"))
        propio.refresh_from_db()
        self.assertEqual((propio.codigo, propio.titulacion, propio.asignatura), ("PROPIO", "GII", "Programación"))
        self.assertIsNone(propio.vocal_id)
        cambio = propio.cambios.get()
        self.assertEqual(cambio.estado, CambioTribunal.Estado.PENDIENTE)
        self.assertContains(self.client.get(reverse("historial_tribunal", args=[propio.pk])), otro.nombre)
        aceptar = reverse("aceptar_cambios_tribunales", query={"profesor": "Pruebas"})
        solicitud = {"tribunales": propio.pk, "individual": "1"}
        self.assertEqual(self.client.post(aceptar, solicitud).status_code, 403)
        self.client.post(reverse("modo_profesor"))
        revision = self.client.post(aceptar, solicitud)
        self.assertContains(revision, "Resolver solicitudes de cambio")
        cambio.refresh_from_db()
        self.assertEqual(cambio.estado, CambioTribunal.Estado.PENDIENTE)
        edicion = reverse("editar_tribunal", args=[propio.pk], query={"profesor": "Pruebas"})
        self.assertRedirects(self.client.post(aceptar, {
            "confirmacion": revision.context["confirmacion"], "decision": "aceptar",
        }), edicion)
        propio.refresh_from_db()
        self.assertEqual(propio.vocal_id, otro.pk)
        cambio.refresh_from_db()
        self.assertEqual(cambio.estado, CambioTribunal.Estado.APLICADO)

    def test_ptgas_mantiene_fichas_y_cargos_ordinarios(self):
        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(reverse("directorio")), f'href="{reverse("administracion")}"')
        cargo = Cargo.objects.get(pk="subdirector_departamento")
        ficha = {"first_name": "Adela", "last_name": "Docente de Pruebas", "email": "adela.pruebas@upm.es",
                 "colectivo": "pdi", "categoria": self.docente.categoria.pk, "cargos_anuales": [cargo.pk], "is_active": "on",
                 "ptgas_autorizado": "1", "is_superuser": "1"}
        self.assertRedirects(self.client.post(reverse("alta"), ficha), reverse("directorio"))
        nueva = Persona.objects.get(email=ficha["email"])
        self.assertFalse(nueva.nombramiento_set.exists())
        self.assertRedirects(self.client.post(reverse("nuevo_periodo", args=[nueva.pk, "cargo"]), {
            "cargo": cargo.pk,
        }), reverse("editar", args=[nueva.pk]))
        self.assertTrue(nueva.nombramiento_set.filter(cargo=cargo).exists())
        self.assertFalse(nueva.administra)
        self.assertFalse(nueva.ptgas_autorizado)
        self.assertFalse(nueva.is_superuser)
        self.assertEqual(self.client.get(reverse("traspasar", args=[Responsabilidad.Tipo.DIRECCION])).status_code, 403)
        self.assertEqual(self.client.get(reverse("editar", args=[self.director.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("ptgas", args=[self.ptgas.pk]), {"accion": "autorizar"}).status_code, 403)

    def test_historial_figuras_y_cargos_sin_edicion_docente(self):
        actual = self.docente.periodocategoria_set.get()
        self.assertIsNone(actual.inicio)
        url = reverse("nuevo_periodo", args=[self.docente.pk, "figura"])
        anterior = Categoria.objects.create(nombre="Ayudante")
        datos = {"categoria": anterior.pk, "fin": "2023-08-31"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.assertContains(self.client.get(reverse("ficha_docente", args=[self.director.pk])), "Director de Departamento")
        self.client.force_login(self.ptgas)
        self.assertContains(self.client.post(url, datos), "se solapa")
        cambiar = reverse("periodo", args=[self.docente.pk, "figura", actual.pk])
        self.assertEqual(self.client.post(cambiar, {"categoria": actual.categoria_id, "inicio": "2023-09-01"}).status_code, 302)
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(self.docente.categoria, actual.categoria)
        self.assertEqual(self.docente.horas_tutorias_en(timezone.datetime(2023, 8, 31).date()), 4)
        ficha = self.client.get(reverse("editar", args=[self.docente.pk]))
        self.assertContains(ficha, "Finalizado")
        self.assertContains(ficha, 'aria-label="Añadir cargo"')
        self.assertContains(ficha, 'aria-label="Añadir categoría"')
        cargo = reverse("nuevo_periodo", args=[self.docente.pk, "cargo"])
        self.assertEqual(self.client.post(cargo, {"cargo": Responsabilidad.Tipo.DIRECCION}).status_code, 200)
        self.assertFalse(self.docente.administra)

    def test_relevo_desde_ficha_exige_sucesor_y_cambia_al_dia_siguiente(self):
        hoy = timezone.localdate()
        tipo = Responsabilidad.Tipo.DIRECCION
        actual = self.director.nombramiento_set.get(cargo_id=tipo)
        url = reverse("periodo", args=[self.director.pk, "cargo", actual.pk])
        self.client.force_login(self.secretaria)
        self.assertContains(self.client.post(url, {"fin": hoy}), "quién ocupará")
        actual.refresh_from_db()
        self.assertIsNone(actual.fin)
        self.assertEqual(self.client.post(url, {"fin": hoy, "sucesor": self.docente.pk}).status_code, 302)
        self.assertTrue(self.director.dirige)
        self.assertFalse(self.docente.dirige)
        self.assertEqual(Nombramiento.objects.vigentes().filter(cargo_id=tipo).count(), 1)
        with patch("django.utils.timezone.localdate", return_value=hoy + timedelta(days=1)):
            self.client.get(reverse("directorio"))
            self.assertTrue(self.docente.dirige)
            self.assertFalse(self.director.dirige)
            self.assertTrue(self.director.is_active)
            self.assertEqual(Nombramiento.objects.vigentes().get(cargo_id=tipo).persona, self.docente)

    def test_traspaso_futuro_y_cancelacion(self):
        tipo = Responsabilidad.Tipo.SECRETARIA
        fecha = timezone.localdate() + timedelta(days=4)
        self.client.force_login(self.director)
        url = reverse("traspasar", args=[tipo])
        datos = {"titular": self.docente.pk, "fecha": fecha}
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        futuro = self.docente.nombramiento_set.get(cargo_id=tipo)
        self.assertContains(self.client.post(url, datos), "Ya hay un relevo")
        cancelar = reverse("periodo", args=[self.docente.pk, "cargo", futuro.pk])
        self.assertEqual(self.client.post(cancelar, {"accion": "borrar", "confirmar": "1"}).status_code, 302)
        self.assertIsNone(self.secretaria.nombramiento_set.get(cargo_id=tipo).fin)
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        with patch("django.utils.timezone.localdate", return_value=fecha):
            self.client.get(reverse("inicio"))
            rol = Responsabilidad.objects.get(pk=tipo)
            self.assertEqual(rol.titular, self.docente)

    def test_cabecera_separa_sesion_y_navegacion(self):
        self.client.force_login(self.director)
        for vista, seccion in (("inicio", "inicio"), ("directorio", "personal"),
                               ("cuentas", "administracion"), ("tribunales", "docencia")):
            with self.subTest(vista=vista):
                pagina = self.client.get(reverse(vista))
                self.assertEqual(pagina.context["seccion"], seccion)
                self.assertContains(pagina, 'aria-controls="opciones-menu"')
                self.assertContains(pagina, self.director.email)
                self.assertContains(pagina, 'class="menu-directo" href="/"')

    def test_cuenta_administrativa_independiente_del_relevo(self):
        correo = "director.dlsiis.etsiinf@upm.es"
        self.client.force_login(self.secretaria)
        self.assertRedirects(self.client.post(reverse("crear_cuenta"), {
            "email": correo, "clave": self.clave, "repetir": self.clave,
        }), reverse("cuentas"))
        cuenta = Persona.objects.get(email=correo)
        self.assertContains(self.client.get(reverse("cuentas")), f'aria-label="Eliminar cuenta de {correo}"')
        self.assertTrue(cuenta.cuenta_administrativa)
        self.assertFalse(cuenta.ocupa_cargo_directivo)
        self.assertNotContains(self.client.get(reverse("directorio")), correo)
        self.assertEqual(self.client.get(reverse("editar", args=[cuenta.pk])).status_code, 404)
        local = Client()
        entrada = {"usuario": correo, "contrasena": self.clave}
        self.assertRedirects(local.post(reverse("acceso_local"), entrada), reverse("inicio"))
        self.assertContains(local.get(reverse("inicio")), correo)
        self.assertEqual(int(local.session["_auth_user_id"]), cuenta.pk)
        self.assertTrue(Auditoria.objects.filter(accion="acceso_local", actor=cuenta).exists())
        antigua = Client()
        antigua.force_login(self.director)
        self.assertRedirects(self.client.post(reverse("traspasar", args=[Responsabilidad.Tipo.DIRECCION]), {
            "titular": self.docente.pk, "fecha": timezone.localdate(),
        }), reverse("directorio"))
        self.director.refresh_from_db()
        self.assertFalse(self.director.has_usable_password())
        self.assertTrue(self.director.is_active)
        self.assertEqual(antigua.get(reverse("directorio")).status_code, 302)
        self.assertEqual(local.get(reverse("cuentas")).status_code, 200)
        self.assertTrue(cuenta.check_password(self.clave))
        url = reverse("editar_cuenta", args=[cuenta.pk])
        self.assertEqual(local.post(url, {"accion": "eliminar", "confirmar": "1"}).status_code, 403)
        nueva = "La nueva contraseña del ensayo 492!"
        self.assertRedirects(self.client.post(url, {"clave": nueva, "repetir": nueva}), reverse("cuentas"))
        self.assertEqual(local.get(reverse("cuentas")).status_code, 302)
        self.assertEqual(local.post(reverse("acceso_local"), entrada).status_code, 200)
        self.assertEqual(local.post(reverse("acceso_local"), {**entrada, "contrasena": nueva}).status_code, 302)
        self.assertContains(self.client.post(url, {"accion": "eliminar"}), "Confirmar")
        self.assertRedirects(self.client.post(url, {"accion": "eliminar", "confirmar": "1"}), reverse("cuentas"))
        self.assertEqual(local.get(reverse("cuentas")).status_code, 302)
        self.assertFalse(Persona.objects.filter(email=correo).exists())

    def test_cuentas_restringidas_y_fuera_del_backup_personal(self):
        from .restauracion import restaurar
        for actor in (self.ptgas, self.docente):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(reverse("cuentas")).status_code, 403)
            self.assertEqual(self.client.post(reverse("crear_cuenta"), {}).status_code, 403)
        correo = "administracion.pruebas@upm.es"
        with patch("personas.management.commands.credencial_local.getpass", return_value=self.clave):
            call_command("credencial_local", "--crear", correo, stdout=io.StringIO())
        cuenta = Persona.objects.get(email=correo)
        archivo, = crear_copias([TODO])
        copia, documentos = leer_copia(archivo.parent.name, archivo.name)
        self.assertNotIn(correo, str(documentos["personal.json"]))
        self.assertNotIn(cuenta.password, str(documentos))
        restaurar(copia, documentos, self.director)
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.check_password(self.clave))
        self.assertTrue(cuenta.dirige)

    def test_baja_conserva_ficha_y_revoca_accesos(self):
        self.client.force_login(self.ptgas)
        anterior = Client()
        anterior.force_login(self.docente)
        token = self.enlace(self.docente)
        filtros = {"q": "Pruebas", "estado": "activas", "orden": "-apellidos"}
        ficha = reverse("editar", args=[self.docente.pk], query=filtros)
        listado = reverse("directorio", query=filtros)
        self.assertContains(self.client.get(listado), f'href="{ficha.replace("&", "&amp;")}"')
        self.assertNotContains(self.client.get(ficha), f'href="{listado.replace("&", "&amp;")}"')
        datos = {
            "first_name": self.docente.first_name, "last_name": self.docente.last_name, "email": self.docente.email,
            "colectivo": "pdi", "categoria": self.docente.categoria.pk, "area": self.docente.area_id,
        }
        confirmacion = self.client.post(ficha, datos)
        self.assertContains(confirmacion, "Cambiar el estado de acceso")
        self.assertContains(confirmacion, f'href="{listado.replace("&", "&amp;")}"')
        self.docente.refresh_from_db()
        self.assertTrue(self.docente.is_active)
        self.assertRedirects(self.client.post(ficha, {**datos, "confirmar": "1"}), listado)
        self.docente.refresh_from_db()
        self.assertFalse(self.docente.is_active)
        self.assertEqual(anterior.get(reverse("inicio")).status_code, 302)
        self.assertFalse(EnlaceAcceso.objects.filter(huella=huella(token)).exists())

    def test_direccion_provisiona_credencial_de_ptgas(self):
        self.client.force_login(self.director)
        self.assertRedirects(self.client.post(reverse("credencial", args=[self.ptgas.pk]), {
            "clave": self.clave, "repetir": self.clave,
        }), reverse("editar", args=[self.ptgas.pk]))
        self.ptgas.refresh_from_db()
        self.assertTrue(self.ptgas.check_password(self.clave))
        self.assertTrue(self.ptgas.password.startswith("argon2$"))

    def test_catalogos_y_adscripciones_del_profesorado(self):
        unidades = {"Sistemas", "Programación", "Ingeniería de Software", "Análisis Numérico"}
        grupos = {"Emprendimiento", "Redes", "Programación", "IPO", "Seguridad", "Numérico", "BBDD", "IngSW", "Compiladores"}
        catalogos = (("unidades-docentes", UnidadDocente, unidades, "unidad_docente"),
                     ("grupos", GrupoDepartamento, grupos, "grupo"),
                     ("unidades-gasto", UnidadGasto, unidades, "unidad_gasto"))
        self.client.force_login(self.director)
        valores = self.client.get(reverse("valores_formularios"))
        datos = {"first_name": "Elena", "last_name": "Pruebas", "email": "elena.pruebas@upm.es",
                 "colectivo": "pdi", "is_active": "on"}
        alta = self.client.get(reverse("alta"))
        for tipo, modelo, iniciales, campo in catalogos:
            self.assertEqual(set(modelo.objects.values_list("nombre", flat=True)), iniciales)
            url = reverse("catalogo", args=[tipo])
            self.assertContains(valores, url)
            self.assertContains(alta, f'name="{campo}"')
            self.assertRedirects(self.client.post(url, {"nombre": "Nuevo"}), url)
            datos[campo] = modelo.objects.get(nombre="Programación").pk
        self.assertRedirects(self.client.post(reverse("alta"), datos), reverse("directorio"))
        persona = Persona.objects.get(email=datos["email"])
        editar = reverse("editar", args=[persona.pk])
        for tipo, modelo, _, campo in catalogos:
            self.assertEqual(getattr(persona, campo).nombre, "Programación")
            url = reverse("editar_valor", args=[tipo, datos[campo]])
            self.assertRedirects(self.client.post(url, {"nombre": "Cambio " + tipo}), reverse("catalogo", args=[tipo]))
            self.client.post(url, {"accion": "borrar", "confirmar": "1"})
            self.assertTrue(modelo.objects.filter(pk=datos[campo]).exists())
            datos[campo] = modelo.objects.get(nombre="Nuevo").pk
        perfil = self.client.get(reverse("ficha_docente", args=[persona.pk]))
        for tipo, _, _, _ in catalogos:
            self.assertContains(perfil, "Cambio " + tipo)
        self.assertRedirects(self.client.post(editar, datos), reverse("directorio"))
        persona.refresh_from_db()
        for _, _, _, campo in catalogos:
            self.assertEqual(getattr(persona, campo).nombre, "Nuevo")
        self.assertRedirects(self.client.post(editar, {**datos, "colectivo": "ptgas"}), reverse("directorio"))
        persona.refresh_from_db()
        self.assertEqual((persona.unidad_docente, persona.grupo, persona.unidad_gasto), (None, None, None))
        self.client.force_login(self.docente)
        for tipo, _, _, _ in catalogos:
            self.assertEqual(self.client.post(reverse("catalogo", args=[tipo]), {"nombre": "Otro"}).status_code, 403)

    def test_backup_unidades_y_grupos(self):
        self.docente.unidad_docente = UnidadDocente.objects.get(nombre="Sistemas")
        self.docente.grupo = GrupoDepartamento.objects.get(nombre="Redes")
        self.docente.unidad_gasto = UnidadGasto.objects.create(nombre="Unidad adicional")
        self.docente.save()
        archivo, = crear_copias([Alcance(personal=True, administracion=True)])
        Persona.objects.filter(pk=self.docente.pk).update(unidad_docente=None, grupo=None, unidad_gasto=None)
        GrupoDepartamento.objects.filter(nombre="Redes").update(nombre="Otro")
        self.docente.unidad_gasto.delete()
        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("acceso"))
        self.docente.refresh_from_db()
        self.assertEqual((self.docente.unidad_docente.nombre, self.docente.grupo.nombre, self.docente.unidad_gasto.nombre),
                         ("Sistemas", "Redes", "Unidad adicional"))

    def test_catalogos_reservados_y_borrado_protegido(self):
        url = reverse("catalogo", args=["categorias"])
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.ptgas)
        self.assertRedirects(self.client.post(url, {"nombre": "PROFESORADO DE PRUEBA"}), url)
        categoria = self.docente.categoria
        self.client.post(reverse("editar_valor", args=["categorias", categoria.pk]), {"accion": "borrar", "confirmar": "1"})
        self.assertTrue(Categoria.objects.filter(pk=categoria.pk).exists())
        self.assertRedirects(self.client.post(reverse("catalogo", args=["areas"]), {"codigo": "035", "nombre": "Arquitectura"}),
                             reverse("catalogo", args=["areas"]))
        self.assertTrue(Area.objects.filter(pk="035").exists())
        self.client.post(reverse("editar_valor", args=["areas", self.docente.area_id]), {"accion": "borrar", "confirmar": "1"})
        self.assertTrue(Area.objects.filter(pk=self.docente.area_id).exists())

    def test_curso_nuevo_copia_externos_y_arranca_sin_colaboraciones(self):
        DocenteCurso.objects.create(curso_id=2026, nombre="Docente externo", departamento="Matemática",
                                    escuela_id="ETSIT", departamento_upm_id="D520", tipo=DocenteCurso.Tipo.EXTERNO)
        DocenteCurso.objects.create(curso_id=2026, nombre="Solicitante", tipo=DocenteCurso.Tipo.PRE)
        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(reverse("nuevo_curso")), "data-nombre-curso")
        self.assertRedirects(self.client.post(reverse("nuevo_curso"), {
            "inicio": 2027, "fase": "solo-lectura",
        }), reverse("gestion_cursos"))
        curso = Curso.objects.get(pk=2027)
        self.assertEqual(str(curso), "2027/2028")
        self.assertEqual(list(DocenteCurso.objects.filter(curso=curso, persona__isnull=True).values_list("tipo", flat=True)),
                         [DocenteCurso.Tipo.EXTERNO])
        externo = DocenteCurso.objects.get(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO)
        self.assertEqual((externo.escuela_id, externo.departamento_upm_id), ("ETSIT", "D520"))
        self.assertFalse(CargoAnual.objects.filter(curso=curso).exists())
        self.assertTrue(Nombramiento.objects.vigentes().exists())
        self.assertEqual(self.client.session["curso"], 2027)
        self.assertEqual(curso.fase_id, FaseCurso.EDICION_INICIAL)

    def test_campus_editable_y_protegido(self):
        ruta = reverse("catalogo", args=["campus-upm"])
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.client.force_login(self.director)
        self.assertContains(self.client.get(ruta), "Montegancedo")
        self.assertRedirects(self.client.post(ruta, {"codigo": "OTRO", "nombre": "Otro campus"}), ruta)
        escuela = EscuelaUPM.objects.get(pk="ETSISI")
        self.assertEqual(escuela.campus_id, "SUR")
        editar = reverse("editar_valor", args=["escuelas-upm", escuela.pk])
        self.assertContains(self.client.post(editar, {"nombre": escuela.nombre, "campus": "OTRO"}, follow=True),
                            "Otro campus")
        escuela.refresh_from_db()
        self.assertEqual(escuela.campus_id, "OTRO")
        borrar = reverse("editar_valor", args=["campus-upm", "OTRO"])
        self.assertContains(self.client.post(borrar, {"accion": "borrar", "confirmar": "1"}, follow=True),
                            "Ese valor está en uso")

    def test_docentes_externos_respetan_permisos_de_carga_y_catalogo(self):
        curso = Curso.objects.get(pk=2026)
        ruta = reverse("docentes_adicionales", args=["externos"])
        catalogo = reverse("catalogo", args=["escuelas-upm"])
        datos = {"nombre": "Docente de prueba", "escuela": "ETSIT", "departamento_upm": "D520"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.get(catalogo).status_code, 403)

        Curso.objects.filter(pk=curso.pk).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        self.assertNotContains(self.client.get(ruta), "Añadir docente externo")
        self.assertEqual(self.client.post(ruta, datos).status_code, 403)

        Curso.objects.filter(pk=curso.pk).update(fase_id="carga-docente")
        self.assertContains(self.client.get(reverse("carga_docente")), ruta)
        self.assertNotContains(self.client.get(reverse("tribunales")), ruta)
        self.assertContains(self.client.get(ruta), "Añadir docente externo")
        self.assertEqual(self.client.post(ruta, {**datos, "departamento_upm": ""}).status_code, 200)
        self.assertFalse(DocenteCurso.objects.filter(nombre=datos["nombre"]).exists())
        self.assertRedirects(self.client.post(ruta, datos), ruta)
        externo = DocenteCurso.objects.get(curso=curso, nombre=datos["nombre"])
        self.assertEqual((externo.escuela_id, externo.departamento_upm_id), ("ETSIT", "D520"))
        self.assertTrue(externo.activo)
        self.assertContains(self.client.get(ruta), "ETSIT")
        self.assertContains(self.client.get(ruta), "D520")
        ficha = reverse("editar_docente_adicional", args=["externos", externo.pk])
        self.assertNotContains(self.client.get(ruta), ficha)
        self.assertEqual(self.client.post(ficha, {**datos, "escuela": "ETSISI"}).status_code, 403)

        self.client.force_login(self.director)
        self.assertContains(self.client.get(catalogo), "ETSIT")
        self.assertEqual(EscuelaUPM.objects.count(), 19)
        self.assertGreaterEqual(DepartamentoCatalogo.objects.count(), 58)
        self.assertRedirects(self.client.post(ficha, {**datos, "escuela": "ETSISI", "activo": "on"}), ruta)
        externo.refresh_from_db()
        self.assertEqual(externo.escuela_id, "ETSISI")
        valor = reverse("editar_valor", args=["escuelas-upm", "ETSISI"])
        self.assertContains(self.client.post(valor, {"accion": "borrar", "confirmar": "1"}, follow=True),
                            "Ese valor está en uso")

        Curso.objects.filter(pk=curso.pk).update(fase_id=FaseCurso.SOLO_LECTURA)
        self.assertNotContains(self.client.get(ruta), "Añadir docente externo")
        self.assertEqual(self.client.post(ficha, datos).status_code, 403)

    def test_tribunales_y_comision_se_rigen_por_el_curso_seleccionado(self):
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        tribunal = Tribunal.objects.create(curso_id=2026, codigo="10500100", asignatura="Programación",
                                           titulacion="GII", coordinador=docente)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(reverse("tribunales")).status_code, 403)
        self.assertEqual(self.client.get(reverse("comision")).status_code, 403)
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        self.assertContains(self.client.get(reverse("tribunales")), "Programación")
        self.assertEqual(self.client.get(reverse("editar_tribunal", args=[tribunal.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("comision"), {"docente": docente.pk}).status_code, 403)
        Curso.objects.filter(pk=2026).update(fase_id="definicion-coordinadores")
        self.assertEqual(self.client.get(reverse("editar_tribunal", args=[tribunal.pk])).status_code, 200)
        self.assertIsNone(self.client.get(reverse("docentes_adicionales", args=["externos"])).context["form"])
        self.client.force_login(self.ptgas)
        self.assertRedirects(self.client.post(reverse("comision"), {"vocal": docente.pk}), reverse("comision"))
        self.assertTrue(MiembroComision.objects.filter(curso_id=2026, docente=docente).exists())
        presidencia = DocenteCurso.objects.get(curso_id=2026, persona=self.director)
        MiembroComision.objects.create(curso_id=2026, docente=presidencia, funcion="Presidencia")
        vista = self.client.get(reverse("comision"))
        self.assertEqual(list(vista.context["form"].fields), ["presidente", "secretario", "vocal", "suplente"])
        self.assertEqual(vista.context["form"].initial["presidente"], presidencia.pk)
        ruta = reverse("comision")
        self.assertContains(self.client.post(ruta, {"presidente": docente.pk, "vocal": docente.pk}),
                            "Cada persona solo puede ocupar un puesto")
        self.assertRedirects(self.client.post(ruta, {"presidente": docente.pk, "vocal": presidencia.pk}), ruta)
        self.assertEqual(MiembroComision.objects.get(curso_id=2026, funcion="Presidente").docente, docente)
        guardados = Auditoria.objects.filter(accion="guardar_comision").count()
        self.assertRedirects(self.client.post(ruta, {"presidente": docente.pk, "vocal": presidencia.pk}), ruta)
        self.assertEqual(Auditoria.objects.filter(accion="guardar_comision").count(), guardados)

    def test_propuesta_requiere_pertenecer_al_tribunal_del_curso_actual(self):
        anterior = Curso.objects.get(pk=2026)
        nuevo = Curso.objects.create(inicio=2027, fase_id="definicion-coordinadores")
        docente = DocenteCurso.objects.get(curso=anterior, persona=self.docente)
        interno = DocenteCurso.objects.create(curso=nuevo, tipo=DocenteCurso.Tipo.INTERNO,
                                              persona=self.secretaria, nombre=self.secretaria.get_full_name())
        Tribunal.objects.create(curso=anterior, codigo="A1", asignatura="Programación", titulacion="GII", coordinador=docente)
        docente_actual = DocenteCurso.objects.create(curso=nuevo, tipo=DocenteCurso.Tipo.INTERNO,
                                                    persona=self.docente, nombre=self.docente.get_full_name())
        permitido = Tribunal.objects.create(curso=nuevo, codigo="A2", asignatura="Programación", titulacion="GII",
                                             coordinador=interno, vocal=docente_actual)
        restringido = Tribunal.objects.create(curso=nuevo, codigo="A1", asignatura="Programación", titulacion="GII", coordinador=interno)
        self.client.force_login(self.docente)
        self.client.post(reverse("seleccionar_curso"), {"curso": nuevo.pk})
        lista = self.client.get(reverse("tribunales"))
        self.assertContains(lista, reverse("editar_tribunal", args=[permitido.pk]))
        self.assertNotContains(lista, f'href="{reverse("editar_tribunal", args=[restringido.pk])}"')
        self.assertNotContains(lista, reverse("historial_tribunal", args=[restringido.pk]))
        self.assertEqual(self.client.get(reverse("editar_tribunal", args=[permitido.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("editar_tribunal", args=[restringido.pk]), {}).status_code, 403)
        self.assertRedirects(self.client.post(reverse("seleccionar_curso"), {
            "curso": anterior.pk, "volver": reverse("tribunales"),
        }), reverse("inicio"))

    def test_asignacion_rechaza_personas_de_otro_curso(self):
        curso = Curso.objects.create(inicio=2027)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Otro curso")
        titulo = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado")
        ficha = Asignatura.objects.create(titulacion=titulo, codigo="A1", nombre="Programación")
        self.client.force_login(self.ptgas)
        respuesta = self.client.post(reverse("nuevo_tribunal"), {
            "ficha_asignatura": ficha.pk, "coordinador": externo.pk,
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Tribunal.objects.exists())
        self.assertRedirects(self.client.post(reverse("seleccionar_curso"), {
            "curso": 2027, "volver": reverse("editar_docente_adicional", args=["externos", externo.pk]),
        }), reverse("docentes_adicionales", args=["externos"]))

    def test_catalogo_archivo_restauracion_y_publicacion(self):
        catalogo = reverse("catalogo_docente")
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(catalogo).status_code, 403)
        self.client.force_login(self.ptgas)
        self.assertRedirects(self.client.post(reverse("alta_catalogo_docente", args=["titulaciones"]), {
            "codigo": "10II", "acronimo": "GII", "nombre": "Grado en Ingeniería Informática",
        }), reverse("catalogo_docente_tipo", args=["titulaciones"]))
        titulo = Titulacion.objects.get(curso_id=2026, codigo="10II")
        self.assertRedirects(self.client.post(reverse("alta_catalogo_docente", args=["asignaturas"]), {
            "codigo": "ABC", "nombre": "Asignatura de prueba", "titulacion": titulo.pk,
            "responsabilidad": "75", "coordinada": "on",
        }), reverse("catalogo_docente_tipo", args=["asignaturas"]))
        asignatura = Asignatura.objects.get(titulacion=titulo)
        filtros = {"q": "prueba", "estado": "activas", "titulacion": "10II", "orden": "-codigo"}
        listado = reverse("catalogo_docente_tipo", args=["asignaturas"], query=filtros)
        editar = reverse("editar_catalogo_docente", args=["asignaturas", asignatura.pk], query=filtros)
        self.assertContains(self.client.get(listado), f'href="{editar.replace("&", "&amp;")}"')
        self.assertContains(self.client.post(editar, {"accion": "borrar"}), "Dar de baja")
        asignatura.refresh_from_db()
        self.assertFalse(asignatura.borrada)
        borrar = {"accion": "borrar", "confirmar": "1"}
        restaurar = {"accion": "restaurar", "confirmar": "1"}
        self.assertRedirects(self.client.post(editar, borrar), listado)
        self.assertNotContains(self.client.get(catalogo), asignatura.nombre)
        self.assertContains(self.client.get(catalogo, {"estado": "borradas"}), asignatura.nombre)
        self.client.post(reverse("editar_catalogo_docente", args=["titulaciones", titulo.pk]), borrar)
        self.assertTrue(Titulacion.objects.filter(pk=titulo.pk).exists())
        self.client.post(editar, restaurar)
        self.assertContains(self.client.get(catalogo), asignatura.nombre)
        Curso.objects.filter(pk=2026).update(fase_id="definicion-coordinadores")
        self.assertEqual(self.client.post(editar, borrar).status_code, 302)
        asignatura.refresh_from_db()
        self.assertTrue(asignatura.borrada)
        self.client.post(editar, restaurar)
        self.assertEqual(self.client.post(reverse("importar_catalogo", args=["curso"]), {}).status_code, 403)
        sin_asignaturas = Titulacion.objects.create(curso_id=2026, codigo="10CD", acronimo="GCDIA", nombre="Grado sin asignaturas")
        titulos = reverse("catalogo_docente_tipo", args=["titulaciones"])
        editar_titulo = reverse("editar_catalogo_docente", args=["titulaciones", sin_asignaturas.pk])
        self.client.post(editar_titulo, borrar)
        self.assertNotContains(self.client.get(titulos), sin_asignaturas.nombre)
        self.assertContains(self.client.get(titulos, {"estado": "borradas"}), sin_asignaturas.nombre)
        self.client.post(editar_titulo, restaurar)
        self.assertContains(self.client.get(titulos), sin_asignaturas.nombre)
        self.client.force_login(self.docente)
        self.assertContains(self.client.get(catalogo), asignatura.nombre)

    def test_copia_reemplaza_catalogo_con_confirmacion_y_conserva_tribunales(self):
        Curso.objects.create(inicio=2025)
        anterior = Titulacion.objects.create(curso_id=2025, codigo="10II", acronimo="GII", nombre="Grado")
        destino = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Anterior")
        periodos = {"1S": [{"codigo_grupo": "A"}], "2S": [{"codigo_grupo": "A"}]}
        Asignatura.objects.create(titulacion=anterior, codigo="101", nombre="Origen", imparticion=periodos)
        vieja = Asignatura.objects.create(titulacion=destino, codigo="101", nombre="Antigua")
        archivada = Asignatura.objects.create(titulacion=destino, codigo="102", nombre="Archivada", borrada=True)
        tribunal = Tribunal.objects.create(
            curso_id=2026, ficha_asignatura=vieja, codigo="101", asignatura=vieja.nombre, titulacion="10II",
            coordinador=DocenteCurso.objects.get(curso_id=2026, persona=self.docente),
        )
        self.client.force_login(self.ptgas)
        enlace = reverse("importar_catalogo", args=["curso"])
        version = self.client.get(enlace).context["form"].initial["version"]
        self.assertEqual(self.client.post(enlace, {"version": version, "anterior": 2025}).status_code, 200)
        self.assertTrue(Asignatura.objects.filter(pk=vieja.pk).exists())
        self.assertRedirects(self.client.post(enlace, {"version": version, "anterior": 2025, "confirmar": "on"}),
                             reverse("catalogo_docente"))
        self.assertFalse(Asignatura.objects.filter(pk__in=[vieja.pk, archivada.pk]).exists())
        self.assertFalse(Titulacion.objects.filter(pk=destino.pk).exists())
        tribunal.refresh_from_db()
        self.assertEqual(tribunal.ficha_asignatura.imparticion, periodos)
        self.assertEqual(tribunal.ficha_asignatura.titulacion.curso_id, 2026)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(enlace, {"version": version, "anterior": 2025, "confirmar": "on"}).status_code, 403)

    def test_general_controla_la_identidad_y_el_departamento_de_apiupm(self):
        general = reverse("configurar_general")
        datos = {"nombre_departamento": "Departamento de Pruebas", "siglas_departamento": "DPR",
                 "codigo_departamento": "d271", "centro_referencia": "ETSIT", "max_grupos_master": 2, "max_grupos_grado": 6}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(general).status_code, 403)
        self.assertEqual(self.client.post(general, datos).status_code, 403)

        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(general), 'value="ETSIINF" selected')
        self.assertRedirects(self.client.post(general, datos), general)
        self.assertEqual(ConfiguracionGeneral.objects.get(pk=1).centro_referencia_id, "ETSIT")
        self.assertEqual(ConfiguracionGeneral.objects.get(pk=1).codigo_departamento, "D271")
        portada = self.client.get(reverse("inicio"))
        self.assertContains(portada, "Departamento de Pruebas")
        self.assertContains(portada, "DPR")
        self.assertNotContains(portada, "logo/gestion-docencia.svg")
        parametros = self.client.get(reverse("configurar_apiupm")).context["form"]
        self.assertEqual(list(parametros.fields), ["endpoint"])

        def descargar(api):
            self.assertEqual(api.raiz, "departamento.json/D271")
            plan = {"codigo": "10II", "acronimo": "GII", "nombre": "Titulación"}
            materias = [
                api.asignatura({"codigo": codigo, "nombre": nombre,
                                "departamentos": [{"codigo_departamento": responsable, "responsable": "S"}]}, {})
                for codigo, nombre, responsable in (("100", "Propia", "D271"), ("200", "Ajena", "D470"))
            ]
            return [(plan, materias)]

        enlace = reverse("importar_catalogo", args=["apiupm"])
        version = self.client.get(enlace).context["form"].initial["version"]
        with patch.object(ApiUPM, "catalogo", autospec=True, side_effect=descargar), \
                patch.object(ApiUPM, "departamentos", return_value={}):
            self.assertRedirects(self.client.post(enlace, {"version": version}), reverse("catalogo_docente"))
        self.assertTrue(Asignatura.objects.get(codigo="100").coordinada)
        self.assertFalse(Asignatura.objects.get(codigo="200").coordinada)
        catalogo = self.client.get(reverse("catalogo_docente"))
        self.assertContains(catalogo, "(propio)", count=1)
        self.assertContains(catalogo, "D470")

    def test_apiupm_estructura_responsables_grupos_y_curso(self):
        curso = Curso.objects.get(pk=2026)
        api = ApiUPM(ConfiguracionApiUPM(), curso, departamento="D470")
        self.assertEqual(api.anio, "202627")
        grupos = {"A1": {"codigo_grupo": "A1", "nombre_grupo": "Grupo A1", "idioma": "CAS"}}
        primero = {"codigo_duracion": "1S", "grupos_matricula": grupos}
        segundo = {"codigo_duracion": "2S", "grupos_matricula": grupos}
        anual = {"codigo_duracion": "A", "grupos_matricula": {}}
        ficha = {"codigo": "100", "nombre": "Programación", "curso": "1", "codigo_tipo_asignatura": "T",
                 "departamentos": [{"codigo_departamento": "D470", "responsable": "N"},
                                   {"codigo_departamento": "D271", "responsable": "S"}],
                 "idiomas": ["Castellano", "InglÃ©s"]}
        datos = api.asignatura(ficha, {"1S": primero, "2S": segundo})
        self.assertEqual(datos["imparticion"], {"1S": list(grupos.values()), "2S": list(grupos.values())})
        self.assertEqual(datos["departamento_responsable"], "D271")
        self.assertEqual(datos["idiomas"], "Castellano, Inglés")
        self.assertFalse(datos["coordinada"])
        self.assertFalse(datos["borrada"])
        self.assertIsNone(datos["responsabilidad"])
        self.assertEqual(api.asignatura(ficha, {"I": {}, "A": anual, "2S": segundo})["imparticion"], {"A": []})
        antigua = dict(ficha, imparticion={"1S": dict(primero, guia_json="https://www.upm.es/comun_gauss/publico/api/2025-26/1S/a.json")})
        with patch.object(api, "obtener", return_value={"100": antigua}):
            _, asignaturas = api.plan({"codigo": "10II", "nombre": "Grado"})
        self.assertEqual(asignaturas[0]["imparticion"], {"1S": list(grupos.values())})

    def test_apiupm_archiva_asignaturas_sin_responsable_y_permite_restaurarlas(self):
        curso = Curso.objects.get(pk=2026)
        api = ApiUPM(ConfiguracionApiUPM(), curso, departamento="D470")
        ficha = {"codigo": "100", "nombre": "Asignatura sin responsable",
                 "departamentos": [{"codigo_departamento": "D470", "responsable": ""}]}
        datos = [({"codigo": "30AD", "acronimo": "ADE", "nombre": "ADE"}, [api.asignatura(ficha, {})])]
        self.client.force_login(self.ptgas)
        enlace = reverse("importar_catalogo", args=["apiupm"])
        version = self.client.get(enlace).context["form"].initial["version"]
        with patch.object(ApiUPM, "catalogo", return_value=datos), patch.object(ApiUPM, "departamentos", return_value={}):
            self.assertRedirects(self.client.post(enlace, {"version": version}), reverse("catalogo_docente"))
        materia = Asignatura.objects.get(codigo="100")
        self.assertTrue(materia.borrada)
        lista = reverse("catalogo_docente")
        self.assertNotContains(self.client.get(lista), ficha["nombre"])
        self.assertContains(self.client.get(lista, {"estado": "borradas"}), ficha["nombre"])
        self.client.post(reverse("editar_catalogo_docente", args=["asignaturas", materia.pk]),
                         {"accion": "restaurar", "confirmar": "1"})
        self.assertContains(self.client.get(lista), ficha["nombre"])

    def test_error_de_apiupm_conserva_el_catalogo(self):
        titulo = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado")
        anterior = Asignatura.objects.create(titulacion=titulo, codigo="101", nombre="Antigua")
        enlace = reverse("importar_catalogo", args=["apiupm"])
        self.client.force_login(self.director)
        version = self.client.get(enlace).context["form"].initial["version"]
        with patch("personas.importacion_catalogo.ApiUPM.catalogo", side_effect=ErrorApiUPM("Respuesta incompleta.")):
            self.assertContains(self.client.post(enlace, {"version": version, "confirmar": "on"}), "Respuesta incompleta.")
        self.assertTrue(Asignatura.objects.filter(pk=anterior.pk).exists())

    def test_catalogo_filtros_tooltips_y_edicion_de_participantes_y_grupos(self):
        primero = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado de prueba")
        segundo = Titulacion.objects.create(curso_id=2026, codigo="30AD", acronimo="ADE", nombre="Administración de Empresas")
        ficha = Asignatura.objects.create(titulacion=primero, codigo="101", nombre="Programación de prueba",
                                         tipo_asignatura="T", departamento_responsable="D470", coordinada=True)
        Asignatura.objects.create(titulacion=segundo, codigo="102", nombre="Servicios de prueba", coordinada=False)
        self.client.force_login(self.ptgas)
        listado = reverse("catalogo_docente")
        vista = self.client.get(listado, {"titulacion": "10II", "coordinacion": "si"})
        self.assertContains(vista, 'data-detalle-catalogo="Grado de prueba"')
        self.assertContains(vista, 'data-detalle-catalogo="Básica"')
        self.assertContains(vista, 'data-detalle-catalogo="Lenguajes y Sistemas Informáticos e Ingeniería de Software"')
        self.assertNotContains(vista, "Servicios de prueba")
        editar = reverse("editar_catalogo_docente", args=["asignaturas", ficha.pk])
        datos = {
            "titulacion": primero.pk, "codigo": ficha.codigo, "nombre": ficha.nombre, "tipo_asignatura": "B",
            "departamento_responsable": ["D470"], "departamentos_participantes": ["D540"],
            "periodos": ["1S"], "responsabilidad": "45", "responsabilidad-D540": "55", "coordinada": "on",
            "grupos-TOTAL_FORMS": 2, "grupos-INITIAL_FORMS": 0,
            "grupos-0-periodo": "1S", "grupos-0-codigo_grupo": "G1", "grupos-0-nombre_grupo": "Grupo de prueba",
            "grupos-0-idioma": "CAS",
            "grupos-1-periodo": "1S", "grupos-1-codigo_grupo": "P1S", "grupos-1-nombre_grupo": "Grupo de prácticas",
            "grupos-1-idioma": "CAS", "grupos-1-excluido": "on",
        }
        invalida = self.client.post(editar, {**datos, "responsabilidad-D540": "56"})
        self.assertContains(invalida, "no pueden sumar más de 100 %")
        self.assertRedirects(self.client.post(editar, datos), reverse("catalogo_docente_tipo", args=["asignaturas"]))
        ficha.refresh_from_db()
        self.assertEqual(ficha.departamentos_participantes, ["D470", "D540"])
        self.assertEqual(ficha.responsabilidades_externas, {"D540": "55"})
        self.assertEqual(ficha.imparticion["1S"][0]["codigo_grupo"], "G1")
        self.assertTrue(ficha.imparticion["1S"][1]["excluido"])
        self.assertContains(self.client.get(editar), "Grupo de prueba")
        self.assertNotContains(self.client.get(listado), "1 grupo")
        Curso.objects.filter(pk=2026).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        self.client.force_login(self.docente)
        consulta = self.client.get(editar)
        self.assertContains(consulta, "<dt>Grupos de matrícula</dt><dd>2</dd>", html=True)
        self.assertContains(consulta, "<dt>Grupos incluidos en el recuento</dt><dd>1</dd>", html=True)
        self.assertContains(consulta, "<td>G1</td><td>Grupo de prueba</td><td>CAS</td>", html=True)
        self.assertContains(consulta, "<td>P1S</td><td>Grupo de prácticas</td><td>CAS</td><td>Excluido</td>", html=True)
        vista = self.client.get(listado)
        self.assertContains(vista, 'data-detalle-catalogo="G1 (1S)"')
        self.assertNotContains(vista, "P1S")

    def test_catalogo_advierte_de_grupos_ausentes_y_recuentos_fuera_de_umbral(self):
        master = Titulacion.objects.create(curso_id=2026, codigo="10AQ", nombre="Máster de prueba")
        grado = Titulacion.objects.create(curso_id=2026, codigo="10GQ", nombre="Grado de prueba")
        Asignatura.objects.create(titulacion=grado, codigo="0", nombre="Sin matrícula")
        grupos = {"1S": [{"codigo_grupo": str(i)} for i in range(1, 7)]}
        Asignatura.objects.create(titulacion=grado, codigo="1", nombre="Grupos de grado", imparticion=grupos)
        Asignatura.objects.create(titulacion=master, codigo="1", nombre="Grupos de máster", imparticion={
            "1S": [{"codigo_grupo": "1"}, {"codigo_grupo": "2"}, {"codigo_grupo": "P1", "excluido": True}],
        })
        self.client.force_login(self.ptgas)
        listado = reverse("catalogo_docente")
        vista = self.client.get(listado)
        self.assertContains(vista, "Sin grupos de matrícula")
        self.assertContains(vista, "Supera el umbral de máster (1)")
        self.assertContains(vista, "Supera el umbral de grado (5)")
        ConfiguracionGeneral.objects.filter(pk=1).update(max_grupos_master=2, max_grupos_grado=6)
        vista = self.client.get(listado)
        self.assertNotContains(vista, "Supera el umbral")
        self.assertContains(vista, 'data-detalle-catalogo="1 (1S), 2 (1S)"')

    def test_catalogo_muestra_departamento_externo_y_ects_del_dlsiis(self):
        titulacion = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado")
        Asignatura.objects.create(titulacion=titulacion, codigo="1", nombre="Asignatura compartida", ects=9,
                                  responsabilidad=50, departamento_responsable="D540", coordinada=False)
        Asignatura.objects.create(titulacion=titulacion, codigo="2", nombre="Asignatura completa", ects=6)
        Asignatura.objects.create(titulacion=titulacion, codigo="3", nombre="Reparto sin confirmar", ects=3,
                                  responsabilidad=None)
        self.client.force_login(self.ptgas)
        vista = self.client.get(reverse("catalogo_docente"))
        self.assertContains(vista, '<th scope="col">ECTS</th>', html=True)
        self.assertNotContains(vista, '<th scope="col">Coordinación</th>', html=True)
        self.assertContains(vista, 'data-detalle-catalogo="Matemática Aplicada a las Tecnologías de la Información y las Comunicaciones"')
        self.assertContains(vista, '<span class="reparto-ects">4,5/9 (50%)</span>', html=True)
        self.assertContains(vista, "<td>6</td>", html=True)
        self.assertContains(vista, "<td>3 <small>Reparto pendiente</small></td>", html=True)

    def test_traslada_responsabilidad_e_ignoradas_sin_sustituir_el_catalogo(self):
        Curso.objects.create(inicio=2025)
        origen = Titulacion.objects.create(curso_id=2025, codigo="30AD", acronimo="ADE", nombre="ADE", ignorada=True)
        destino = Titulacion.objects.create(curso_id=2026, codigo="30AD", acronimo="ADE", nombre="ADE")
        Asignatura.objects.create(titulacion=origen, codigo="1", nombre="Origen", responsabilidad=0,
                                  departamentos_participantes=["D520"], responsabilidades_externas={"D520": "100"})
        materia = Asignatura.objects.create(titulacion=destino, codigo="1", nombre="Destino", responsabilidad=80,
                                            departamentos_participantes=["D520"])
        otra = Asignatura.objects.create(titulacion=destino, codigo="2", nombre="Otra asignatura", responsabilidad=75)
        self.client.force_login(self.ptgas)
        ruta = reverse("trasladar_valores_catalogo", args=["responsabilidad"])
        self.assertRedirects(self.client.post(ruta, {"anterior": 2025, "destino": 2026}),
                             reverse("catalogo_docente_tipo", args=["asignaturas"]))
        materia.refresh_from_db()
        otra.refresh_from_db()
        self.assertEqual(materia.responsabilidad, 0)
        self.assertEqual(materia.responsabilidades_externas, {"D520": "100"})
        self.assertEqual(otra.responsabilidad, 75)
        ruta = reverse("trasladar_valores_catalogo", args=["ignoradas"])
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        datos = {"anterior": 2025, "destino": 2026}
        self.assertContains(self.client.post(ruta, datos), "Confirmar")
        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.client.post(ruta, {**datos, "confirmar": "1"})
        actualizacion, = [q["sql"] for q in consultas if q["sql"].startswith("UPDATE") and "personas_titulacion" in q["sql"]]
        self.assertNotIn("SELECT", actualizacion.upper())
        self.assertRedirects(respuesta, reverse("catalogo_docente_tipo", args=["titulaciones"]))
        self.assertContains(self.client.post(ruta, datos, follow=True), "Ya ignoradas: 1")
        destino.refresh_from_db()
        self.assertTrue(destino.ignorada)
        self.assertNotContains(self.client.get(reverse("catalogo_docente")), materia.nombre)
        editar = reverse("editar_catalogo_docente", args=["titulaciones", destino.pk])
        self.client.post(editar, {"accion": "incorporar", "confirmar": "1"})
        self.assertContains(self.client.get(reverse("catalogo_docente")), materia.nombre)

    def importar_catalogo_anterior(self):
        ruta = reverse("importar_catalogo", args=["curso"])
        version = self.client.get(ruta).context["form"].initial["version"]
        self.assertRedirects(self.client.post(ruta, {"anterior": 2026, "version": version}),
                             reverse("catalogo_docente"))

    def test_copia_inicial_y_transicion_delegada(self):
        titulo = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado")
        asignatura = Asignatura.objects.create(titulacion=titulo, codigo="ABC", nombre="Programación")
        Tribunal.objects.create(curso_id=2026, ficha_asignatura=asignatura, codigo="ABC", asignatura="Programación",
                                titulacion="10II", coordinador=DocenteCurso.objects.get(curso_id=2026, persona=self.docente))
        self.client.force_login(self.ptgas)
        self.client.post(reverse("nuevo_curso"), {"inicio": 2027})
        self.assertFalse(Titulacion.objects.filter(curso_id=2027).exists())
        self.assertFalse(Asignatura.objects.filter(titulacion__curso_id=2027).exists())
        self.assertFalse(Tribunal.objects.filter(curso_id=2027).exists())
        self.assertFalse(Curso.objects.get(pk=2027).tribunales_preparados)
        self.importar_catalogo_anterior()
        self.assertTrue(Tribunal.objects.filter(curso_id=2027).exists())
        avance = reverse("cambiar_fase", args=[FaseCurso.DEFINICION_COORDINADORES])
        self.assertContains(self.client.get(reverse("inicio")), 'aria-current="step"')
        self.assertNotContains(self.client.get(reverse("inicio")), f'action="{avance}"')
        self.assertEqual(self.client.post(avance).status_code, 403)
        director = Client()
        director.force_login(self.director)
        director.post(reverse("delegar_fases", args=[self.ptgas.pk]), {"delegar": "1", "confirmar": "1"})
        self.assertEqual(self.client.post(reverse("cambiar_fase", args=["solo-lectura"])).status_code, 403)
        listado = reverse("tribunales", query={"asignatura": "Programación", "titulacion": "10II"})
        vista = self.client.get(listado)
        self.assertContains(vista, f'<input type="hidden" name="volver" value="{listado.replace("&", "&amp;")}">', html=True)
        confirmacion = self.client.post(avance, {"volver": listado})
        self.assertContains(confirmacion, "Cambiar la fase del curso")
        self.assertContains(confirmacion, f'href="{listado.replace("&", "&amp;")}"')
        self.assertEqual(Curso.objects.get(pk=2027).fase_id, FaseCurso.EDICION_INICIAL)
        datos = dict(confirmacion.context["datos"])
        self.assertRedirects(self.client.post(avance, {**datos, "confirmar": "1"}), listado)
        vencida = self.client.post(avance, {**datos, "confirmar": "1", "volver": "https://example.net/"})
        self.assertRedirects(vencida, reverse("inicio"))
        self.assertEqual(Curso.objects.get(pk=2027).fase_id, FaseCurso.DEFINICION_COORDINADORES)
        trasladado = Tribunal.objects.get(curso_id=2027)
        self.assertEqual(trasladado.ficha_asignatura.titulacion.curso_id, 2027)
        self.assertEqual(trasladado.coordinador.persona, self.docente)
        trasladado.cambios.all().delete()
        trasladado.delete()
        self.client.post(reverse("cambiar_fase", args=[FaseCurso.EDICION_INICIAL]), {
            "confirmar": "1", "curso_confirmado": 2027, "fase_anterior": FaseCurso.DEFINICION_COORDINADORES,
        })
        self.assertFalse(Tribunal.objects.filter(curso_id=2027).exists())
        self.assertTrue(Curso.objects.get(pk=2027).tribunales_preparados)

    def test_preparar_tribunales_desde_el_catalogo_y_limitar_los_puestos(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.EDICION_INICIAL
        curso.save()
        titulo = Titulacion.objects.create(curso=curso, codigo="10II", nombre="Grado")
        ficha = Asignatura.objects.create(titulacion=titulo, codigo="001", nombre="Programación")
        Asignatura.objects.create(titulacion=titulo, codigo="002", nombre="Sin coordinación", coordinada=False)
        coordinador = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Externo")
        colaborador = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.PRE, nombre="Colaborador")
        ruta = reverse("designar_tribunal", args=[ficha.pk])
        self.client.force_login(self.director)
        lista = self.client.get(reverse("tribunales"))
        self.assertContains(lista, ruta)
        self.assertNotContains(lista, "Sin coordinación")
        self.assertNotContains(lista, "Colaboraciones y venias")
        self.assertEqual(self.client.post(ruta, {"coordinador": externo.pk}).status_code, 200)
        self.assertEqual(self.client.post(ruta, {"coordinador": coordinador.pk, "vocal": colaborador.pk}).status_code, 200)
        self.assertFalse(Tribunal.objects.filter(ficha_asignatura=ficha).exists())
        self.assertRedirects(self.client.post(ruta, {"coordinador": coordinador.pk, "vocal": externo.pk}),
                             reverse("tribunales"))
        self.assertEqual(Tribunal.objects.get(ficha_asignatura=ficha).vocal, externo)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(reverse("tribunales")).status_code, 403)
        self.assertEqual(self.client.get(reverse("comision")).status_code, 403)
        Curso.objects.filter(pk=curso.pk).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        self.assertEqual(self.client.get(reverse("comision")).status_code, 200)
        self.assertEqual(self.client.post(reverse("comision"), {"docente": coordinador.pk}).status_code, 403)
        self.assertIsNone(self.client.get(reverse("docentes_adicionales", args=["externos"])).context["form"])
        self.assertEqual(self.client.get(reverse("copiar_tribunales")).status_code, 403)

    def test_importar_tribunales_sustituye_designaciones_en_edicion(self):
        anterior = Curso.objects.get(pk=2026)
        plan = Titulacion.objects.create(curso=anterior, codigo="10II", acronimo="GII", nombre="Grado")
        ficha = Asignatura.objects.create(titulacion=plan, codigo="01", nombre="Programación")
        Tribunal.objects.create(curso=anterior, ficha_asignatura=ficha, codigo=ficha.codigo, titulacion=plan.codigo,
                                coordinador=DocenteCurso.objects.get(curso=anterior, persona=self.docente))
        self.client.force_login(self.director)
        self.client.post(reverse("nuevo_curso"), {"inicio": 2027})
        self.importar_catalogo_anterior()
        actual = Curso.objects.get(pk=2027)
        ficha_actual = Asignatura.objects.get(titulacion__curso=actual)
        director = DocenteCurso.objects.get(curso=actual, persona=self.director)
        designacion = Tribunal.objects.get(curso=actual, ficha_asignatura=ficha_actual)
        designacion.cambios.all().delete()
        designacion.coordinador = director
        designacion.save()
        Curso.objects.filter(pk=actual.pk).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        sobrante = Tribunal.objects.create(curso=actual, codigo="02", titulacion=plan.codigo, coordinador=director)
        ruta = reverse("copiar_tribunales")
        datos = {"origen": anterior.pk, "destino": actual.pk, "confirmar": "on"}
        self.assertEqual(self.client.post(ruta, datos).status_code, 403)
        Curso.objects.filter(pk=actual.pk).update(fase_id=FaseCurso.EDICION_INICIAL)
        self.assertEqual(self.client.post(ruta, {**datos, "confirmar": ""}).status_code, 200)
        self.assertTrue(Tribunal.objects.filter(pk=sobrante.pk).exists())
        self.assertRedirects(self.client.post(ruta, datos), reverse("tribunales"))
        designacion.refresh_from_db()
        self.assertEqual(designacion.coordinador.persona, self.docente)
        self.assertEqual(designacion.cambios.get().cambios["coordinador"]["anterior"]["id"], director.pk)
        sobrante.refresh_from_db()
        self.assertIsNone(sobrante.coordinador)
        self.assertEqual(sobrante.cambios.get().cambios["coordinador"]["anterior"]["id"], director.pk)
        self.assertTrue(Tribunal.objects.filter(curso=anterior).exists())

    def test_selector_y_marca_con_prefijo_de_despliegue(self):
        self.client.force_login(self.director)
        Curso.objects.create(inicio=2027)
        self.addCleanup(set_script_prefix, get_script_prefix())
        set_script_prefix("/gestion/")
        respuesta = self.client.post("/curso/seleccionar/", {
            "curso": 2027, "volver": "/gestion/tribunales/",
        }, SCRIPT_NAME="/gestion")
        self.assertEqual(respuesta["Location"], "/gestion/tribunales/")
        vista = self.client.get("/tribunales/", SCRIPT_NAME="/gestion")
        self.assertContains(vista, 'class="marca" href="/gestion/"')

    def test_busqueda_de_asignaturas_normaliza_tildes_y_mayusculas(self):
        anterior = Curso.objects.create(inicio=2025)
        plan = Titulacion.objects.create(curso_id=2026, codigo="10CD", nombre="Grado")
        otro_plan = Titulacion.objects.create(curso=anterior, codigo="10CD", nombre="Grado anterior")
        Asignatura.objects.create(titulacion=plan, codigo="001", nombre="ANÁLISIS MATEMÁTICO")
        Asignatura.objects.create(titulacion=otro_plan, codigo="001", nombre="Análisis anterior")
        Asignatura.objects.create(titulacion=plan, codigo="002", nombre="Física")
        self.client.force_login(self.director)
        for consulta in ("Análisis", "ANALISIS", "Ana\u0301lisis matematico", "001 análisis"):
            with self.subTest(consulta=consulta):
                vista = self.client.get(reverse("catalogo_docente"), {"q": consulta, "titulacion": "10CD"})
                self.assertContains(vista, "ANÁLISIS MATEMÁTICO")
                self.assertNotContains(vista, "Análisis anterior")
                self.assertNotContains(vista, "Física")

    def test_copia_designaciones_como_borrador_y_respeta_curso_y_permisos(self):
        plan = Titulacion.objects.create(curso_id=2026, codigo="10CD", nombre="Grado")
        ficha_origen = Asignatura.objects.create(titulacion=plan, codigo="001", nombre="Origen")
        ficha_destino = Asignatura.objects.create(titulacion=plan, codigo="002", nombre="Destino")
        director = DocenteCurso.objects.get(curso_id=2026, persona=self.director)
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        origen = Tribunal.objects.create(curso_id=2026, ficha_asignatura=ficha_origen, codigo="001", titulacion="10CD",
                                        coordinador=director, vocal=docente)
        destino = Tribunal.objects.create(curso_id=2026, ficha_asignatura=ficha_destino, codigo="002", titulacion="10CD",
                                         coordinador=docente)
        anterior = Curso.objects.create(inicio=2025)
        otro_docente = DocenteCurso.objects.create(curso=anterior, persona=self.director, tipo=DocenteCurso.Tipo.INTERNO)
        otro = Tribunal.objects.create(curso=anterior, coordinador=otro_docente)
        ruta = reverse("editar_tribunal", args=[destino.pk])
        otro_plan = Titulacion.objects.create(curso_id=2026, codigo="10II", nombre="Otro grado")
        ficha_otro_plan = Asignatura.objects.create(titulacion=otro_plan, codigo="003", nombre="Otra asignatura")
        Tribunal.objects.create(curso_id=2026, ficha_asignatura=ficha_otro_plan, codigo="003", titulacion="10II",
                                coordinador=director)
        datos = {"accion": "copiar_tribunal", "titulacion_origen": plan.codigo, "origen": origen.pk}
        self.client.force_login(self.director)
        vista = self.client.get(ruta)
        self.assertContains(vista, "<h1>Coordinadores y Tribunales</h1>", html=True)
        self.assertContains(vista, "<h2>Destino <small>Grado · 10CD</small></h2>", html=True)
        self.assertContains(vista, 'aria-label="Importar tribunal de otra asignatura"')
        self.assertContains(vista, 'aria-label="Vaciar tribunal"')
        self.assertContains(vista, 'form="edicion-tribunal" title="Guardar tribunal"')
        self.assertContains(vista, 'class="puestos-tribunal"')
        self.assertNotContains(vista, 'name="ficha_asignatura"')
        self.assertContains(vista, f'<option value="{origen.pk}" data-titulacion="10CD">Origen</option>', html=True)
        self.assertContains(self.client.get(reverse("nuevo_tribunal")), 'name="ficha_asignatura"')
        self.assertContains(self.client.get(reverse("historial_tribunal", args=[destino.pk])),
                            "<h1>Coordinadores y Tribunales</h1>", html=True)
        self.assertContains(self.client.post(ruta, {**datos, "titulacion_origen": otro_plan.codigo}),
                            "Selecciona una asignatura de la titulación elegida.")
        self.assertContains(self.client.post(ruta, {**datos, "origen": otro.pk}), "Escoja una opción válida")
        respuesta = self.client.post(ruta, datos)
        self.assertEqual(respuesta.context["form"].initial["coordinador"], director.pk)
        self.assertEqual(respuesta.context["form"].initial["vocal"], docente.pk)
        destino.refresh_from_db()
        self.assertEqual(destino.coordinador, docente)
        self.assertFalse(destino.cambios.exists())
        self.assertRedirects(self.client.post(ruta, {"coordinador": docente.pk, "ficha_asignatura": ficha_origen.pk}),
                             reverse("tribunales"))
        destino.refresh_from_db()
        self.assertEqual(destino.ficha_asignatura, ficha_destino)
        Curso.objects.filter(pk=2026).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(ruta, datos).context["form"].initial["coordinador"], director.pk)
        self.assertRedirects(self.client.post(ruta, {"coordinador": director.pk, "vocal": docente.pk}), reverse("tribunales"))
        destino.refresh_from_db()
        self.assertEqual(destino.coordinador, docente)
        self.assertEqual(destino.cambios.get().estado, CambioTribunal.Estado.PENDIENTE)

    def datos_horario(self, enlace, *tramos):
        contexto = self.client.get(enlace).context
        datos = {"version": contexto["version"], "edicion": contexto["edicion"], "horario-TOTAL_FORMS": len(tramos),
                 "horario-INITIAL_FORMS": 0}
        for indice, (dia, inicio, fin) in enumerate(tramos):
            datos.update({f"horario-{indice}-{campo}": valor for campo, valor in {
                "dia": dia, "inicio": inicio, "fin": fin,
            }.items()})
        return datos

    def test_importa_tutorias_del_mismo_docente_y_solo_guarda_al_confirmar_horario(self):
        anterior = Curso.objects.create(inicio=2024)
        otro = Curso.objects.create(inicio=2025)
        Tutoria.objects.create(curso=anterior, persona=self.docente, dia=2, inicio=time(9), fin=time(15))
        Tutoria.objects.create(curso=otro, persona=self.director, dia=1, inicio=time(10), fin=time(16))
        actual = Tutoria.objects.create(curso_id=2026, persona=self.docente, dia=1, inicio=time(9), fin=time(15))
        ruta = reverse("tutorias")
        self.client.force_login(self.docente)
        contexto = self.client.get(ruta).context
        self.assertEqual(list(contexto["form_importacion"].fields["origen"].queryset), [anterior])
        datos = {"version": contexto["version"], "edicion": contexto["edicion"],
                 "accion": "importar_tutorias", "origen": anterior.pk}
        with self.subTest("No permite seleccionar horarios de otra persona"):
            respuesta = self.client.post(ruta, {**datos, "origen": otro.pk})
            self.assertTrue(respuesta.context["form_importacion"].errors)
        respuesta = self.client.post(ruta, datos)
        self.assertEqual(respuesta.context["formset"].initial[0]["dia"], 2)
        self.assertEqual(Tutoria.objects.get(pk=actual.pk).dia, 1)
        self.assertRedirects(self.client.post(ruta, self.datos_horario(ruta, (2, "09:00", "15:00"))), ruta)
        self.assertEqual(Tutoria.objects.get(curso_id=2026, persona=self.docente).dia, 2)
        Curso.objects.filter(pk=2026).update(fase_id="solo-lectura")
        self.assertRedirects(self.client.post(ruta, datos), ruta)
        self.assertNotContains(self.client.get(ruta), "Importar horario de otro curso")

    def test_configurar_tutorias_por_categoria(self):
        url = reverse("capacidad")
        enlace = reverse("tutorias")
        figura = self.docente.categoria
        datos = {"figura": figura.pk, "maximo": "8", "tras_dos": "", "tutorias": 3}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.client.force_login(self.director)
        pagina = self.client.get(url)
        self.assertContains(pagina, 'data-detalle-catalogo=', count=3)
        self.assertContains(pagina, 'aria-label="Añadir figura"')
        self.assertContains(pagina, 'aria-label="Añadir cargo"')
        self.assertContains(pagina, "Figuras de profesorado")
        for valor in ("", "-1", "3.5", "169"):
            self.assertEqual(self.client.post(url, {**datos, "tutorias": valor}).status_code, 200)
        self.assertEqual(self.docente.horas_tutorias, 6)
        self.assertRedirects(self.client.post(url, datos), url + "#figuras")
        self.assertEqual(self.docente.horas_tutorias, 3)
        self.client.force_login(self.docente)
        self.assertContains(self.client.get(enlace), 'data-objetivo="180"')
        self.assertEqual(self.client.post(enlace, self.datos_horario(enlace, (1, "10:00", "12:00"))).status_code, 200)
        self.assertRedirects(self.client.post(enlace, self.datos_horario(enlace, (1, "10:00", "13:00"))), enlace)
        self.assertContains(self.client.get(reverse("inicio")), "Tutorías completas · 3 h semanales.")
        self.client.force_login(self.director)
        editar = reverse("editar_tutorias", args=[self.docente.pk])
        self.assertNotContains(self.client.get(enlace, {"horas": "mas"}), editar)
        self.assertRedirects(self.client.post(url, {**datos, "tutorias": 0}), url + "#figuras")
        self.assertEqual(self.docente.horas_tutorias, 0)
        self.assertContains(self.client.get(enlace, {"horas": "mas"}), editar)
        self.assertEqual(Tutoria.objects.filter(persona=self.docente).count(), 1)

    def test_backup_tutorias_por_categoria(self):
        figura = self.docente.categoria
        Categoria.objects.filter(pk=figura.pk).update(tutorias=3)
        archivo, = crear_copias([Alcance(administracion=True)])
        Categoria.objects.filter(pk=figura.pk).update(tutorias=5)
        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("acceso"))
        self.assertEqual(self.docente.horas_tutorias, 3)

    def test_tutorias_propias_y_fase_de_solo_lectura(self):
        self.client.force_login(self.docente)
        enlace = reverse("tutorias")
        datos = self.datos_horario(enlace, (1, "11:00", "14:00"), (2, "11:00", "14:00"))
        self.assertRedirects(self.client.post(enlace, datos), enlace)
        registros = Tutoria.objects.filter(persona=self.docente, curso_id=2026)
        editar = reverse("editar_tutorias", args=[self.docente.pk])
        self.client.force_login(self.secretaria)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        self.assertEqual(self.client.post(editar, datos).status_code, 403)
        self.client.force_login(self.docente)
        Curso.objects.filter(pk=2026).update(fase_id="solo-lectura")
        self.assertContains(self.client.get(enlace), "11:00–14:00")
        respuesta = self.client.post(enlace, datos, follow=True)
        self.assertContains(respuesta, "La fase del curso ha cambiado.")
        self.assertContains(respuesta, "Tendrás que rehacer tus ediciones.")
        self.assertEqual(self.client.post(enlace, {**datos, "edicion": "invalida"}).status_code, 403)
        self.assertEqual(registros.count(), 2)

    def test_propuesta_abierta_avisa_si_la_asignatura_causa_baja_o_cambia_la_fase(self):
        Curso.objects.filter(pk=2026).update(fase_id=FaseCurso.DEFINICION_COORDINADORES)
        titulo = Titulacion.objects.create(curso_id=2026, codigo="10II", acronimo="GII", nombre="Grado")
        ficha = Asignatura.objects.create(titulacion=titulo, codigo="ABC", nombre="Programación")
        coordinador = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        secretaria = DocenteCurso.objects.get(curso_id=2026, persona=self.secretaria)
        tribunal = Tribunal.objects.create(curso_id=2026, ficha_asignatura=ficha, codigo="ABC",
                                           asignatura=ficha.nombre, titulacion="10II", coordinador=coordinador)
        self.client.force_login(self.docente)
        enlace = reverse("editar_tribunal", args=[tribunal.pk])
        token = self.client.get(enlace).context["edicion"]
        datos = {"edicion": token, "coordinador": coordinador.pk, "secretario": secretaria.pk}
        Asignatura.objects.filter(pk=ficha.pk).update(borrada=True)
        respuesta = self.client.post(enlace, datos, follow=True)
        self.assertRedirects(respuesta, reverse("tribunales"))
        self.assertContains(respuesta, "La asignatura se ha dado de baja")
        self.assertContains(respuesta, "Tendrás que rehacer tus ediciones.")
        self.assertEqual(self.client.post(enlace, {}).status_code, 404)
        Asignatura.objects.filter(pk=ficha.pk).update(borrada=False)
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        respuesta = self.client.post(enlace, datos, follow=True)
        self.assertContains(respuesta, "La fase del curso ha cambiado.")
        self.assertFalse(tribunal.cambios.exists())

    def test_tutoria_administrativa_respeta_el_permiso_del_colectivo(self):
        enlace = reverse("editar_tutorias", args=[self.docente.pk])
        self.client.force_login(self.ptgas)
        datos = self.datos_horario(enlace, (1, "11:00", "12:00"))
        respuesta = self.client.post(enlace, datos, follow=True)
        self.assertContains(respuesta, "Horario guardado con 1 h de 6 h")
        tutoria = Tutoria.objects.get(persona=self.docente)
        listado = self.client.get(reverse("tutorias"))
        self.assertContains(listado, f'href="{enlace}"')
        self.assertContains(listado, "11:00–12:00")
        self.assertEqual(tutoria.inicio, time(11))
        self.assertNotContains(respuesta, 'name="horario-0-lugar"')
        self.assertTrue(Auditoria.objects.filter(accion="guardar_horario_tutorias", actor=self.ptgas, persona=self.docente).exists())
        respuesta = self.client.post(enlace, self.datos_horario(enlace, (2, "09:00", "16:00")), follow=True)
        self.assertContains(respuesta, "Horario guardado con 7 h de 6 h")
        FaseCurso.objects.filter(pk=FaseCurso.EDICION_INICIAL).update(administrar_tutorias=False)
        self.assertEqual(self.client.post(enlace, datos).status_code, 403)

    def test_tutorias_excluye_las_bajas_y_conserva_sus_tramos(self):
        tramo = Tutoria.objects.create(curso_id=2026, persona=self.docente, dia=1, inicio=time(11), fin=time(12))
        listado = reverse("tutorias")
        editar = reverse("editar_tutorias", args=[self.docente.pk])
        self.client.force_login(self.ptgas)
        datos = self.datos_horario(editar, (1, "10:00", "12:00"))
        self.assertContains(self.client.get(listado), f'href="{editar}"')
        Persona.objects.filter(pk=self.docente.pk).update(is_active=False)
        self.assertNotContains(self.client.get(listado), f'href="{editar}"')
        self.assertEqual(self.client.get(editar).status_code, 404)
        self.assertEqual(self.client.post(editar, datos).status_code, 404)
        tramo.refresh_from_db()
        self.assertEqual(tramo.inicio, time(11))

    def test_tutorias_ayudantes_total_exacto_y_guardado_atomico(self):
        categoria = Categoria.objects.get(nombre="L.D. AYUDANTE")
        PeriodoCategoria.objects.filter(persona=self.docente).update(categoria=categoria)
        self.client.force_login(self.docente)
        enlace = reverse("tutorias")
        registros = Tutoria.objects.filter(persona=self.docente)
        respuesta = self.client.post(enlace, self.datos_horario(enlace, (1, "11:00", "14:45")))
        self.assertContains(respuesta, "Debe sumar 4 h semanales")
        self.assertFalse(registros.exists())
        superpuesto = self.datos_horario(enlace, (1, "11:00", "13:00"), (1, "12:00", "14:00"))
        self.assertContains(self.client.post(enlace, superpuesto), "Hay tutorías que se solapan")
        datos = self.datos_horario(enlace, (1, "11:00", "13:15"), (1, "13:15", "15:00"))
        self.assertRedirects(self.client.post(enlace, datos), enlace)
        guardadas = list(registros.values_list("pk", flat=True))
        self.assertEqual(len(guardadas), 2)
        respuesta = self.client.post(enlace, self.datos_horario(enlace, (1, "11:00", "16:00")))
        self.assertContains(respuesta, "Debe sumar 4 h semanales")
        self.assertEqual(list(registros.values_list("pk", flat=True)), guardadas)
        self.assertContains(self.client.post(enlace, datos, follow=True), "otra sesión")
        self.assertEqual(list(registros.values_list("pk", flat=True)), guardadas)
        categoria.nombre = "L.D. PRF.AYUDANTE DOCTOR"
        categoria.save(update_fields=["nombre"])
        self.assertEqual(self.client.get(enlace).context["objetivo"], 360)

    def test_matriz_de_permisos_aplica_las_casillas_en_cualquier_fase(self):
        self.client.force_login(self.director)
        ruta = reverse("editar_fase", args=["carga-docente"])
        vista = self.client.get(ruta)
        self.assertContains(vista, '<th scope="col">Profesorado</th>', html=True)
        self.assertContains(vista, '<th scope="col">Administración</th>', html=True)
        self.assertNotContains(vista, "disabled")
        for accion in ("S1", "S2"):
            self.assertContains(vista, f"Editar carga docente · {accion}")
            self.assertContains(vista, f"Editar autorizaciones · {accion}")
        direccion = self.client.get(reverse("editar_fase", args=[FaseCurso.DEFINICION_COORDINADORES]))
        self.assertFalse(direccion.context["form"].fields["proponer_tribunales"].disabled)
        self.assertRedirects(self.client.post(ruta, {
            "nombre": "Carga docente", "orden": 30, "ver_asignaturas": "on", "ver_tribunales": "on",
            "proponer_tribunales": "on", "editar_tribunales": "on",
            "administrar_docencia_s1": "on", "editar_docencia_s2": "on",
        }), ruta)
        fase = FaseCurso.objects.get(pk="carga-docente")
        self.assertTrue(fase.proponer_tribunales)
        self.assertEqual(fase.periodos_editables_docencia(self.director), ("1S", "A", "I"))
        self.assertEqual(fase.periodos_editables_docencia(self.docente), ("2S", "A", "I"))
        curso = Curso.objects.get(pk=2026)
        curso.fase = fase
        curso.save(update_fields=["fase"])
        tribunal = Tribunal.objects.create(
            curso=curso, codigo="A1", asignatura="Programación", titulacion="GII",
            coordinador=DocenteCurso.objects.get(curso=curso, persona=self.docente),
        )
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(reverse("editar_tribunal", args=[tribunal.pk])).status_code, 200)

    def test_inicio_distingue_los_periodos_editables_de_carga_docente(self):
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        FaseCurso.objects.filter(pk="carga-docente").update(
            editar_docencia_s1=False, editar_docencia_s2=True,
        )
        plan = Titulacion.objects.create(curso_id=2026, codigo="10II", nombre="Grado")
        coordinador = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        for codigo, nombre, periodos in [
            ("A1", "Asignatura de primero", ("1S",)),
            ("A2", "Asignatura de segundo", ("2S",)),
            ("A3", "Asignatura de ambos", ("1S", "2S")),
            ("A4", "Asignatura anual", ("A",)),
            ("A5", "Asignatura indeterminada", ()),
        ]:
            ficha = Asignatura.objects.create(titulacion=plan, codigo=codigo, nombre=nombre,
                                              imparticion={periodo: [] for periodo in periodos})
            Tribunal.objects.create(curso_id=2026, codigo=codigo, titulacion=plan.codigo,
                                    ficha_asignatura=ficha, coordinador=coordinador)
        self.client.force_login(self.docente)
        vista = self.client.get(reverse("inicio"))
        for texto in (
            "Asignatura de primero · Edición cerrada",
            "Asignatura de segundo · Edición habilitada (segundo semestre)",
            "Asignatura de ambos · Edición habilitada (segundo semestre)",
            "Asignatura anual · Edición habilitada (anual)",
            "Asignatura indeterminada · Edición habilitada (indefinida)",
        ):
            self.assertIn(texto, strip_tags(vista.content.decode()))
        FaseCurso.objects.filter(pk="carga-docente").update(editar_docencia_s2=False)
        vista = self.client.get(reverse("inicio"))
        for texto in ("Asignatura anual", "Asignatura indeterminada", "Asignatura de segundo"):
            self.assertIn(f"{texto} · Edición cerrada", strip_tags(vista.content.decode()))

    def test_cotejo_de_apolo_respeta_la_cobertura_y_compara_horas_repartidas(self):
        ficha, ajena, *_ = self.preparar_asignaturas_autorizaciones()
        ficha.imparticion = {"1S": [{"codigo_grupo": g} for g in ("C1", "C2", "LOCAL")] + [
            {"codigo_grupo": "P", "excluido": True},
        ]}
        ficha.save(update_fields=["imparticion"])
        curso = ficha.titulacion.curso
        clase = GrupoClase.objects.create(curso=curso, periodo="1S")
        for grupo in ("C1", "C2"):
            MatriculaEnClase.objects.create(clase=clase, asignatura=ficha, periodo="1S", codigo=grupo)
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        HorasDeClase.objects.create(clase=clase, docente=docente, horas=16)
        colaboradora = DocenteCurso.objects.create(curso=curso, nombre="Colaboradora de prueba", tipo=DocenteCurso.Tipo.PRE)
        SolicitudDocente.objects.create(asignatura=ficha, beneficiario=colaboradora, horas=5, autor=self.docente)
        HorasDeClase.objects.create(clase=clase, docente=colaboradora, horas=2)
        vinculado = f"{self.docente.last_name.upper()}, {self.docente.first_name.upper()}"
        columnas = [ficha.titulacion.codigo, "Plan de prueba", "1er curso", ficha.codigo, "Asignatura de prueba"]

        def crear_csv(nombre, filas):
            salida = io.StringIO()
            csv.writer(salida, delimiter=";").writerows([CABECERA, *filas])
            return SimpleUploadedFile(nombre, salida.getvalue().encode("cp1252"), content_type="text/csv")

        filas = [
            [*columnas, "C1", "Grupo 1", "Primer Semestre", vinculado, "2,5", "2,5", "0"],
            [*columnas, "C1", "Grupo 1", "Primer Semestre", "DOCENTE, EXTERNO", "1", "0", "0"],
            [*columnas, "C2", "Grupo 2", "Primer Semestre", vinculado, "0", "0", "0"],
            [*columnas, "P", "GRUPO PRÁCTICAS", "Primer Semestre"],
            [*columnas, "X", "Grupo ajeno", "Primer Semestre"],
        ]
        archivo = "listado_profesores_APOLO_2026-27_D470_X_Grados.csv"
        ruta = reverse("cotejo_apolo")
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.post(ruta, {"archivos": crear_csv(archivo, filas)}).status_code, 403)

        self.client.force_login(self.ptgas)
        vista = self.client.post(ruta, {"archivos": [crear_csv(archivo, filas), crear_csv(archivo, filas)]})
        self.assertContains(vista, "Cotejo con Apolo")
        self.assertEqual(vista.context["grupos_apolo"], 4)
        self.assertEqual(vista.context["materias"], 1)
        self.assertEqual({(clave[3], motivo) for clave, _, _, motivo, _ in vista.context["grupos"]}, {
            ("P", "Grupo excluido en el catálogo"),
            ("X", "Grupo ausente del catálogo"),
            ("LOCAL", "Grupo activo ausente de Apolo"),
        })
        grupos_horas = vista.context["horas_por_asignatura"]
        self.assertEqual(len(grupos_horas), 1)
        self.assertEqual(grupos_horas[0][0], (ficha.titulacion.codigo, ficha.codigo))
        self.assertContains(vista, "data-plegar-horas")
        self.assertContains(vista, '<details class="asignatura-horas-apolo"', count=1)
        horas = {(clave[3], local, apolo, diferencia, motivo) for clave, _, _, local, apolo, diferencia, motivo
                 in grupos_horas[0][2]}
        self.assertEqual(horas, {
            ("C1", 8, 5, 3, "Horas distintas"),
            ("C1", 0, 1, -1, "Horas solo en Apolo"),
            ("C2", 8, 0, 8, "Pendiente de subir"),
            ("C1", 1, 0, 1, "Autorización pendiente de aprobación UPM"),
            ("C2", 1, 0, 1, "Autorización pendiente de aprobación UPM"),
        })
        self.assertTrue(all(clave[1] != ajena.codigo for clave, *_ in vista.context["grupos"]))
        self.assertEqual(HorasDeClase.objects.filter(clase=clase).count(), 2)
        anterior = crear_csv(archivo.replace("2026-27", "2025-26"), filas)
        self.assertContains(self.client.post(ruta, {"archivos": anterior}), "corresponde a otro curso académico")
        invalido = SimpleUploadedFile("apolo.csv", b"texto;sin;cabecera")
        respuesta = self.client.post(ruta, {"archivos": invalido})
        self.assertContains(respuesta, "la cabecera no coincide")
        self.assertNotContains(respuesta, "Diferencias de grupos con Apolo")

    def test_cotejo_de_asignaturas_ajenas_solo_compara_plantilla_del_curso(self):
        ficha = self.preparar_asignaturas_autorizaciones()[-1]
        ficha.coordinada = False
        ficha.departamento_responsable = "D400"
        ficha.responsabilidad = 50
        ficha.save()
        curso = ficha.titulacion.curso
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        for codigo in ("1", "2"):
            clase = GrupoClase.objects.create(curso=curso, periodo="1S")
            MatriculaEnClase.objects.create(clase=clase, asignatura=ficha, periodo="1S", codigo=codigo)
            HorasDeClase.objects.create(clase=clase, docente=docente, horas=8)
        salida = io.StringIO()
        csv_apolo = csv.writer(salida, delimiter=";")
        csv_apolo.writerow(CABECERA)
        for codigo, persona, horas in [("1", self.docente, "5"), ("2", self.docente, "6"),
                                       ("1", self.director, "1"), ("2", None, "20")]:
            nombre = f"{persona.last_name}, {persona.first_name}".upper() if persona else "AJENO, EXTERNO"
            csv_apolo.writerow([ficha.titulacion.codigo, "Grado", "1", ficha.codigo, ficha.nombre,
                                codigo, "Grupo", "Primer Semestre", nombre, horas, "1,5", "0,5"])
        self.client.force_login(self.director)
        archivo = SimpleUploadedFile("apolo.csv", salida.getvalue().encode("utf-8"))
        vista = self.client.post(reverse("cotejo_apolo"), {"archivos": archivo})
        self.assertEqual(vista.context["horas_por_asignatura"], [])
        self.assertContains(vista, "Asignaturas a cargo de otros departamentos")
        self.assertNotContains(vista, "AJENO, EXTERNO")
        self.assertCountEqual([(clave[3], local, apolo, diferencia, motivo)
                               for clave, _, _, local, apolo, diferencia, motivo in vista.context["diferencias_internas"]],
                              [("1", 8, 7, 1, "Horas distintas"), ("1", 0, 3, -3, "Horas solo en Apolo")])

    def test_apolo_ignora_materias_y_planes_sin_matricula_y_filtra_la_responsabilidad(self):
        primera, segunda, *_ = self.preparar_asignaturas_autorizaciones()
        curso = primera.titulacion.curso
        primera.departamento_responsable = "D400"
        primera.departamentos_participantes = ["D400", "D470"]
        primera.responsabilidad = 40
        primera.save(update_fields=["departamento_responsable", "departamentos_participantes", "responsabilidad"])
        segunda.reporte_docencia_habilitado = False
        segunda.save(update_fields=["reporte_docencia_habilitado"])
        plan = Titulacion.objects.create(curso=curso, codigo="09SL", nombre="Máster sin matrícula")
        sin_matricula = Asignatura.objects.create(titulacion=plan, codigo="SIN", nombre="Sin matrícula",
                                                   imparticion={"1S": [{"codigo_grupo": "G"}]})
        no_exportada = Asignatura.objects.create(titulacion=plan, codigo="FALTA", nombre="Fuera del CSV",
                                                  imparticion={"1S": [{"codigo_grupo": "G2"}]})

        def apolo(asignatura, *datos):
            return [asignatura.titulacion.codigo, asignatura.titulacion.nombre, "1er curso",
                    asignatura.codigo, asignatura.nombre, *datos]

        sin_alumnos = "no tiene grupos de matrícula con alumnos de este plan"
        filas = [
            apolo(primera, "1", "Grupo 1", "Primer Semestre", "APELLIDO, NOMBRE", "5", "0", "0"),
            apolo(segunda, sin_alumnos),
            apolo(sin_matricula, sin_alumnos),
        ]

        def cotejar(incluir_todo=False):
            salida = io.StringIO()
            final = [apolo(no_exportada, sin_alumnos)] if incluir_todo else []
            csv.writer(salida, delimiter=";").writerows([CABECERA, *filas, *final])
            archivo = SimpleUploadedFile("apolo.csv", salida.getvalue().encode("cp1252"))
            return self.client.post(reverse("cotejo_apolo"), {"archivos": archivo})

        accion = reverse("ignorar_desde_apolo")
        self.client.force_login(self.ptgas)
        vista = cotejar()
        self.assertContains(vista, "Ignorar asignatura")
        self.assertNotContains(vista, "Ignorar titulación")
        self.assertContains(vista, "data-filtrar-titulacion")
        self.assertContains(vista, '<option value="Apolo indica que no hay matrícula">', html=False)
        self.assertTrue(all(clave[:2] != (segunda.titulacion.codigo, segunda.codigo)
                            for clave, *_ in vista.context["grupos"]))
        self.assertEqual(vista.context["horas_por_asignatura"], [])
        self.assertContains(vista, "Ignorar todas")
        self.assertContains(vista, 'data-ayuda-apolo="Apolo indica que no hay matrícula"')
        completa = cotejar(incluir_todo=True)
        self.assertContains(completa, "Ignorar titulación 09SL")
        [(titulacion, token_plan)] = completa.context["planes_ignorables"]
        self.assertEqual(titulacion, plan)
        token_asignatura = next(token for clave, _, _, _, token in completa.context["grupos"]
                                if clave[:2] == (plan.codigo, sin_matricula.codigo))
        segundo_token = next(token for clave, _, _, _, token in completa.context["grupos"]
                             if clave[:2] == (plan.codigo, no_exportada.codigo))
        solicitud = {"accion_apolo": token_asignatura}
        lote = {"accion_apolo": [token_asignatura, segundo_token]}
        json = {"accept": "application/json"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(accion, solicitud, headers=json).status_code, 403)

        self.client.force_login(self.ptgas)
        fase_original = curso.fase_id
        Curso.objects.filter(pk=curso.pk).update(fase_id=FaseCurso.SOLO_LECTURA)
        self.assertEqual(self.client.post(accion, solicitud, headers=json).status_code, 403)
        self.assertNotContains(cotejar(True), "Ignorar titulación 09SL")
        Curso.objects.filter(pk=curso.pk).update(fase_id=fase_original)
        self.assertEqual(self.client.post(accion, {"accion_apolo": token_asignatura + "x"}, headers=json).status_code, 400)
        self.assertEqual(self.client.post(accion, solicitud, headers=json).json()["asignatura"], sin_matricula.codigo)
        sin_matricula.refresh_from_db()
        self.assertFalse(sin_matricula.reporte_docencia_habilitado)
        self.assertFalse(sin_matricula.borrada)
        invalido = self.client.post(accion, {"accion_apolo": [segundo_token, token_asignatura + "x"]}, headers=json)
        self.assertEqual(invalido.status_code, 400)
        no_exportada.refresh_from_db()
        self.assertTrue(no_exportada.reporte_docencia_habilitado)
        mixto = self.client.post(accion, {"accion_apolo": [segundo_token, token_plan]}, headers=json)
        self.assertEqual(mixto.status_code, 403)
        respuesta_lote = self.client.post(accion, lote, headers=json)
        self.assertEqual(respuesta_lote.status_code, 200)
        self.assertEqual({fila["asignatura"] for fila in respuesta_lote.json()["asignaturas_ignoradas"]},
                         {sin_matricula.codigo, no_exportada.codigo})
        no_exportada.refresh_from_db()
        self.assertFalse(no_exportada.reporte_docencia_habilitado)
        self.assertEqual(self.client.post(accion, {"accion_apolo": token_plan}, headers=json).json()["titulacion"], plan.codigo)
        plan.refresh_from_db()
        self.assertTrue(plan.ignorada)
        self.assertTrue(all(clave[0] != plan.codigo for clave, *_ in cotejar(True).context["grupos"]))
        self.assertTrue(Auditoria.objects.filter(accion="ignorar_titulacion", detalle__origen="cotejo_apolo").exists())

    def test_carga_docente_abre_y_guarda_un_grupo_sin_clase_registrada(self):
        primero, *_ = self.preparar_asignaturas_autorizaciones()
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        self.client.force_login(self.docente)
        ruta = reverse("carga_grupo", args=[primero.pk, "1S", "1"])
        detalle = self.client.get(ruta)
        self.assertContains(detalle, 'name="aula"')
        self.assertContains(detalle, 'name="centro"')
        self.assertContains(detalle, 'value="ETSIINF" data-referencia selected')
        self.assertFalse(MatriculaEnClase.objects.filter(asignatura=primero).exists())
        asignatura = reverse("carga_asignatura", args=[primero.pk])
        vista = self.client.get(asignatura)
        self.assertContains(vista, "data-horas-clase", count=2)
        self.assertContains(vista, "Grupo 1 · 1S")
        self.assertContains(vista, "Grupo 2 · 1S")
        ids = [grupo["form"]["desdoblar"].id_for_label for grupo in vista.context["grupos"]]
        self.assertEqual(len(set(ids)), 2)
        grupo1, grupo2 = vista.context["grupos"]
        datos = {**self.datos_grupo(grupo1, [(docente, 0, 45), (docente, 1, 15), (docente, 2, 5)], 2),
                 **self.datos_grupo(grupo2, [(docente, 0, 40)])}
        rechazado = self.client.post(asignatura, {**datos, grupo1["form"]["subgrupos"].html_name: "6"})
        self.assertContains(rechazado, "data-horas-clase", count=2)
        self.assertContains(rechazado, "6 no es una de las opciones disponibles")
        fallo_del_segundo = {**datos, f'{grupo2["profesorado"].prefix}-0-horas_0': 61}
        self.assertContains(self.client.post(asignatura, fallo_del_segundo), "supera el máximo de 12 h/ECTS")
        self.assertFalse(MatriculaEnClase.objects.filter(asignatura=primero).exists())
        peor_subgrupo = {**datos, f'{grupo1["profesorado"].prefix}-0-horas_1': 16}
        self.assertContains(self.client.post(asignatura, peor_subgrupo), "supera el máximo de 12 h/ECTS")
        self.assertFalse(HorasDeClase.objects.exists())
        self.assertRedirects(self.client.post(asignatura, datos), asignatura)
        self.assertEqual(HorasDeClase.objects.count(), 4)
        guardada = self.client.get(asignatura)
        self.assertEqual(guardada.context["comunes_media"], 42.5)
        self.assertEqual(guardada.context["pequenas_media"], 5)
        self.assertEqual(guardada.context["total_media"], 47.5)
        self.assertEqual(guardada.context["comunes_ects"], 8.5)
        self.assertEqual(guardada.context["pequenas_ects"], 1)
        self.assertEqual(guardada.context["media_ects"], 9.5)
        self.assertEqual((guardada.context["imparticion"], guardada.context["semestres"]), (["Semestral"], ["1S"]))
        self.assertContains(guardada, "data-fila-subgrupo", count=2)
        self.assertTrue(guardada.context["grupos"][0]["aviso_subgrupos"])
        self.assertTrue(guardada.context["aviso_pequenas"])
        self.assertTrue(guardada.context["aviso_ects"])

    def test_importar_y_borrar_docencia_de_grupo_con_permisos_y_guardado(self):
        destino, *_, ajena = self.preparar_asignaturas_autorizaciones()
        actual = destino.titulacion.curso
        anterior = Curso.objects.create(inicio=2025, fase_id=FaseCurso.SOLO_LECTURA)
        plan = Titulacion.objects.create(curso=anterior, codigo="10II", nombre="Grado anterior")
        materia = Asignatura.objects.create(titulacion=plan, codigo="1", nombre="Asignatura anterior", ects=5,
                                            imparticion={"1S": [{"codigo_grupo": "G"}]})
        antiguo_docente = DocenteCurso.objects.create(curso=anterior, persona=self.docente, tipo=DocenteCurso.Tipo.INTERNO)
        Tribunal.objects.create(curso=anterior, ficha_asignatura=materia, coordinador=antiguo_docente)
        docente = DocenteCurso.objects.get(curso=actual, persona=self.docente)
        origen = GrupoClase.objects.create(curso=anterior, periodo="1S", aula="A1", subgrupos=2)
        MatriculaEnClase.objects.create(clase=origen, asignatura=materia, periodo="1S", codigo="G")
        HorasDeClase.objects.bulk_create([
            HorasDeClase(clase=origen, docente=antiguo_docente, subgrupo=indice, horas=horas)
            for indice, horas in enumerate((35, 10, 10))
        ])
        actual_otro_grupo = GrupoClase.objects.create(curso=actual, periodo="1S", aula="A2")
        MatriculaEnClase.objects.create(clase=actual_otro_grupo, asignatura=destino, periodo="1S", codigo="2")
        HorasDeClase.objects.create(clase=actual_otro_grupo, docente=docente, horas=40)

        self.client.force_login(self.docente)
        vista_grupo = reverse("carga_grupo", args=[destino.pk, "1S", "1"])
        self.assertContains(self.client.get(vista_grupo), f'data-origen-grupo="{actual_otro_grupo.pk}"')
        self.assertContains(self.client.get(vista_grupo), 'data-curso="2026"')
        ruta = reverse("importar_grupo_docente", args=[destino.pk])
        parametros = {"periodo": "1S", "codigo": "1"}
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[2026, "2026/2027"], [2025, "2025/2026"]])
        parametros["curso"] = anterior.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[plan.pk, "Grado anterior · 10II"]])
        parametros["titulacion"] = plan.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[materia.pk, "Asignatura anterior · 1"]])
        parametros["asignatura"] = materia.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[str(origen.pk), "Grupo G · 1S · 2025/2026 · 55 h guardadas", True]])
        parametros["grupo"] = origen.pk
        datos = self.client.get(ruta, parametros).json()
        self.assertEqual(datos, {"subgrupos": 2, "filas": [
            {"docente": docente.pk, "horas": {"0": "35.00", "1": "10.00", "2": "10.00"}},
        ]})
        self.assertFalse(MatriculaEnClase.objects.filter(asignatura=destino, codigo="1").exists())
        rapido = self.client.get(ruta, {**parametros, "curso": actual.pk, "titulacion": destino.titulacion_id,
                                       "asignatura": destino.pk, "grupo": actual_otro_grupo.pk})
        self.assertEqual(rapido.json(), {"subgrupos": 0, "filas": [{"docente": docente.pk, "horas": {"0": "40.00"}}]})

        horas = [(docente, int(indice), valor) for indice, valor in datos["filas"][0]["horas"].items()]
        self.assertRedirects(self.client.post(vista_grupo, self.datos_carga(vista_grupo, horas, datos["subgrupos"])),
                             reverse("carga_asignatura", args=[destino.pk]))
        clase = MatriculaEnClase.objects.get(asignatura=destino, codigo="1").clase
        self.assertEqual((clase.aula, clase.subgrupos, clase.horas.count()), ("", 2, 3))

        bloque = self.client.get(vista_grupo).context["bloque"]
        borrado = self.datos_grupo(bloque, [(docente, 0, 35)])
        borrado["profesorado-0-DELETE"] = "on"
        self.assertRedirects(self.client.post(vista_grupo, borrado), reverse("carga_asignatura", args=[destino.pk]))
        clase.refresh_from_db()
        self.assertEqual(clase.subgrupos, 0)
        self.assertFalse(clase.horas.exists())
        self.assertEqual(origen.horas.count(), 3)
        self.assertEqual(self.client.get(reverse("importar_grupo_docente", args=[ajena.pk]), parametros).status_code, 404)
        Tribunal.objects.filter(ficha_asignatura=materia).delete()
        self.assertEqual(self.client.get(ruta, parametros).status_code, 404)
        Curso.objects.filter(pk=actual.pk).update(fase_id=FaseCurso.SOLO_LECTURA)
        self.assertNotContains(self.client.get(vista_grupo), "data-borrar-grupo")
        self.assertEqual(self.client.get(ruta, parametros).status_code, 403)

    def test_selector_de_docencia_muestra_cursos_y_grupos_aun_sin_horas_guardadas(self):
        primera, segunda, *_ = self.preparar_asignaturas_autorizaciones()
        anterior = Curso.objects.create(inicio=2025, fase_id=FaseCurso.SOLO_LECTURA)
        plan = Titulacion.objects.create(curso=anterior, codigo="10AG", nombre="Grado anterior")
        materia = Asignatura.objects.create(titulacion=plan, codigo="MAT", nombre="Materia anterior",
                                            imparticion={"2S": [{"codigo_grupo": "G1"}, {"codigo_grupo": "G2"}]})
        ajena = Asignatura.objects.create(titulacion=plan, codigo="AJ", nombre="Materia ajena")
        coordinador = DocenteCurso.objects.create(curso=anterior, persona=self.docente, tipo=DocenteCurso.Tipo.INTERNO)
        Tribunal.objects.create(curso=anterior, ficha_asignatura=materia, coordinador=coordinador)
        clase_vacia = GrupoClase.objects.create(curso=anterior, periodo="2S")
        MatriculaEnClase.objects.create(clase=clase_vacia, asignatura=materia, periodo="2S", codigo="G2")

        self.client.force_login(self.docente)
        ruta = reverse("importar_grupo_docente", args=[primera.pk])
        parametros = {"periodo": "1S", "codigo": "1"}
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[2026, "2026/2027"], [2025, "2025/2026"]])
        actual = {**parametros, "curso": 2026, "titulacion": primera.titulacion_id}
        self.assertIn([segunda.pk, "PR2 · PR2"], self.client.get(ruta, actual).json()["opciones"])
        parametros["curso"] = anterior.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[plan.pk, "Grado anterior · 10AG"]])
        parametros["titulacion"] = plan.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [[materia.pk, "Materia anterior · MAT"]])
        self.assertEqual(self.client.get(ruta, {**parametros, "asignatura": ajena.pk}).status_code, 404)
        parametros["asignatura"] = materia.pk
        self.assertEqual(self.client.get(ruta, parametros).json()["opciones"], [
            ["matricula:2S:G1", "Grupo G1 · 2S · 2025/2026 · Sin horas guardadas", False],
            [str(clase_vacia.pk), "Grupo G2 · 2S · 2025/2026 · Sin horas guardadas", False],
        ])
        for clave in ("matricula:2S:G1", str(clase_vacia.pk)):
            respuesta = self.client.get(ruta, {**parametros, "grupo": clave})
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn("no tiene horas guardadas", respuesta.json()["error"])
        Curso.objects.filter(pk=anterior.pk).update(fase_id=FaseCurso.EDICION_INICIAL)
        self.assertEqual(self.client.get(ruta, parametros).status_code, 403)

    def test_importar_reportes_detenidos_por_plan_y_asignatura(self):
        primera, segunda, anual, *_ = self.preparar_asignaturas_autorizaciones()
        anterior = Curso.objects.create(inicio=2025)
        plan = Titulacion.objects.create(curso=anterior, codigo=primera.titulacion.codigo, nombre="Grado")
        otro = Titulacion.objects.create(curso=anterior, codigo="OTRO", nombre="Otro")
        for titulo, codigo in ((plan, primera.codigo), (otro, segunda.codigo), (plan, "Sin destino")):
            Asignatura.objects.create(titulacion=titulo, codigo=codigo, nombre=codigo, reporte_docencia_habilitado=False)
        anual.reporte_docencia_habilitado = False
        anual.save()
        clase = GrupoClase.objects.create(curso_id=2026, periodo="1S")
        MatriculaEnClase.objects.create(clase=clase, asignatura=primera, periodo="1S", codigo="1")
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        hora = HorasDeClase.objects.create(clase=clase, docente=docente, horas=30)
        ruta = reverse("importar_reportes") + "?semestre=2S"
        volver = reverse("carga_docente") + "?semestre=2S"
        datos = {"anterior": 2025, "destino": 2026}
        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(volver), "Importar reportes detenidos")
        self.assertEqual(self.client.post(ruta, datos).status_code, 403)
        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(volver), ruta)
        self.assertEqual(self.client.post(ruta, dict(datos, destino=2025)).status_code, 403)
        vista = self.client.post(ruta, datos)
        self.assertEqual(vista.context["cambios"], [primera])
        primera.refresh_from_db()
        self.assertTrue(primera.reporte_docencia_habilitado)
        primera.nombre = "Nombre revisado"
        primera.save()
        revisar = self.client.post(ruta, dict(datos, revision=vista.context["revision"]))
        self.assertContains(revisar, "Han cambiado los datos")
        self.assertRedirects(self.client.post(ruta, dict(datos, revision=revisar.context["revision"])), volver)
        primera.refresh_from_db()
        segunda.refresh_from_db()
        anual.refresh_from_db()
        hora.refresh_from_db()
        self.assertEqual(hora.horas, 30)
        self.assertFalse(primera.reporte_docencia_habilitado)
        self.assertTrue(segunda.reporte_docencia_habilitado)
        self.assertFalse(anual.reporte_docencia_habilitado)
        self.assertContains(self.client.post(ruta, datos, follow=True), "No hay reportes nuevos")
        self.assertEqual(Auditoria.objects.filter(accion="cambiar_reporte_docencia", detalle__origen=str(anterior)).count(), 1)
        Curso.objects.filter(pk=2026).update(fase_id=FaseCurso.SOLO_LECTURA)
        self.assertNotContains(self.client.get(volver), "Importar reportes detenidos")
        self.assertEqual(self.client.post(ruta, datos).status_code, 403)

    def test_deshabilitar_reporte_conserva_horas_y_cierra_su_edicion_y_exportacion(self):
        primera, *_ = self.preparar_asignaturas_autorizaciones()
        curso = primera.titulacion.curso
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        clase = GrupoClase.objects.create(curso=curso, periodo="1S")
        MatriculaEnClase.objects.create(clase=clase, asignatura=primera, periodo="1S", codigo="1")
        hora = HorasDeClase.objects.create(clase=clase, docente=docente, horas=30)
        ficha = reverse("carga_asignatura", args=[primera.pk])
        grupo = reverse("carga_grupo", args=[primera.pk, "1S", "1"])
        ruta = reverse("cambiar_reporte_docencia", args=[primera.pk])
        listado = reverse("carga_docente") + "?semestre=1S"

        self.client.force_login(self.docente)
        datos = self.datos_carga(grupo, [(docente, 0, 40)])
        self.assertContains(self.client.get(grupo), "Dividir alguna sesión en subgrupos más pequeños")
        self.assertEqual(self.client.post(ruta, {"habilitar": "0"}).status_code, 403)

        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(listado), f'data-detalle-fila="Coordinador: {docente} · {self.docente.email}"')
        self.assertContains(self.client.get(ficha), "Deshabilitar reporte de docencia")
        self.assertRedirects(self.client.post(f"{ruta}?semestre=1S", {"habilitar": "0"}), listado)
        primera.refresh_from_db()
        self.assertFalse(primera.reporte_docencia_habilitado)
        self.assertContains(self.client.get(ficha), "Habilitar reporte de docencia")
        self.assertNotContains(self.client.get(ficha), "data-horas-clase")
        self.assertContains(self.client.get(listado + "&estado=reporte_deshabilitado"), primera.nombre)
        self.assertNotContains(self.client.get(listado + "&estado=menos_de_8"), primera.nombre)
        self.assertNotContains(self.client.get(reverse("informe_docencia")), primera.nombre)
        self.assertTrue(Auditoria.objects.filter(accion="cambiar_reporte_docencia", detalle__habilitado=False).exists())
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(grupo, datos).status_code, 403)
        self.assertEqual(self.client.get(reverse("importar_grupo_docente", args=[primera.pk]),
                                         {"periodo": "1S", "codigo": "2"}).status_code, 403)
        hora.refresh_from_db()
        self.assertEqual(hora.horas, 30)
        self.client.force_login(self.ptgas)
        Curso.objects.filter(pk=curso.pk).update(fase_id=FaseCurso.SOLO_LECTURA)
        self.assertEqual(self.client.post(ruta, {"habilitar": "1"}).status_code, 403)
        Curso.objects.filter(pk=curso.pk).update(fase_id="carga-docente")
        self.assertRedirects(self.client.post(ruta, {"habilitar": "1", "origen": "ficha"}), ficha)
        self.assertContains(self.client.get(ficha), "data-horas-clase", count=2)

    def test_excel_tribunales_designa_vigentes_y_resalta_cambios_interanuales(self):
        curso = Curso.objects.get(pk=2026)
        Curso.objects.filter(pk=curso.pk).update(fase_id="definicion-coordinadores")
        anterior = Curso.objects.create(inicio=2025)
        plan = Titulacion.objects.create(curso=curso, codigo="09AW", nombre="Máster de prueba")
        plan_anterior = Titulacion.objects.create(curso=anterior, codigo=plan.codigo, nombre=plan.nombre)
        datos = {"codigo": "001", "nombre": "Análisis de prueba", "curso_plan": "2",
                 "imparticion": {"1S": [], "2S": []}, "idiomas": "Español", "ects": "7.5"}
        ficha = Asignatura.objects.create(titulacion=plan, **datos)
        ficha_anterior = Asignatura.objects.create(titulacion=plan_anterior, **datos)
        Asignatura.objects.create(titulacion=plan, codigo="002", nombre="=1+1")
        otro_plan = Titulacion.objects.create(curso=curso, codigo="10ZZ", nombre="Grado de prueba")
        Asignatura.objects.create(titulacion=otro_plan, codigo="003", nombre="Zoología")
        anterior_docente = DocenteCurso.objects.create(curso=anterior, persona=self.docente, tipo=DocenteCurso.Tipo.INTERNO)
        anterior_externo = DocenteCurso.objects.create(curso=anterior, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Vocal anterior")
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        actual = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Vocal vigente")
        Tribunal.objects.create(curso=anterior, codigo=ficha.codigo, titulacion=plan.codigo,
                                ficha_asignatura=ficha_anterior, coordinador=anterior_docente, vocal=anterior_externo)
        tribunal = Tribunal.objects.create(curso=curso, codigo=ficha.codigo, titulacion=plan.codigo,
                                           ficha_asignatura=ficha, coordinador=docente, vocal=actual)
        CambioTribunal.objects.create(tribunal=tribunal, autor=self.docente,
                                      cambios={"vocal": {"nuevo": {"nombre": "Vocal propuesto"}}})
        ruta = reverse("exportar_tribunales")
        self.client.force_login(self.director)
        self.assertContains(self.client.get(reverse("tribunales")), f'href="{ruta}"')
        descarga = self.client.get(ruta)
        self.assertEqual(descarga.status_code, 200)
        self.assertIn("coordinadores-tribunales-2026-2027.xlsx", descarga["Content-Disposition"])
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with ZipFile(io.BytesIO(b"".join(descarga.streaming_content))) as archivo:
            libro = ElementTree.fromstring(archivo.read("xl/workbook.xml"))
            self.assertEqual([h.get("name") for h in libro.findall("x:sheets/x:sheet", ns)], ["Coordinadores y Tribunales"])
            hoja = ElementTree.fromstring(archivo.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(hoja.find("x:autoFilter", ns).get("ref"), "A1:M4")
            self.assertEqual(hoja.findall(".//x:f", ns), [])
            cadenas = [s.find("x:t", ns).text for s in ElementTree.fromstring(archivo.read("xl/sharedStrings.xml"))]
            cabecera = {celda.get("r"): cadenas[int(celda.find("x:v", ns).text)]
                        for celda in hoja.findall("x:sheetData/x:row[@r='1']/x:c", ns)}
            self.assertEqual((cabecera["A1"], cabecera["C1"]), ("C.T.", "C.A."))
            anchos = {i: float(columna.get("width")) for columna in hoja.findall("x:cols/x:col", ns)
                      for i in range(int(columna.get("min")), int(columna.get("max")) + 1)}
            self.assertLess(anchos[1], 12)
            self.assertLess(anchos[3], 12)
            self.assertIn("Coordinador/Presidente", cadenas)
            self.assertNotIn("Vocal anterior", cadenas)
            self.assertNotIn("Vocal propuesto", cadenas)
            self.assertIn("=1+1", cadenas)
            filas = [{c.get("r").rstrip("0123456789"): c for c in fila}
                     for fila in hoja.findall("x:sheetData/x:row", ns)[1:]]
            self.assertEqual([cadenas[int(fila["C"].find("x:v", ns).text)] for fila in filas], ["003", "002", "001"])
            otro_grado, mismo_master, celdas = filas
            valores = {columna: cadenas[int(celda.find("x:v", ns).text)]
                       for columna, celda in celdas.items() if celda.get("t") == "s"}
            self.assertEqual(valores, {"A": "09AW", "B": "Máster de prueba", "C": "001", "D": "Análisis de prueba",
                                       "E": "1S, 2S", "F": "Español", "H": "2", "I": "2026/2027",
                                       "J": self.docente.get_full_name(), "L": "Vocal vigente"})
            self.assertEqual(float(celdas["G"].find("x:v", ns).text), 7.5)
            estilo = celdas["L"].get("s")
            self.assertTrue(estilo)
            self.assertEqual(celdas["D"].get("s"), estilo)
            self.assertNotEqual(celdas["J"].get("s"), estilo)
            estilos = ElementTree.fromstring(archivo.read("xl/styles.xml"))
            naranja = color_fondo_excel(estilos, estilo, ns)
            color_master = color_fondo_excel(estilos, celdas["B"].get("s"), ns)
            self.assertEqual(naranja, "FFFFECD7")
            self.assertEqual(color_master, color_fondo_excel(estilos, mismo_master["B"].get("s"), ns))
            self.assertNotEqual(color_master, color_fondo_excel(estilos, otro_grado["B"].get("s"), ns))
        self.client.force_login(self.docente)
        descarga = self.client.get(ruta)
        with ZipFile(io.BytesIO(b"".join(descarga.streaming_content))) as archivo:
            self.assertNotIn(b"=1+1", archivo.read("xl/sharedStrings.xml"))
            hoja = ElementTree.fromstring(archivo.read("xl/worksheets/sheet1.xml"))
            celda = hoja.find(".//x:c[@r='B2']", ns)
            estilos = ElementTree.fromstring(archivo.read("xl/styles.xml"))
            self.assertEqual(color_master, color_fondo_excel(estilos, celda.get("s"), ns))
        Curso.objects.filter(pk=curso.pk).update(fase_id="edicion-asignaturas")
        self.assertEqual(self.client.get(ruta).status_code, 403)

    def datos_carga(self, enlace, filas, subgrupos=0):
        respuesta = self.client.get(enlace)
        return self.datos_grupo(respuesta.context["bloque"], filas, subgrupos)

    def datos_grupo(self, grupo, filas, subgrupos=0):
        form, profesorado = grupo["form"], grupo["profesorado"]
        prefijo = profesorado.prefix
        por_docente = {}
        for docente, subgrupo, horas in filas:
            por_docente.setdefault(docente.pk, {})[subgrupo] = horas
        datos = {form["version"].html_name: form.initial["version"], form["subgrupos"].html_name: subgrupos,
                 f"{prefijo}-TOTAL_FORMS": len(por_docente),
                 f"{prefijo}-INITIAL_FORMS": profesorado.initial_form_count()}
        if subgrupos:
            datos[form["desdoblar"].html_name] = "on"
        for indice, (docente, horas) in enumerate(por_docente.items()):
            datos[f"{prefijo}-{indice}-docente"] = docente
            datos.update({f"{prefijo}-{indice}-horas_{subgrupo}": valor for subgrupo, valor in horas.items()})
        return datos

    def test_carga_compartida_reparte_y_valida_desdobles_y_colaboraciones(self):
        primero, _, _, _, _ = self.preparar_asignaturas_autorizaciones()
        curso = primero.titulacion.curso
        otro_plan = Titulacion.objects.create(curso=curso, codigo="10CG", nombre="Otro grado")
        otra = Asignatura.objects.create(titulacion=otro_plan, codigo="UNION", nombre="Segunda asignatura", ects=5,
                                         imparticion={"1S": [{"codigo_grupo": "T"}]})
        secretaria = DocenteCurso.objects.get(curso=curso, persona=self.secretaria)
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        colabora = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.PRE, nombre="Investigadora")
        Tribunal.objects.create(curso=curso, codigo=otra.codigo, titulacion=otro_plan.codigo, ficha_asignatura=otra,
                                coordinador=secretaria)
        autorizacion = SolicitudDocente.objects.create(asignatura=primero, beneficiario=colabora, autor=self.docente, horas=19)
        SolicitudDocente.objects.create(asignatura=otra, beneficiario=colabora, autor=self.secretaria, horas=10)

        agrupaciones = reverse("agrupaciones_docentes")
        datos_union = {
            "accion": "union", "clases": [f"{primero.pk}:1S:1", f"{primero.pk}:1S:2", f"{otra.pk}:1S:T"],
        }
        self.client.force_login(self.docente)
        self.assertContains(self.client.post(agrupaciones, datos_union), "Selecciona grupos disponibles")
        self.client.force_login(self.director)
        self.assertContains(self.client.post(agrupaciones, datos_union), "Las asignaturas deben tener la misma persona coordinadora.")
        self.assertFalse(MatriculaEnClase.objects.exists())
        self.assertContains(self.client.get(agrupaciones, {"profesor": self.secretaria.last_name}),
                            "Segunda asignatura")
        enfoque = self.client.get(agrupaciones, {"asignatura": otra.pk})
        self.assertContains(enfoque, "Quitar selección")
        self.assertNotContains(enfoque, 'name="profesor"')
        filas_visibles = {fila.clave for fila, _, visible, _, _ in enfoque.context["tabla"] if visible}
        self.assertIn(f"{otra.pk}:1S:T", filas_visibles)
        self.assertNotIn(f"{primero.pk}:1S:1", filas_visibles)
        Tribunal.objects.filter(ficha_asignatura=otra).update(coordinador=docente)
        self.client.force_login(self.docente)
        self.assertRedirects(self.client.post(agrupaciones, datos_union), agrupaciones)
        aula = MatriculaEnClase.objects.get(asignatura=otra).clase
        self.assertEqual(aula.nombre_union, f"{primero.nombre} union-01")
        self.assertEqual(aula.matriculas.count(), 3)
        pagina = self.client.get(agrupaciones)
        self.assertContains(pagina, 'aria-current="page">Aulas y fusiones de grupos')
        self.assertContains(pagina, 'class="matricula-unida"', count=3)
        self.assertNotContains(pagina, f'name="aula-{primero.pk}:1S:1"')
        clave = f"clase-{aula.pk}"
        self.assertRedirects(self.client.post(agrupaciones, {"guardar_aula": clave, f"aula-{clave}": "A10"}), agrupaciones)
        aula.refresh_from_db()
        self.assertEqual(aula.aula, "A10")
        ruta = reverse("carga_grupo", args=[primero.pk, "1S", "1"])
        otra_ruta = reverse("carga_grupo", args=[otra.pk, "1S", "T"])
        filas = [(docente, 0, 45), (colabora, 1, 15), (colabora, 2, 15)]
        datos = self.datos_carga(ruta, filas, subgrupos=2)
        self.assertContains(self.client.post(ruta, datos), "supera las 19.00 h registradas")
        self.assertFalse(HorasDeClase.objects.exists())
        SolicitudDocente.objects.filter(pk=autorizacion.pk).update(horas=20)
        exceso = {**datos, "profesorado-0-horas_0": 46}
        self.assertContains(self.client.post(ruta, exceso), "supera el máximo de 12 h/ECTS")
        self.assertFalse(HorasDeClase.objects.exists())
        self.assertRedirects(self.client.post(ruta, datos), reverse("carga_asignatura", args=[primero.pk]))
        self.assertEqual(self.client.get(ruta).context["total"], 60)

        self.client.force_login(self.secretaria)
        self.client.post(reverse("modo_profesor"), {"activar": "1"})
        self.assertEqual(self.client.get(otra_ruta).status_code, 404)
        self.client.force_login(self.docente)
        vista = self.client.get(otra_ruta)
        self.assertContains(vista, "Investigadora")
        self.assertEqual(vista.context["horas_por_ects"], 12)
        lista = self.client.get(reverse("carga_asignatura", args=[otra.pk]))
        self.assertEqual(lista.context["total"], 25)
        self.assertContains(lista, "40 %")
        datos = self.datos_carga(otra_ruta, [(docente, 0, 42), *filas[1:]], subgrupos=2)
        self.assertRedirects(self.client.post(otra_ruta, datos), reverse("carga_asignatura", args=[otra.pk]))
        self.assertEqual(self.client.get(ruta).context["comunes"], 42)

        archivo, = crear_copias([Alcance(cursos=(2026,))])
        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("copias"))
        recuperada = MatriculaEnClase.objects.get(asignatura__codigo=otra.codigo).clase
        self.assertEqual(recuperada.matriculas.count(), 3)
        self.assertEqual(recuperada.horas.get(subgrupo=0).horas, 42)
        self.assertEqual(recuperada.nombre_union, aula.nombre_union)
        self.assertEqual(recuperada.curso.ultima_union, 1)
        deshacer = {"deshacer": f"clase-{recuperada.pk}"}
        confirmacion = self.client.post(agrupaciones, deshacer)
        self.assertContains(confirmacion, "La docencia de cada grupo volverá a computarse por separado.")
        self.assertContains(confirmacion, "Las horas y los desdobles del grupo compartido se copiarán completos")
        self.assertEqual(recuperada.horas.count(), 3)
        datos_confirmados = {**dict(confirmacion.context["datos"]), "confirmar": "1"}
        recuperada.horas.filter(subgrupo=0).update(horas=40)
        self.assertRedirects(self.client.post(agrupaciones, datos_confirmados), agrupaciones)
        self.assertEqual(recuperada.matriculas.count(), 3)
        confirmacion = self.client.post(agrupaciones, deshacer)
        datos_confirmados = {**dict(confirmacion.context["datos"]), "confirmar": "1"}
        rechazada = self.client.post(agrupaciones, datos_confirmados)
        self.assertContains(rechazada, "La unión sigue vigente")
        self.assertContains(rechazada, "registradas en su colaboración o venia")
        self.assertEqual(recuperada.matriculas.count(), 3)
        self.assertEqual(recuperada.horas.count(), 3)
        interno = recuperada.horas.get(subgrupo=0).docente
        recuperada.horas.exclude(subgrupo=0).update(docente=interno)
        confirmacion = self.client.post(agrupaciones, deshacer)
        datos_confirmados = {**dict(confirmacion.context["datos"]), "confirmar": "1"}
        self.assertRedirects(self.client.post(agrupaciones, datos_confirmados), agrupaciones)
        clases = MatriculaEnClase.objects.select_related("clase")
        self.assertEqual(clases.values("clase_id").distinct().count(), 3)
        for matricula in clases:
            clase = matricula.clase
            self.assertEqual((clase.subgrupos, clase.horas_subgrupo), (2, 15))
            self.assertEqual(list(clase.horas.order_by("subgrupo").values_list("docente_id", "subgrupo", "horas")),
                             [(interno.pk, 0, 40), (interno.pk, 1, 15), (interno.pk, 2, 15)])

    def test_fusion_en_semana_quince_admite_tres_clases_incluida_una_union(self):
        ficha, _, _, _, extra = self.preparar_asignaturas_autorizaciones()
        curso = ficha.titulacion.curso
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        Tribunal.objects.create(curso=curso, ficha_asignatura=extra, codigo=extra.codigo,
                                titulacion=extra.titulacion.codigo, coordinador=docente)
        self.client.force_login(self.docente)
        aulas = reverse("agrupaciones_docentes")
        fusiones = reverse("fusionar_clases")
        self.assertRedirects(self.client.post(aulas, {
            "accion": "union", "clases": [f"{extra.pk}:1S:1", f"{extra.pk}:1S:2"],
        }), aulas)
        union = MatriculaEnClase.objects.get(asignatura=extra, codigo="1").clase
        for clave, aula in ((f"{ficha.pk}:1S:1", "A11"), (f"{ficha.pk}:1S:2", "A22"), (f"clase-{union.pk}", "A33")):
            self.assertRedirects(self.client.post(aulas, {"guardar_aula": clave, f"aula-{clave}": aula}), aulas)
        origen_clase = MatriculaEnClase.objects.get(asignatura=ficha, codigo="1").clase
        destino_clase = MatriculaEnClase.objects.get(asignatura=ficha, codigo="2").clase
        datos_fusion = {
            "accion": "fusion", "clases": [f"clase-{c.pk}" for c in (origen_clase, destino_clase, union)],
            "destino": f"clase-{destino_clase.pk}", "semana": "15", "aula": "A44",
        }
        self.assertContains(self.client.get(fusiones), union.nombre_union)
        self.assertRedirects(self.client.post(fusiones, datos_fusion), fusiones)
        self.assertContains(self.client.post(fusiones, datos_fusion), "todavía no estén fusionados")
        self.assertEqual(set(FusionDeClase.objects.values_list("origen_id", "destino_id", "semana")),
                         {(origen_clase.pk, destino_clase.pk, 15), (union.pk, destino_clase.pk, 15)})
        origen = reverse("carga_grupo", args=[ficha.pk, "1S", "1"])
        destino = reverse("carga_grupo", args=[ficha.pk, "1S", "2"])
        tercer_grupo = reverse("carga_grupo", args=[extra.pk, "1S", "1"])
        volver = reverse("carga_asignatura", args=[ficha.pk])
        self.assertContains(self.client.post(origen, self.datos_carga(origen, [(docente, 0, 57)])), "14 semanas separadas")
        self.assertRedirects(self.client.post(origen, self.datos_carga(origen, [(docente, 0, 56)])), volver)
        self.assertRedirects(self.client.post(tercer_grupo, self.datos_carga(tercer_grupo, [(docente, 0, 56)])),
                             reverse("carga_asignatura", args=[extra.pk]))
        self.assertRedirects(self.client.post(destino, self.datos_carga(destino, [(docente, 0, 60)])), volver)
        self.assertEqual(self.client.get(origen).context["compartidas"], 4)
        self.assertEqual(self.client.get(tercer_grupo).context["total"], 60)
        self.assertEqual(self.client.get(volver).context["total"], 116)
        archivo, = crear_copias([Alcance(cursos=(curso.pk,))])
        datos_horas = self.datos_carga(destino, [(docente, 0, 59)])
        deshacer = {"deshacer": f"clase-{destino_clase.pk}"}
        confirmacion = self.client.post(fusiones, deshacer)
        self.assertContains(confirmacion, "Cada clase conservará sus horas y desdobles propios")
        self.assertContains(confirmacion, "tener horas pendientes desde la semana 15")
        datos_confirmados = {**dict(confirmacion.context["datos"]), "confirmar": "1"}
        self.assertEqual(HorasDeClase.objects.count(), 3)

        FaseCurso.objects.filter(pk="solo-lectura").update(administrar_docencia_s1=True, editar_docencia_s1=True)
        Curso.objects.filter(pk=curso.pk).update(fase_id="solo-lectura")
        for persona in (self.docente, self.director):
            self.client.force_login(persona)
            self.assertNotContains(self.client.get(aulas), "Guardar aula")
            self.assertNotContains(self.client.get(fusiones), "Deshacer fusión")
            self.assertEqual(self.client.post(aulas, {"guardar_aula": f"clase-{origen_clase.pk}"}).status_code, 403)
            self.assertEqual(self.client.post(aulas, {"accion": "union"}).status_code, 403)
            self.assertEqual(self.client.post(fusiones, datos_fusion).status_code, 403)
            self.assertEqual(self.client.post(fusiones, deshacer).status_code, 403)
            self.assertEqual(self.client.post(destino, datos_horas).status_code, 403)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(fusiones, datos_confirmados).status_code, 403)
        self.assertEqual(FusionDeClase.objects.count(), 2)
        self.assertEqual(HorasDeClase.objects.count(), 3)

        Curso.objects.filter(pk=curso.pk).update(fase_id="carga-docente")
        self.assertRedirects(self.client.post(fusiones, datos_confirmados), fusiones)
        self.assertFalse(FusionDeClase.objects.exists())
        self.assertEqual(set(HorasDeClase.objects.values_list("clase_id", "horas")),
                         {(origen_clase.pk, 56), (destino_clase.pk, 60), (union.pk, 56)})
        self.assertEqual(self.client.get(origen).context["total"], 56)
        self.assertEqual(self.client.get(destino).context["total"], 60)
        self.assertEqual(MatriculaEnClase.objects.filter(asignatura=extra, clase=union).count(), 2)

        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("copias"))
        recuperadas = FusionDeClase.objects.filter(destino__curso=curso)
        self.assertEqual(set(recuperadas.values_list("destino__centro_id", "centro_id")), {("ETSIINF", "ETSIINF")})
        self.assertEqual(set(recuperadas.values_list("origen__aula", "destino__aula", "semana", "aula")),
                         {("A11", "A22", 15, "A44"), ("A33", "A22", 15, "A44")})
        self.assertEqual(set(HorasDeClase.objects.filter(clase__curso=curso).values_list("clase__aula", "horas")),
                         {("A11", 56), ("A22", 60), ("A33", 56)})
        recuperada = recuperadas.get(origen__aula="A33").origen
        self.assertEqual(recuperada.nombre_union, union.nombre_union)
        self.assertEqual(recuperada.matriculas.count(), 2)
        self.assertEqual(Curso.objects.get(pk=curso.pk).ultima_union, 1)
        self.assertTrue(Auditoria.objects.filter(accion="guardar_aula_clase", detalle__clase_docente=recuperada.pk).exists())
        self.assertContains(self.client.get(fusiones), "Semana 15")

    def test_importar_responsables_por_titulacion_y_codigo(self):
        origen = Curso.objects.get(pk=2026)
        plan = Titulacion.objects.create(curso=origen, codigo="10II", acronimo="GII", nombre="Grado")
        previo = DocenteCurso.objects.get(curso=origen, persona=self.docente)
        for codigo in ("01", "02", "03", "04"):
            Asignatura.objects.create(titulacion=plan, codigo=codigo, nombre=codigo, coordinada=False,
                                      ects=6, responsabilidad=50, coordinador_prevision=previo)
        self.client.force_login(self.director)
        self.client.post(reverse("nuevo_curso"), {"inicio": 2027})
        self.importar_catalogo_anterior()
        destino = Curso.objects.get(pk=2027)
        titular = DocenteCurso.objects.get(curso=destino, persona=self.director)
        profesor = DocenteCurso.objects.get(curso=destino, persona=self.docente)
        fichas = Asignatura.objects.filter(titulacion__curso=destino)
        fichas.update(coordinador_prevision=titular)
        fichas.filter(codigo="02").update(responsabilidad=0)
        fichas.filter(codigo="03").update(coordinada=True, coordinador_prevision=None)
        otro = Titulacion.objects.create(curso=destino, codigo="OTRO", nombre="Otro grado")
        fichas.filter(codigo="04").update(titulacion=otro)
        ruta = reverse("importar_responsables")
        listado = reverse("no_coordinadas")
        pagina = self.client.get(listado, {"horas": "si"})
        self.assertContains(pagina, ruta + "?horas=si")
        self.assertContains(pagina, "Profesor responsable")
        self.assertNotContains(pagina, "Coordinador de la previsión")
        datos = {"origen": origen.pk, "destino": destino.pk, "confirmar": "on"}
        self.assertEqual(self.client.get(ruta).status_code, 200)
        for cambio in ({"confirmar": ""}, {"destino": origen.pk}, {"origen": destino.pk}):
            self.assertEqual(self.client.post(ruta, {**datos, **cambio}).status_code, 200)
        profesor.activo = False
        profesor.save()
        self.assertContains(self.client.post(ruta, datos), "No hay profesores responsables compatibles")
        self.assertEqual(fichas.get(codigo="01").coordinador_prevision, titular)
        profesor.activo = True
        profesor.save()
        self.assertRedirects(self.client.post(ruta + "?horas=si", datos), listado + "?horas=si")
        self.assertEqual(fichas.get(codigo="01").coordinador_prevision, profesor)
        self.assertEqual(fichas.get(codigo="02").coordinador_prevision, titular)
        self.assertIsNone(fichas.get(codigo="03").coordinador_prevision)
        self.assertEqual(fichas.get(codigo="04").coordinador_prevision, titular)
        self.assertEqual(plan.asignatura_set.get(codigo="01").coordinador_prevision, previo)
        self.assertFalse(Tribunal.objects.filter(curso=destino).exists())
        registro = Auditoria.objects.get(accion="importar_responsables")
        self.assertEqual((registro.detalle["total"], registro.detalle["omitidos"]), (1, 3))

    def test_permisos_importar_responsables(self):
        ruta = reverse("importar_responsables")
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.post(ruta).status_code, 403)
        self.client.force_login(self.director)
        for copiar, editar in ((True, False), (False, True)):
            FaseCurso.objects.filter(pk=FaseCurso.EDICION_INICIAL).update(
                copiar_tribunales=copiar, editar_tribunales=editar)
            self.assertNotContains(self.client.get(reverse("no_coordinadas")), ruta)
            self.assertEqual(self.client.get(ruta).status_code, 403)
            self.assertEqual(self.client.post(ruta).status_code, 403)

    def test_filtros_de_asignaturas_no_coordinadas(self):
        primera, segunda, tercera, *_ = self.preparar_asignaturas_autorizaciones()
        DepartamentoCatalogo.objects.create(codigo="D401", nombre="Departamento de prueba")
        for ficha, nombre, responsables, porcentaje in (
            (primera, "Análisis", "D400, D401", 50),
            (segunda, "Redes", "D401", 0),
            (tercera, "Sistemas", "D400", None),
        ):
            ficha.coordinada = False
            ficha.nombre = nombre
            ficha.departamento_responsable = responsables
            ficha.responsabilidad = porcentaje
            ficha.save()
        self.client.force_login(self.director)
        ruta = reverse("no_coordinadas")
        filtros = {"q": "analisis", "titulacion": "10II", "departamento": "D401", "horas": "si"}
        pagina = self.client.get(ruta, filtros)
        self.assertEqual(pagina.context["filas"], [primera])
        self.assertContains(pagina, 'title="Departamento de prueba"')
        self.assertContains(pagina, 'value="D401" selected')
        self.assertEqual(self.client.get(ruta, {"horas": "no"}).context["filas"], [segunda, tercera])
        self.assertEqual(self.client.get(ruta, {"departamento": "D400"}).context["filas"], [primera, tercera])
        for campo, valor in (("q", "redes"), ("departamento", "D40"), ("titulacion", "otra"), ("horas", "no")):
            self.assertEqual(self.client.get(ruta, {**filtros, campo: valor}).context["filas"], [])
        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(ruta), "D401")

    def test_prevision_interna_sin_tribunal_y_con_limite_departamental(self):
        from .restauracion import restaurar

        ficha = self.preparar_asignaturas_autorizaciones()[-1]
        curso = ficha.titulacion.curso
        ficha.coordinada = False
        ficha.departamento_responsable = "D400"
        ficha.responsabilidad = None
        ficha.save()
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Externo")
        ruta = reverse("no_coordinadas")
        carga = reverse("carga_asignatura", args=[ficha.pk])
        designar = {"ficha": ficha.pk, "coordinador": docente.pk}
        self.client.force_login(self.director)
        self.assertContains(self.client.get(ruta), "Reparto pendiente")
        self.assertEqual(self.client.post(ruta, designar).status_code, 403)
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(carga).status_code, 404)
        self.client.force_login(self.director)
        ficha.responsabilidad = 50
        ficha.save()
        self.assertEqual(self.client.post(ruta, {**designar, "coordinador": externo.pk}).status_code, 404)
        self.assertRedirects(self.client.post(ruta, designar), ruta)
        self.assertFalse(Tribunal.objects.filter(ficha_asignatura=ficha).exists())
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(ruta, designar).status_code, 403)
        self.assertContains(self.client.get(ruta), carga)
        inicio = self.client.get(reverse("inicio"))
        self.assertContains(inicio, ficha.nombre)
        self.assertContains(inicio, "Profesor responsable")
        self.assertEqual(self.client.get(reverse("autorizaciones_asignatura", args=[ficha.pk])).status_code, 403)
        aulas = reverse("agrupaciones_docentes")
        grupos = [f"{ficha.pk}:1S:{i}" for i in (1, 2)]
        self.assertContains(self.client.get(aulas), f'value="{grupos[0]}"')
        pagina = self.client.get(carga)
        self.assertNotContains(pagina, ">Externo</option>")
        uno, dos = pagina.context["grupos"]
        datos = self.datos_grupo(uno, [(docente, 0, 20)])
        self.assertContains(self.client.post(carga, {**datos, **self.datos_grupo(dos, [(docente, 0, 11)])}),
                            "supera las 30 h de previsión interna")
        self.assertFalse(ficha.matriculas_en_clase.exists())
        self.assertRedirects(self.client.post(carga, {**datos, **self.datos_grupo(dos, [(docente, 0, 10)])}), carga)
        self.assertContains(self.client.get(reverse("mi_ficha")), "30 h/curso")
        self.assertNotContains(self.client.get(reverse("informe_docencia")), ficha.nombre)
        claves = [f"clase-{m.clase_id}" for m in ficha.matriculas_en_clase.all()]
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "clases": claves, "semana": "7"}), aulas)
        self.assertTrue(FusionDeClase.objects.exists())
        archivo, = crear_copias([Alcance(cursos=(curso.pk,))])
        copia, documentos = leer_copia(archivo.parent.name, archivo.name)
        restaurar(copia, documentos, self.director)
        recuperada = Asignatura.objects.get(codigo=ficha.codigo, titulacion__curso=curso)
        self.assertEqual(recuperada.coordinador_prevision.persona, self.docente)

    def test_aula_sin_coordinacion_antes_y_despues_de_declarar_horas(self):
        ficha = self.preparar_asignaturas_autorizaciones()[-1]
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        aulas = reverse("agrupaciones_docentes")
        grupo = reverse("carga_grupo", args=[ficha.pk, "1S", "1"])
        ruta = reverse("carga_asignatura", args=[ficha.pk])
        self.client.force_login(self.director)
        self.assertContains(self.client.get(aulas), f'name="aula-{ficha.pk}:1S:1"')
        filas = [(docente, 0, 15)]
        self.assertRedirects(self.client.post(grupo, self.datos_carga(grupo, filas)), ruta)
        clase = MatriculaEnClase.objects.get(asignatura=ficha).clase
        hora = clase.horas.get()
        clave = f"clase-{clase.pk}"
        pagina = self.client.get(aulas, {"asignatura": ficha.pk})
        self.assertContains(pagina, f'name="aula-{clave}"')
        self.assertNotContains(pagina, f'name="clases" value="{clave}"')
        guardar = {"guardar_aula": clave, f"aula-{clave}": "A10", f"centro-{clave}": "ETSISI"}
        self.assertRedirects(self.client.post(aulas, guardar), aulas)
        pagina = self.client.get(ruta)
        self.assertNotContains(pagina, "Editar aula")
        self.assertContains(pagina, 'value="ETSISI" selected')
        datos = {}
        for bloque in pagina.context["grupos"]:
            primero = bloque["codigo"] == "1"
            datos.update(self.datos_grupo(bloque, filas if primero else []))
            form = bloque["form"]
            datos[form["aula"].html_name] = "A20" if primero else ""
            datos[form["centro"].html_name] = "ETSIT" if primero else "ETSIINF"
        self.assertRedirects(self.client.post(ruta, datos), ruta)
        clase.refresh_from_db()
        self.assertEqual((clase.aula, clase.centro_id), ("A20", "ETSIT"))
        self.assertEqual(clase.horas.get().pk, hora.pk)
        self.assertEqual(ficha.matriculas_en_clase.count(), 1)
        self.assertContains(self.client.get(grupo), 'value="A20"')
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(aulas, guardar).status_code, 403)

    def test_filtros_de_aula_y_escuela(self):
        ficha, *_ = self.preparar_asignaturas_autorizaciones()
        ruta = reverse("agrupaciones_docentes")
        clave = f"{ficha.pk}:1S:1"
        self.client.force_login(self.docente)
        self.assertRedirects(self.client.post(ruta, {"guardar_aula": clave, f"aula-{clave}": "Salón A12",
                                                    f"centro-{clave}": "ETSISI"}), ruta)
        clase = ficha.matriculas_en_clase.get().clase
        filtros = {"aula": "salon a1", "escuela": "ETSISI"}
        for actor in (self.docente, self.director):
            self.client.force_login(actor)
            pagina = self.client.get(ruta, filtros)
            self.assertContains(pagina, 'name="aula" value="salon a1"')
            self.assertContains(pagina, 'name="escuela"')
            self.assertEqual([f.clase for f, _, visible, _, _ in pagina.context["tabla"] if visible], [clase])
            self.assertFalse(self.client.get(ruta, {**filtros, "escuela": "ETSIINF"}).context["hay_visibles"])
            referencia = self.client.get(ruta, {"escuela": "ETSIINF"})
            self.assertTrue(any(visible and not f.clase for f, _, visible, _, _ in referencia.context["tabla"]))
            fuera = self.client.get(ruta, {"escuela": "no-referencia"})
            self.assertContains(fuera, 'value="no-referencia" selected>No ETSIINF</option>')
            self.assertEqual([f.clase for f, _, visible, _, _ in fuera.context["tabla"] if visible], [clase])
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"centro_referencia_id": "ETSISI"})
        fuera = self.client.get(ruta, {"escuela": "no-referencia"})
        self.assertContains(fuera, 'value="no-referencia" selected>No ETSISI</option>')
        self.assertFalse(fuera.context["hay_visibles"])
        filtrada = reverse("agrupaciones_docentes", query=filtros)
        clave = f"clase-{clase.pk}"
        self.assertRedirects(self.client.post(filtrada, {"guardar_aula": clave, f"aula-{clave}": "Salón A13"}), filtrada)

    def test_centro_de_imparticion_por_aula(self):
        ficha, *_ = self.preparar_asignaturas_autorizaciones()
        self.client.force_login(self.docente)
        aulas = reverse("agrupaciones_docentes")
        clave = f"{ficha.pk}:1S:1"
        self.assertContains(self.client.get(aulas), 'value="ETSIINF" data-referencia selected')
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"centro_referencia_id": "ETSIT"})
        self.assertContains(self.client.get(aulas), 'value="ETSIT" data-referencia selected')
        datos = {"guardar_aula": clave, f"aula-{clave}": "A10"}
        self.assertContains(self.client.post(aulas, {**datos, f"centro-{clave}": "OTRO"}), "Selecciona un centro")
        self.assertRedirects(self.client.post(aulas, {**datos, f"centro-{clave}": "ETSISI"}), aulas)
        clase = MatriculaEnClase.objects.get(asignatura=ficha, codigo="1").clase
        self.assertEqual((clase.aula, clase.centro_id), ("A10", "ETSISI"))
        self.assertContains(self.client.get(aulas), 'value="ETSISI" selected')

    def test_aulas_edita_aula_y_momento_de_la_fusion_sin_perder_horas(self):
        ficha, *_ = self.preparar_asignaturas_autorizaciones()
        docente = DocenteCurso.objects.get(curso=ficha.titulacion.curso, persona=self.docente)
        self.client.force_login(self.docente)
        aulas = reverse("agrupaciones_docentes")
        grupos = [f"{ficha.pk}:1S:1", f"{ficha.pk}:1S:2"]
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "clases": grupos, "inicio": "on"}), aulas)
        matricula = MatriculaEnClase.objects.get(asignatura=ficha, codigo="1")
        clase = matricula.clase
        clave = f"clase-{clase.pk}"
        self.assertContains(self.client.get(aulas), "Desde el inicio")
        self.assertRedirects(self.client.post(aulas, {"guardar_aula_comun": clave, f"aula-comun-{clave}": "COMÚN",
                                                     f"centro-comun-{clave}": "ETSISI"}), aulas)
        ruta = reverse("carga_grupo", args=[ficha.pk, "1S", "1"])
        self.assertRedirects(self.client.post(ruta, self.datos_carga(ruta, [(docente, 0, 10)])),
                             reverse("carga_asignatura", args=[ficha.pk]))
        editar = {"editar_agrupacion": clave, f"editar-{clase.pk}-semana": "7"}
        self.assertRedirects(self.client.post(aulas, editar), aulas)
        fusion = FusionDeClase.objects.get(destino=clase)
        self.assertEqual((fusion.semana, fusion.aula_final, fusion.centro_id), (7, "COMÚN", "ETSISI"))
        self.assertEqual(clase.horas.get().horas, 10)
        pagina = self.client.get(aulas)
        self.assertContains(pagina, "Semana 7")
        self.assertContains(pagina, 'class="integrante-fusion"', count=2)
        for grupo, aula in ((fusion.origen, "INICIAL-2"), (fusion.destino, "INICIAL-1")):
            inicial = f"clase-{grupo.pk}"
            self.assertRedirects(self.client.post(aulas, {"guardar_aula": inicial, f"aula-{inicial}": aula,
                                                          f"centro-{inicial}": "ETSISI"}), aulas)
        self.assertRedirects(self.client.post(aulas, {"guardar_aula_comun": clave, f"aula-comun-{clave}": "NUEVA",
                                                     f"centro-comun-{clave}": "ETSIT"}), aulas)
        for aula, escuela, esperado in [("NUEVA", "ETSIT", True), ("INICIAL-2", "ETSISI", True),
                                        ("NUEVA", "no-referencia", True), ("INICIAL-2", "ETSIT", False),
                                        ("NUEVA", "ETSISI", False)]:
            pagina = self.client.get(aulas, {"aula": aula, "escuela": escuela})
            self.assertEqual(pagina.context["hay_visibles"], esperado, (aula, escuela))
        self.assertRedirects(self.client.post(aulas, {**editar, f"editar-{clase.pk}-semana": "10"}), aulas)
        fusion.refresh_from_db()
        self.assertEqual((fusion.semana, fusion.aula_final, fusion.origen.aula, fusion.destino.aula),
                         (10, "NUEVA", "INICIAL-2", "INICIAL-1"))
        inicio = {**editar, f"editar-{clase.pk}-inicio": "on"}
        horas_origen = HorasDeClase.objects.create(clase=fusion.origen, docente=docente, horas=10)
        self.assertContains(self.client.post(aulas, inicio), "Hay varias declaraciones")
        self.assertTrue(FusionDeClase.objects.filter(pk=fusion.pk).exists())
        self.assertEqual(HorasDeClase.objects.count(), 2)
        horas_origen.delete()
        self.assertRedirects(self.client.post(aulas, inicio), aulas)
        self.assertFalse(FusionDeClase.objects.exists())
        clase.refresh_from_db()
        self.assertEqual(clase.centro_id, "ETSIT")
        self.assertEqual((clase.aula, clase.horas.get().horas, clase.matriculas.count()), ("NUEVA", 10, 2))
        Curso.objects.filter(pk=ficha.titulacion.curso_id).update(fase_id="solo-lectura")
        self.assertEqual(self.client.post(aulas, editar).status_code, 403)

    def test_apolo_reparte_dos_uniones_fusionadas_y_conserva_las_modalidades(self):
        primero, *_ = self.preparar_asignaturas_autorizaciones()
        curso = primero.titulacion.curso
        primero.imparticion["1S"].append({"codigo_grupo": "3"})
        primero.save(update_fields=["imparticion"])
        segundo = Asignatura.objects.create(titulacion=primero.titulacion, codigo="OTRA", nombre="Otra asignatura", ects=5,
                                           imparticion={"1S": [{"codigo_grupo": "4"}, {"codigo_grupo": "5"}]})
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        Tribunal.objects.create(curso=curso, codigo=segundo.codigo, titulacion=segundo.titulacion.codigo,
                                ficha_asignatura=segundo, coordinador=docente)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Docente externo")
        colaborador = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.PRE, nombre="Persona colaboradora")
        SolicitudDocente.objects.create(asignatura=segundo, beneficiario=colaborador, autor=self.docente, horas=8)
        self.client.force_login(self.docente)
        aulas = reverse("agrupaciones_docentes")
        marcas = [f"{primero.pk}:1S:{codigo}" for codigo in ("1", "2", "3")]
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "inicio": "on", "clases": marcas[:2]}), aulas)
        primera_union = MatriculaEnClase.objects.get(asignatura=primero, codigo="1").clase
        nombre_anterior = primera_union.nombre_union
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "inicio": "on",
                                                     "clases": [f"clase-{primera_union.pk}", marcas[2]]}), aulas)
        primera_union.refresh_from_db()
        self.assertNotEqual(primera_union.nombre_union, nombre_anterior)
        self.assertEqual(primera_union.matriculas.count(), 3)
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "inicio": "on",
                                                     "clases": [f"{segundo.pk}:1S:{codigo}" for codigo in ("4", "5")]}), aulas)
        segunda_union = MatriculaEnClase.objects.get(asignatura=segundo, codigo="4").clase
        self.assertRedirects(self.client.post(aulas, {"accion": "agrupar", "semana": "5",
                                                     "clases": [f"clase-{primera_union.pk}", f"clase-{segunda_union.pk}"]}), aulas)
        self.assertContains(self.client.get(aulas), 'class="matricula-unida matricula-anidada"', count=5)
        self.assertTrue(FusionDeClase.objects.filter(origen=segunda_union, destino=primera_union, semana=5).exists())
        ruta1 = reverse("carga_grupo", args=[primero.pk, "1S", "1"])
        ruta2 = reverse("carga_grupo", args=[segundo.pk, "1S", "4"])
        for ruta, ficha, horas in ((ruta1, primero, [(docente, 0, 35), (externo, 1, 6), (externo, 2, 6)]),
                                   (ruta2, segundo, [(docente, 0, 6), (colaborador, 1, 2), (colaborador, 2, 2)])):
            self.assertRedirects(self.client.post(ruta, self.datos_carga(ruta, horas, 2)),
                                 reverse("carga_asignatura", args=[ficha.pk]))
        informe = self.client.get(reverse("informe_docencia"))
        self.assertContains(informe, "horas repartidas por grupo de matrícula")
        self.assertContains(informe, "Persona colaboradora")
        self.assertContains(informe, "Pendiente de aprobación por el Departamento")
        descarga = self.client.get(reverse("exportar_docencia"), {"semestre": "1S"})
        self.assertTrue(descarga["Content-Disposition"].endswith('docencia-apolo-2026-2027.xlsx"'))
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        excel_tribunales = self.client.get(reverse("exportar_tribunales"))
        with ZipFile(io.BytesIO(b"".join(excel_tribunales.streaming_content))) as archivo:
            hoja = ElementTree.fromstring(archivo.read("xl/worksheets/sheet1.xml"))
            estilos = ElementTree.fromstring(archivo.read("xl/styles.xml"))
            pastel = color_fondo_excel(estilos, hoja.find(".//x:c[@r='B2']", ns).get("s"), ns)
        with ZipFile(io.BytesIO(b"".join(descarga.streaming_content))) as archivo:
            hoja = ElementTree.fromstring(archivo.read("xl/worksheets/sheet1.xml"))
            estilos = ElementTree.fromstring(archivo.read("xl/styles.xml"))
            cadenas = [s.find("x:t", ns).text for s in ElementTree.fromstring(archivo.read("xl/sharedStrings.xml"))]
            registros = {}
            bandas = defaultdict(set)
            formatos_horas = set()
            for fila in hoja.findall("x:sheetData/x:row", ns)[1:]:
                celdas = {}
                colores = {}
                for celda in fila:
                    valor = celda.find("x:v", ns)
                    columna = celda.get("r").rstrip("0123456789")
                    if valor is not None:
                        celdas[columna] = cadenas[int(valor.text)] if celda.get("t") == "s" else float(valor.text)
                    colores[columna] = color_fondo_excel(estilos, celda.get("s"), ns)
                    if columna in {"K", "L"}:
                        estilos_celda = estilos.find("x:cellXfs", ns)
                        formatos_horas.add(estilos_celda[int(celda.get("s"))].get("numFmtId"))
                self.assertEqual(colores.pop("C"), pastel)
                bandas[celdas["D"]].update(colores.values())
                if "H" in celdas:
                    registros[celdas["G"], celdas["H"]] = (celdas["K"], celdas["L"])
            self.assertEqual(bandas, {"ANU": {"FFFFFFFF"}, "IND": {"FFF2F2F2"},
                                     "OTRA": {"FFFFFFFF"}, "PR1": {"FFF2F2F2"}})
            formatos_esperados = {fmt.get("numFmtId") for fmt in estilos.findall("x:numFmts/x:numFmt", ns)
                                  if fmt.get("formatCode") == "0.00####"}
            self.assertEqual(formatos_horas, formatos_esperados)
            self.assertEqual(len(registros), 10)
            for codigo in ("1", "2", "3"):
                self.assertAlmostEqual(registros[codigo, self.docente.get_full_name()][0], 35 / 3)
                self.assertEqual(registros[codigo, "Docente externo"], (0, 4))
            for codigo in ("4", "5"):
                self.assertEqual(registros[codigo, self.docente.get_full_name()], (3, 0))
                self.assertEqual(registros[codigo, "Persona colaboradora"], (0, 2))
        Curso.objects.filter(pk=curso.pk).update(fase_id="edicion-asignaturas")
        self.assertEqual(self.client.get(reverse("exportar_docencia")).status_code, 403)

    def test_carga_compara_docencia_repartida_con_responsabilidades_por_departamento(self):
        primera, segunda, _, _, _ = self.preparar_asignaturas_autorizaciones()
        primera.responsabilidad = 60
        primera.departamentos_participantes = ["D450", "D520", "D540"]
        primera.responsabilidades_externas = {"D450": "25"}
        primera.save()
        segunda.imparticion = {"1S": segunda.imparticion["2S"]}
        segunda.save(update_fields=["imparticion"])
        curso = primera.titulacion.curso
        clase = GrupoClase.objects.create(curso=curso, periodo="1S")
        MatriculaEnClase.objects.create(clase=clase, asignatura=primera, periodo="1S", codigo="1")
        MatriculaEnClase.objects.create(clase=clase, asignatura=segunda, periodo="1S", codigo="1")
        interno = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        HorasDeClase.objects.create(clase=clase, docente=interno, horas=12)
        for nombre, departamento, horas in (("Externo A", "D450", 3), ("Externo B", "D450", 2),
                                            ("Externo C", "D520", 2), ("Externo D", None, 1)):
            externo = DocenteCurso.objects.create(curso=curso, nombre=nombre, departamento_upm_id=departamento,
                                                tipo=DocenteCurso.Tipo.EXTERNO)
            HorasDeClase.objects.create(clase=clase, docente=externo, horas=horas)
        self.client.force_login(self.docente)
        ruta = reverse("carga_asignatura", args=[primera.pk])
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, "Docentes externos · 40 %")
        self.assertEqual(respuesta.context["total"], 10)
        self.assertEqual({codigo: (declarado, asignado)
                          for codigo, _, declarado, asignado in respuesta.context["reparto_departamentos"]}, {
            "D470": (60, 60), "D450": (25, 25), "D520": (10, None), "D540": (0, None), None: (5, None),
        })
        primera.responsabilidades_externas["D540"] = "5"
        primera.save()
        respuesta = self.client.get(ruta)
        self.assertEqual({codigo: asignado for codigo, _, _, asignado in respuesta.context["reparto_departamentos"]}["D520"], 10)

    def test_administracion_filtra_docencia_por_ausencia_y_extremos_de_ects(self):
        baja, alta, _, _, sin_docencia = self.preparar_asignaturas_autorizaciones()
        curso = baja.titulacion.curso
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        for ficha, periodo, horas in ((baja, "1S", 30), (alta, "2S", 61)):
            clase = GrupoClase.objects.create(curso=curso, periodo=periodo)
            MatriculaEnClase.objects.create(clase=clase, asignatura=ficha, periodo=periodo, codigo="1")
            HorasDeClase.objects.create(clase=clase, docente=docente, horas=horas)
        ruta = reverse("carga_docente")
        self.client.force_login(self.director)
        self.assertContains(self.client.get(ruta), '<label>Horas/ECTS<select name="estado">')
        for filtro, esperada, excluida in (("mas_de_12", alta, baja), ("menos_de_8", baja, sin_docencia),
                                            ("sin_docencia", sin_docencia, alta)):
            respuesta = self.client.get(ruta, {"estado": filtro})
            presentes = {fila.ficha.pk for fila in respuesta.context["filas"]}
            self.assertIn(esperada.pk, presentes)
            if excluida:
                self.assertNotIn(excluida.pk, presentes)
        self.client.force_login(self.docente)
        respuesta = self.client.get(ruta, {"estado": "sin_docencia"})
        self.assertNotContains(respuesta, 'name="estado"')
        self.assertContains(respuesta, "Horas/ECTS por alumno")
        self.assertContains(respuesta, '<td class="aviso-carga">0 – 6 <small class="marca-cambio">'
                                       'Menos de 8 h/ECTS</small></td>', html=True)
        self.assertContains(respuesta, '<td class="aviso-carga">Sin horas declaradas</td>', html=True)
        self.assertContains(respuesta, '<small class="marca-cambio">Más de 12 h/ECTS</small>', html=True)
        self.assertNotContains(respuesta, "<td>Completa</td>", html=True)
        self.assertIn(alta.pk, {fila.ficha.pk for fila in respuesta.context["filas"]})
        clase = GrupoClase.objects.create(curso=curso, periodo="1S")
        MatriculaEnClase.objects.create(clase=clase, asignatura=baja, periodo="1S", codigo="2")
        HorasDeClase.objects.create(clase=clase, docente=docente, horas=30)
        self.assertContains(self.client.get(ruta), '<td class="aviso-carga">6 <small class="marca-cambio">'
                                                  'Menos de 8 h/ECTS</small></td>', html=True)
        HorasDeClase.objects.filter(clase__matriculas__asignatura=baja).update(horas=40)
        self.assertContains(self.client.get(ruta), "<td>8</td>", html=True)
        self.client.force_login(self.director)
        completadas = self.client.get(ruta, {"estado": "completadas"})
        self.assertEqual([fila.ficha.pk for fila in completadas.context["filas"]], [baja.pk])

    def test_fusion_permite_anuales_con_indeterminadas_y_rechaza_mezclar_semestres(self):
        primero, segundo, anual, indefinida, _ = self.preparar_asignaturas_autorizaciones()
        aulas = reverse("agrupaciones_docentes")
        fusiones = reverse("fusionar_clases")
        self.client.force_login(self.docente)
        claves = {}
        for ficha, periodo in ((primero, "1S"), (segundo, "2S"), (anual, "A"), (indefinida, "I")):
            clave = f"{ficha.pk}:{periodo}:1"
            self.assertRedirects(self.client.post(aulas, {"guardar_aula": clave, f"aula-{clave}": "A10"}), aulas)
            clase = MatriculaEnClase.objects.get(asignatura=ficha, codigo="1").clase
            claves[periodo] = f"clase-{clase.pk}"
        pagina = self.client.get(fusiones)
        periodos = {fila.clave: fila.periodo for fila, _, visible, _, _ in pagina.context["tabla"] if visible}
        self.assertEqual([periodos[claves[p]] for p in ("A", "I", "1S", "2S")], ["A", "I", "1S", "2S"])
        datos = {"accion": "fusion", "semana": 5, "aula": "A12"}
        for periodos_incompatibles in (("1S", "2S"), ("1S", "A")):
            primero_incompatible, segundo_incompatible = periodos_incompatibles
            respuesta = self.client.post(fusiones, {**datos, "destino": claves[primero_incompatible],
                                          "clases": [claves[p] for p in (primero_incompatible, segundo_incompatible)]})
            self.assertContains(respuesta, "Selecciona al menos dos grupos de periodos compatibles.")
            self.assertFalse(FusionDeClase.objects.exists())
        self.assertRedirects(self.client.post(fusiones, {**datos, "destino": claves["I"],
                             "clases": [claves["A"], claves["I"]]}), fusiones)
        fusion = FusionDeClase.objects.get()
        self.assertEqual((fusion.origen.periodo, fusion.destino.periodo, fusion.semana), ("A", "I", 5))

    def preparar_asignaturas_autorizaciones(self):
        Curso.objects.filter(pk=2026).update(fase_id="carga-docente")
        plan = Titulacion.objects.create(curso_id=2026, codigo="10II", nombre="Grado")
        coordinador = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        fichas = []
        for codigo, periodo in (("PR1", "1S"), ("PR2", "2S"), ("ANU", "A"), ("IND", "I"), ("AJN", "1S")):
            ficha = Asignatura.objects.create(titulacion=plan, codigo=codigo, nombre=codigo, ects=5, imparticion={
                periodo: [{"codigo_grupo": "1"}, {"codigo_grupo": "2"}, {"codigo_grupo": "P1S", "excluido": True}],
            })
            fichas.append(ficha)
            if codigo != "AJN":
                Tribunal.objects.create(curso_id=2026, codigo=codigo, titulacion=plan.codigo,
                                        ficha_asignatura=ficha, coordinador=coordinador)
        return fichas

    def test_colaboraciones_limites_por_persona_curso_y_asignatura(self):
        primera, segunda, anual, indefinida, ajena = self.preparar_asignaturas_autorizaciones()
        self.client.force_login(self.docente)

        def enviar(ficha, horas, tipo="pre", nombre="Lucía de Prueba"):
            return self.client.post(reverse("nueva_colaboracion"), {
                "asignatura": ficha.pk, "nombre": nombre, "tipo": tipo, "horas": horas,
            })

        self.assertTrue(enviar(ajena, "10").context["form"].has_error("asignatura", "invalid_choice"))
        self.assertContains(enviar(primera, "36.01"), "30%")
        self.assertEqual(enviar(primera, "36").status_code, 302)
        self.assertContains(enviar(segunda, "24.01", nombre="  LUCIA de Prueba "), "El máximo por curso es 60")
        self.assertEqual(enviar(segunda, "24").status_code, 302)
        self.assertContains(enviar(primera, "2"), "Ya existe una solicitud")
        self.assertContains(enviar(anual, "48.01", tipo="post"), "40%")
        self.assertEqual(enviar(anual, "48", tipo="post").status_code, 302)
        self.assertContains(enviar(indefinida, "32.01", tipo="post"), "El máximo por curso es 80")
        self.assertEqual(enviar(indefinida, "32", tipo="post").status_code, 302)
        Asignatura.objects.filter(pk=primera.pk).update(imparticion={"1S": []})
        incompleta = enviar(primera, "1", nombre="Otra persona")
        self.assertContains(incompleta, "La asignatura no tiene grupos incluidos en el cómputo.")
        self.assertEqual(enviar(primera, "150", tipo="venia").status_code, 302)
        self.assertEqual(SolicitudDocente.objects.count(), 5)

    def test_colaboraciones_acciones_segun_autor_y_aprobacion(self):
        primera, *_ = self.preparar_asignaturas_autorizaciones()
        listado = reverse("colaboraciones")
        tramitar = reverse("tramitar_colaboraciones")
        ficha = reverse("autorizaciones_asignatura", args=[primera.pk])
        self.client.force_login(self.docente)
        datos = {"nombre": "Persona propuesta", "tipo": "venia", "horas": "8", "asignatura": primera.pk}
        self.client.post(reverse("nueva_colaboracion"), datos)
        solicitud = SolicitudDocente.objects.get()
        detalle = reverse("editar_colaboracion", args=[primera.pk, solicitud.pk])
        papelera = f'name="borrar" value="{solicitud.pk}"'
        for actor, horas in ((self.director, 9), (self.docente, 10)):
            self.client.force_login(actor)
            for url in (listado, ficha):
                pagina = self.client.get(url)
                self.assertContains(pagina, papelera)
                self.assertContains(pagina, 'title="Editar solicitud"')
            self.assertRedirects(self.client.post(detalle, {**datos, "accion": "guardar", "horas": horas}), ficha)
            solicitud.refresh_from_db()
            self.assertEqual(solicitud.horas, horas)
            self.assertEqual(solicitud.autor, self.docente)
        self.assertNotContains(self.client.get(listado), "Denegar seleccionadas")
        confirmacion = dict(self.client.post(tramitar, {"borrar": solicitud.pk}).context["datos"])
        SolicitudDocente.objects.filter(pk=solicitud.pk).update(estado="departamento")
        self.assertEqual(self.client.post(tramitar, confirmacion).status_code, 403)
        self.assertNotContains(self.client.get(listado), papelera)
        for actor in (self.docente, self.director):
            self.client.force_login(actor)
            self.assertNotContains(self.client.get(listado), 'title="Editar solicitud"')
            self.assertNotContains(self.client.get(detalle), "Guardar solicitud")
            self.assertEqual(self.client.post(detalle, {**datos, "accion": "guardar"}).status_code, 403)
        self.assertContains(self.client.get(listado), papelera)
        self.assertContains(self.client.get(detalle), "Borrar solicitud")
        self.client.force_login(self.docente)
        self.client.post(reverse("nueva_colaboracion"), {**datos, "nombre": "Otra persona"})
        otra = SolicitudDocente.objects.exclude(pk=solicitud.pk).get()
        confirmacion = dict(self.client.post(tramitar, {"borrar": otra.pk}).context["datos"])
        self.assertRedirects(self.client.post(tramitar, confirmacion), listado + "#solicitudes-pendientes")
        self.assertEqual(SolicitudDocente.objects.get(), solicitud)

    def test_tablas_de_solicitudes_y_borrado_administrativo(self):
        primera, segunda, *_ = self.preparar_asignaturas_autorizaciones()
        listado = reverse("colaboraciones")
        tramitar = reverse("tramitar_colaboraciones")
        self.client.force_login(self.director)
        for ficha, nombre, tipo in ((primera, "María Ruiz", "pre"), (primera, "Ana López", "venia"),
                                    (segunda, "Luis Martín", "post"), (segunda, "Luis Ruiz", "venia")):
            self.assertRedirects(self.client.post(listado, {
                "nombre": nombre, "tipo": tipo, "asignatura": ficha.pk, "horas": "8",
            }), listado)
        maria, ana, luis, otro = SolicitudDocente.objects.order_by("pk")
        SolicitudDocente.objects.filter(pk=maria.pk).update(estado="departamento")
        SolicitudDocente.objects.filter(pk__in=[luis.pk, otro.pk]).update(estado="upm")
        filtros = {"q": primera.codigo, "interesado": "MARIA", "titulacion": "10II",
                   "aprobadas_q": segunda.codigo, "aprobadas_interesado": "martin", "aprobadas_semestre": "2S"}
        pagina = self.client.get(listado, filtros)
        self.assertNotContains(pagina, "Asignaturas y solicitudes")
        self.assertContains(pagina, 'name="borrar"', count=2)
        pendientes, aprobadas = pagina.context["tablas"]
        self.assertEqual(pendientes["filas"], [maria])
        self.assertEqual(aprobadas["filas"], [luis])
        self.assertContains(pagina, "Pendiente de aprobación por UPM")
        self.assertContains(pagina, "Aprobada por la UPM")
        otras = self.client.get(listado, {**filtros, "aprobadas_titulacion": "otra"}).context["tablas"]
        self.assertEqual(otras[0]["filas"], [maria])
        self.assertEqual(otras[1]["filas"], [])
        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(listado), 'name="borrar"')
        self.assertEqual(self.client.post(tramitar, {"borrar": luis.pk}).status_code, 403)
        self.client.force_login(self.director)
        for solicitud, tabla in ((maria, "pendientes"), (luis, "aprobadas")):
            url = tramitar + "?interesado=ruiz"
            confirmacion = self.client.post(url, {"borrar": solicitud.pk, "solicitudes": ana.pk})
            self.assertContains(confirmacion, "Borrar solicitud")
            self.assertContains(confirmacion, solicitud.beneficiario.nombre)
            self.assertTrue(SolicitudDocente.objects.filter(pk=solicitud.pk).exists())
            datos = dict(confirmacion.context["datos"])
            self.assertRedirects(self.client.post(url, datos), listado + "?interesado=ruiz#solicitudes-" + tabla)
            self.assertFalse(SolicitudDocente.objects.filter(pk=solicitud.pk).exists())
            self.assertTrue(Auditoria.objects.filter(accion="borrar_solicitud_docente",
                                                     detalle__solicitud=solicitud.pk).exists())
        self.assertEqual(set(SolicitudDocente.objects.all()), {ana, otro})
        datos = dict(self.client.post(tramitar, {"borrar": otro.pk}).context["datos"])
        SolicitudDocente.objects.filter(pk=otro.pk).update(horas=9)
        self.client.post(tramitar, datos)
        self.assertTrue(SolicitudDocente.objects.filter(pk=otro.pk).exists())
        FaseCurso.objects.filter(pk="carga-docente").update(administrar_autorizaciones_s2=False)
        self.assertNotContains(self.client.get(listado), f'name="borrar" value="{otro.pk}"')
        self.assertEqual(self.client.post(tramitar, {"borrar": otro.pk}).status_code, 302)
        self.assertTrue(SolicitudDocente.objects.filter(pk=otro.pk).exists())

    def test_colaboraciones_permisos_aprobaciones_y_backup(self):
        primera, segunda, anual, indefinida, ajena = self.preparar_asignaturas_autorizaciones()
        FaseCurso.objects.filter(pk="carga-docente").update(ver_autorizaciones_s1=False, editar_autorizaciones_s1=False)
        listado = reverse("colaboraciones")
        ficha = reverse("autorizaciones_asignatura", args=[anual.pk])
        datos = {"accion": "guardar", "nombre": "Persona beneficiaria", "tipo": "pre", "horas": "12"}
        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(listado), anual.nombre)
        self.assertNotContains(self.client.get(listado + "?semestre=2S"), indefinida.nombre)
        self.assertNotContains(self.client.get(listado), primera.nombre)
        self.assertNotContains(self.client.get(listado), ajena.nombre)
        self.assertEqual(self.client.post(reverse("autorizaciones_asignatura", args=[primera.pk]), datos).status_code, 403)
        self.assertRedirects(self.client.post(ficha, datos), ficha)
        self.assertContains(self.client.get(listado + "?semestre=2S"), anual.nombre)
        self.assertNotContains(self.client.get(listado + "?semestre=1S"), anual.nombre)
        solicitud = SolicitudDocente.objects.get()
        detalle = reverse("editar_colaboracion", args=[anual.pk, solicitud.pk])
        self.assertEqual(self.client.post(detalle, {"accion": "estado", "estado": "departamento"}).status_code, 403)
        self.assertContains(self.client.get(reverse("catalogo_docente")), "Autorizaciones pendientes de aprobación UPM")

        self.client.force_login(self.ptgas)
        self.assertNotContains(self.client.get(listado), ajena.nombre)
        lotes = reverse("tramitar_colaboraciones")
        volver = listado + "#solicitudes-pendientes"
        self.assertRedirects(self.client.post(lotes, {"solicitudes": solicitud.pk, "destino": "upm"}), volver)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "solicitada")
        for estado in ("departamento", "upm"):
            revision = self.client.post(lotes, {"solicitudes": solicitud.pk, "destino": estado})
            self.assertRedirects(self.client.post(lotes, {"confirmacion_lote": revision.context["revision_lote"]["firma"]}), volver)
            if estado == "departamento":
                self.assertContains(self.client.get(ficha), "Pendiente de aprobación por UPM")
        self.assertNotContains(self.client.get(reverse("catalogo_docente")), "Autorizaciones pendientes de aprobación UPM")
        archivo, = crear_copias([Alcance(cursos=(2026,))])

        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(detalle), "Borrar solicitud")
        self.assertEqual(self.client.post(detalle, {"accion": "borrar", "confirmar": "1"}).status_code, 403)
        self.assertEqual(self.client.post(detalle, {**datos, "horas": "13"}).status_code, 403)
        self.client.force_login(self.director)
        self.assertContains(self.client.get(detalle), "Borrar solicitud")
        self.assertEqual(self.client.post(detalle, datos).status_code, 403)
        self.assertEqual(self.client.post(detalle, {"accion": "estado", "estado": "departamento"}).status_code, 403)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "upm")
        self.assertContains(self.client.post(detalle, {"accion": "borrar"}), "Borrar solicitud")
        self.assertTrue(SolicitudDocente.objects.filter(pk=solicitud.pk).exists())
        self.assertRedirects(self.client.post(detalle, {"accion": "borrar", "confirmar": "1"}), ficha)
        self.assertFalse(SolicitudDocente.objects.exists())

        self.client.force_login(self.director)
        restaurar = reverse("restaurar_copia", args=[archivo.parent.name, archivo.name])
        token = self.client.get(restaurar).context["confirmacion"]
        self.assertRedirects(self.client.post(restaurar, {"confirmacion": token, "restaurar": "1"}), reverse("copias"))
        recuperada = SolicitudDocente.objects.get()
        self.assertEqual(recuperada.estado, "upm")
        self.assertTrue(recuperada.asignatura.imparticion["A"][2]["excluido"])
        self.assertEqual(recuperada.beneficiario.nombre, datos["nombre"])

    def test_colaboraciones_denegadas_se_conservan_y_permiten_otra_solicitud(self):
        primera, segunda, anual, _, _ = self.preparar_asignaturas_autorizaciones()
        alta = reverse("nueva_colaboracion")
        lotes = reverse("tramitar_colaboraciones")
        listado = reverse("colaboraciones")
        self.client.force_login(self.docente)
        datos = {"nombre": "Investigadora", "tipo": "pre", "horas": "36"}
        for ficha, nombre in ((primera, datos["nombre"]), (segunda, "Segunda persona"), (anual, "Fuera del lote")):
            self.assertEqual(self.client.post(alta, {**datos, "asignatura": ficha.pk, "nombre": nombre}).status_code, 302)
        vigentes = SolicitudDocente.objects.in_bulk(field_name="id")
        seleccion = [pk for pk, s in vigentes.items() if s.asignatura_id != anual.pk]
        self.assertEqual(self.client.post(lotes, {"solicitudes": seleccion, "destino": "denegada"}).status_code, 403)

        self.client.force_login(self.ptgas)
        vista = self.client.get(listado)
        self.assertContains(vista, "Añadir solicitud")
        self.assertContains(vista, "Denegar seleccionadas")
        self.assertContains(vista, ">Investigadora</a>")
        volver = listado + "#solicitudes-pendientes"
        self.assertRedirects(self.client.get(lotes), volver)
        revision = self.client.post(lotes, {"solicitudes": seleccion, "destino": "denegada"})
        self.assertContains(revision, "Añadir solicitud")
        self.assertEqual({s.pk for s in revision.context["revision_lote"]["solicitudes"]}, set(seleccion))
        self.assertEqual(SolicitudDocente.objects.filter(vigente=True).count(), 3)
        self.assertRedirects(self.client.post(lotes, {"confirmacion_lote": revision.context["revision_lote"]["firma"]}), volver)
        self.assertEqual(SolicitudDocente.objects.filter(estado="denegada", vigente__isnull=True).count(), 2)
        self.assertEqual(SolicitudDocente.objects.filter(asignatura=anual, estado="solicitada").count(), 1)
        self.assertNotContains(self.client.get(listado), primera.nombre)
        self.assertNotContains(self.client.get(listado), "Investigadora")

        self.client.force_login(self.docente)
        detalle = next(s for s in vigentes.values() if s.asignatura_id == primera.pk)
        self.assertEqual(self.client.get(reverse("editar_colaboracion", args=[primera.pk, detalle.pk])).status_code, 404)
        destino = reverse("autorizaciones_asignatura", args=[primera.pk])
        self.assertRedirects(self.client.post(alta, {**datos, "asignatura": primera.pk}), destino)
        self.assertEqual(SolicitudDocente.objects.filter(asignatura=primera, beneficiario=detalle.beneficiario).count(), 2)

        self.client.force_login(self.ptgas)
        seleccion = list(SolicitudDocente.objects.filter(vigente=True).values_list("pk", flat=True))
        revision = self.client.post(lotes, {"solicitudes": seleccion, "destino": "departamento"})
        self.assertRedirects(self.client.post(lotes, {"confirmacion_lote": revision.context["revision_lote"]["firma"]}), volver)
        self.assertEqual(SolicitudDocente.objects.filter(estado="departamento").count(), 2)
        archivo, = crear_copias([Alcance(cursos=(2026,))])
        _, documentos = leer_copia(archivo.parent.name, archivo.name)
        filas = documentos["cursos/2026-2027/colaboraciones-y-venias.json"]["solicitudes"]
        self.assertEqual(sorted(fila["estado"] for fila in filas), ["denegada"] * 2 + ["departamento"] * 2)

    def test_colaboraciones_consulta_general_y_alta_limitada_al_coordinador(self):
        primera, segunda, anual, indefinida, ajena = self.preparar_asignaturas_autorizaciones()
        alta = reverse("nueva_colaboracion")
        listado = reverse("colaboraciones")
        ficha_ajena = reverse("autorizaciones_asignatura", args=[ajena.pk])
        datos = {"nombre": "Investigadora", "tipo": "venia", "horas": "12"}
        self.client.force_login(self.ptgas)
        self.assertRedirects(self.client.post(listado, {**datos, "asignatura": ajena.pk}), listado)
        solicitud = SolicitudDocente.objects.get()
        detalle = reverse("editar_colaboracion", args=[ajena.pk, solicitud.pk])

        self.client.force_login(self.docente)
        vista = self.client.get(listado)
        self.assertContains(vista, ajena.nombre)
        self.assertNotContains(vista, primera.nombre)
        self.assertContains(vista, "Añadir solicitud")
        self.assertContains(self.client.get(ficha_ajena), "Pendiente de aprobación por el Departamento")
        self.assertContains(self.client.get(detalle), "Investigadora")
        self.assertNotContains(self.client.get(detalle), "Guardar solicitud")
        self.assertEqual(self.client.post(detalle, {"accion": "borrar", "confirmar": "1"}).status_code, 403)
        vista_alta = self.client.get(alta)
        self.assertContains(vista_alta, "Solo puedes solicitar colaboraciones o venias para las asignaturas que coordinas.")
        self.assertEqual({ficha.pk for ficha in vista_alta.context["form"].fields["asignatura"].queryset},
                         {primera.pk, segunda.pk, anual.pk, indefinida.pk})
        fuera = self.client.post(alta, {**datos, "asignatura": ajena.pk})
        self.assertTrue(fuera.context["form"].has_error("asignatura", "invalid_choice"))
        self.assertEqual(self.client.post(ficha_ajena, {**datos, "accion": "guardar"}).status_code, 403)
        self.assertEqual(SolicitudDocente.objects.count(), 1)

        FaseCurso.objects.filter(pk="carga-docente").update(editar_autorizaciones_s1=False, editar_autorizaciones_s2=False)
        self.assertContains(self.client.get(listado), ajena.nombre)
        self.assertNotContains(self.client.get(listado), "Añadir solicitud")
        self.assertEqual(self.client.get(alta).status_code, 403)

    def test_compara_puestos_y_filtra_tribunales_por_titulacion_asignatura_y_profesorado(self):
        anterior = Curso.objects.create(inicio=2025, fase_id=FaseCurso.DEFINICION_COORDINADORES)
        actual = Curso.objects.get(pk=2026)
        plan_anterior = Titulacion.objects.create(curso=anterior, codigo="10II", nombre="Grado")
        plan = Titulacion.objects.create(curso=actual, codigo=plan_anterior.codigo, nombre="Grado")
        otro_plan = Titulacion.objects.create(curso=actual, codigo="10XX", nombre="Otro grado")
        ficha_anterior = Asignatura.objects.create(titulacion=plan_anterior, codigo="001", nombre="Programación")
        ficha = Asignatura.objects.create(titulacion=plan, codigo=ficha_anterior.codigo, nombre="Programación")
        nueva = Asignatura.objects.create(titulacion=plan, codigo="003", nombre="Nueva")
        Asignatura.objects.create(titulacion=otro_plan, codigo="001", nombre="Programación en otro grado")
        interno = DocenteCurso.objects.get(curso=actual, persona=self.docente)
        interno_anterior = DocenteCurso.objects.create(
            curso=anterior, persona=self.docente, tipo=DocenteCurso.Tipo.INTERNO,
        )
        externo_anterior = DocenteCurso.objects.create(
            curso=anterior, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Luis Anterior",
        )
        externo = DocenteCurso.objects.create(curso=actual, tipo=DocenteCurso.Tipo.EXTERNO, nombre="María Ejemplo")
        Tribunal.objects.create(curso=anterior, ficha_asignatura=ficha_anterior, coordinador=interno_anterior,
                                vocal=externo_anterior)
        tribunal = Tribunal.objects.create(curso=actual, ficha_asignatura=ficha, coordinador=interno, vocal=externo)
        self.client.force_login(self.director)
        ruta = reverse("tribunales")
        vista = self.client.get(ruta, {"titulacion": plan.codigo, "asignatura": "programacion", "profesor": "maria ejemplo"})
        self.assertNotContains(vista, "Programación en otro grado")
        self.assertNotContains(vista, "Asignatura nueva")
        _, _, puestos, es_nueva, con_cambios = vista.context["tribunales"][0]
        self.assertFalse(es_nueva)
        self.assertTrue(con_cambios)
        self.assertEqual([puesto.etiqueta for puesto in puestos if puesto.cambiado], ["Vocal"])
        self.assertContains(self.client.get(reverse("editar_tribunal", args=[tribunal.pk])), "Luis Anterior")
        ficha_nueva = self.client.get(reverse("designar_tribunal", args=[nueva.pk]))
        self.assertTrue(all(p.cambiado and p.actual is None for p in ficha_nueva.context["puestos"]))
        self.assertContains(self.client.get(ruta), "Cambios · Asignatura nueva")

    def test_muestra_ultima_solicitud_por_puesto_y_aplica_en_bloque(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
        curso.save(update_fields=["fase"])
        titular = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        primero = Tribunal.objects.create(curso=curso, codigo="001", asignatura="Primera", coordinador=titular)
        segundo = Tribunal.objects.create(curso=curso, codigo="002", asignatura="Segunda", coordinador=titular)
        vocal_anterior, vocal_nuevo, secretario = [
            DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre=nombre)
            for nombre in ("Vocal propuesto inicialmente", "Vocal propuesto después", "Secretario solicitado")
        ]
        edicion = reverse("editar_tribunal", args=[primero.pk])
        listado = reverse("tribunales", query={"estado": "solicitudes"})
        aceptar = reverse("aceptar_cambios_tribunales", query={"estado": "solicitudes"})
        self.client.force_login(self.docente)
        self.assertRedirects(self.client.post(edicion, {
            "coordinador": titular.pk, "vocal": vocal_anterior.pk, "secretario": secretario.pk,
        }), reverse("tribunales"))
        previa = primero.cambios.get()
        self.client.post(edicion, {"coordinador": titular.pk, "vocal": vocal_nuevo.pk})
        reciente = primero.cambios.exclude(pk=previa.pk).get()
        self.client.post(reverse("editar_tribunal", args=[segundo.pk]), {
            "coordinador": titular.pk, "suplente": secretario.pk,
        })
        vista = self.client.get(listado)
        self.assertContains(vista, f"Sin designar → {vocal_nuevo.nombre}")
        self.assertContains(vista, f"Sin designar → {secretario.nombre}")
        self.assertNotContains(vista, vocal_anterior.nombre)
        self.assertNotContains(vista, "Aceptar solicitudes seleccionadas")
        self.assertNotContains(vista, "Rechazar solicitudes seleccionadas")
        ficha = self.client.get(edicion)
        self.assertContains(ficha, vocal_anterior.nombre)
        self.assertContains(ficha, vocal_nuevo.nombre)
        self.assertContains(ficha, f"Solicitada por {self.docente.get_full_name()}")
        self.assertIsNone(Tribunal.objects.get(pk=primero.pk).vocal_id)

        self.client.force_login(self.ptgas)
        self.assertContains(self.client.get(listado), "Aceptar solicitudes seleccionadas")
        self.assertContains(self.client.get(listado), "Rechazar solicitudes seleccionadas")
        seleccion = {"tribunales": [primero.pk, segundo.pk]}
        revision = self.client.post(aceptar, seleccion)
        self.assertContains(revision, vocal_nuevo.nombre)
        self.assertNotContains(revision, vocal_anterior.nombre)
        self.client.force_login(self.docente)
        self.client.post(edicion, {"coordinador": titular.pk, "vocal": vocal_anterior.pk})
        ultima = primero.cambios.first()
        self.client.force_login(self.ptgas)
        self.assertRedirects(self.client.post(aceptar, {
            "confirmacion": revision.context["confirmacion"], "decision": "aceptar",
        }), listado)
        self.assertIsNone(Tribunal.objects.get(pk=segundo.pk).suplente_id)
        revision = self.client.post(aceptar, seleccion)
        self.assertRedirects(self.client.post(aceptar, {
            "confirmacion": revision.context["confirmacion"], "decision": "aceptar",
        }), listado)
        primero.refresh_from_db()
        segundo.refresh_from_db()
        previa.refresh_from_db()
        reciente.refresh_from_db()
        ultima.refresh_from_db()
        self.assertEqual((primero.vocal, primero.secretario, segundo.suplente), (vocal_anterior, secretario, secretario))
        self.assertEqual(previa.cambios["vocal"]["resolucion"], "Sustituida por una solicitud posterior")
        self.assertEqual(previa.cambios["secretario"]["resolucion"], "Aplicada")
        self.assertEqual(reciente.estado, CambioTribunal.Estado.RECHAZADO)
        self.assertEqual(ultima.estado, CambioTribunal.Estado.APLICADO)
        self.assertContains(self.client.get(edicion), "Sustituida por una solicitud posterior")
        self.assertFalse(CambioTribunal.objects.filter(estado=CambioTribunal.Estado.PENDIENTE).exists())

    def test_rechaza_todas_las_pendientes_de_la_seleccion_de_tribunales(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
        curso.save(update_fields=["fase"])
        titular = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        secretario = DocenteCurso.objects.get(curso=curso, persona=self.director)
        seleccionados = [Tribunal.objects.create(curso=curso, codigo=codigo, asignatura=nombre, coordinador=titular)
                         for codigo, nombre in (("001", "Primera"), ("002", "Segunda"))]
        fuera = Tribunal.objects.create(curso=curso, codigo="003", asignatura="Fuera de la selección", coordinador=titular)
        self.client.force_login(self.docente)
        for tribunal in (*seleccionados, fuera, seleccionados[0]):
            self.client.post(reverse("editar_tribunal", args=[tribunal.pk]), {
                "coordinador": titular.pk, "secretario": secretario.pk,
            })

        self.client.force_login(self.ptgas)
        filtros = {"estado": "solicitudes"}
        ruta = reverse("aceptar_cambios_tribunales", query=filtros)
        revision = self.client.post(ruta, {"tribunales": [t.pk for t in seleccionados], "intencion": "rechazar"})
        self.assertContains(revision, "Aceptar las últimas por puesto")
        self.assertContains(revision, "Rechazar todas las pendientes")
        self.assertContains(revision, "2 solicitudes pendientes")
        self.assertNotContains(revision, fuera.asignatura)
        self.assertRedirects(self.client.post(ruta, {
            "confirmacion": revision.context["confirmacion"], "decision": "rechazar",
        }), reverse("tribunales", query=filtros))
        rechazadas = CambioTribunal.objects.filter(tribunal__in=seleccionados, estado=CambioTribunal.Estado.RECHAZADO)
        self.assertEqual(rechazadas.filter(revisor=self.ptgas).count(), 3)
        self.assertEqual(fuera.cambios.get().estado, CambioTribunal.Estado.PENDIENTE)
        self.assertFalse(Tribunal.objects.filter(pk__in=[t.pk for t in seleccionados], secretario__isnull=False).exists())

    def test_historial_en_la_ficha_muestra_hasta_dos_cursos_anteriores(self):
        for anio in (2023, 2024, 2025, 2026):
            curso, _ = Curso.objects.get_or_create(inicio=anio)
            curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
            curso.save(update_fields=["fase"])
            plan = Titulacion.objects.create(curso=curso, codigo="10VV", nombre="Grado")
            ficha = Asignatura.objects.create(titulacion=plan, codigo="001", nombre="Asignatura con historial")
            persona = self.secretaria if anio == 2024 else self.docente
            docente, _ = DocenteCurso.objects.get_or_create(curso=curso, persona=persona, defaults={
                "tipo": DocenteCurso.Tipo.INTERNO,
            })
            vocal = DocenteCurso.objects.create(curso=curso, nombre=f"Vocal del curso {anio}", tipo=DocenteCurso.Tipo.EXTERNO)
            tribunal = Tribunal.objects.create(curso=curso, ficha_asignatura=ficha, coordinador=docente, vocal=vocal)
            CambioTribunal.objects.create(tribunal=tribunal, autor=persona, estado=CambioTribunal.Estado.APLICADO,
                                          cambios={"vocal": {"etiqueta": "Vocal", "anterior": {"nombre": "—"},
                                                             "nuevo": {"nombre": f"Propuesta del curso {anio}"}}})

        self.client.force_login(self.director)
        historial = reverse("historial_tribunal", args=[tribunal.pk])
        editada = self.client.get(reverse("editar_tribunal", args=[tribunal.pk]))
        for vista in (editada, self.client.get(historial)):
            self.assertContains(vista, '<h2 id="titulo-historial-tribunal">Historial de propuestas y designaciones</h2>', html=True)
            self.assertNotContains(vista, f'href="{historial}"')
            self.assertNotContains(vista, "Vocal del curso 2023")
            self.assertNotContains(vista, "Propuesta del curso 2023")
            for anio in (2024, 2025, 2026):
                self.assertContains(vista, f'<th scope="col">{anio}/{anio + 1}</th>', html=True)
                self.assertContains(vista, f"Vocal del curso {anio}")
                self.assertContains(vista, f"Propuesta del curso {anio}")
        self.assertContains(editada, "Coordinador/<wbr>Presidente")
        self.client.force_login(self.docente)
        lectura = self.client.get(historial)
        self.assertContains(lectura, "Vocal del curso 2024")
        self.assertContains(lectura, "Propuesta del curso 2025")
        self.assertNotContains(lectura, "Propuesta del curso 2024")

    def test_puede_rechazar_una_solicitud_desde_la_ficha_del_tribunal(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
        curso.save(update_fields=["fase"])
        titular = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        secretario = DocenteCurso.objects.get(curso=curso, persona=self.director)
        tribunal = Tribunal.objects.create(curso=curso, codigo="001", asignatura="Asignatura de prueba", coordinador=titular)
        filtros = {"estado": "solicitudes"}
        ficha = reverse("editar_tribunal", args=[tribunal.pk], query=filtros)
        historial = reverse("historial_tribunal", args=[tribunal.pk], query=filtros)
        self.client.force_login(self.docente)
        self.client.post(ficha, {"coordinador": titular.pk, "secretario": secretario.pk})
        solicitud = tribunal.cambios.get()
        datos = {"accion": "rechazar", "propuesta": solicitud.pk, "origen": "edicion"}
        self.assertNotContains(self.client.get(ficha), "Rechazar solicitud")
        self.assertEqual(self.client.post(historial, datos).status_code, 403)

        self.client.force_login(self.ptgas)
        vista = self.client.get(ficha)
        self.assertContains(vista, f'action="{historial}"')
        self.assertContains(vista, "Rechazar solicitud")
        previa = self.client.post(historial, datos)
        self.assertContains(previa, "¿Quieres rechazar esta solicitud de cambio?")
        self.assertEqual(previa.context["volver"], ficha)
        self.assertRedirects(self.client.post(historial, {**dict(previa.context["datos"]), "confirmar": "1"}), ficha)
        solicitud.refresh_from_db()
        tribunal.refresh_from_db()
        self.assertEqual(solicitud.estado, CambioTribunal.Estado.RECHAZADO)
        self.assertEqual(solicitud.revisor, self.ptgas)
        self.assertIsNone(tribunal.secretario_id)
        vista = self.client.get(ficha)
        self.assertContains(vista, "Rechazado")
        self.assertNotContains(vista, "Rechazar solicitud")

    def test_inicio_resume_tribunales_y_tutorias_del_curso_seleccionado(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
        curso.save(update_fields=["fase"])
        anterior = Curso.objects.create(inicio=2025, fase_id=curso.fase_id)
        plan = Titulacion.objects.create(curso=curso, codigo="010", nombre="Grado")
        propio = Asignatura.objects.create(titulacion=plan, codigo="M1", nombre="Mi tribunal")
        ajeno = Asignatura.objects.create(titulacion=plan, codigo="M2", nombre="Tribunal ajeno")
        Asignatura.objects.create(titulacion=plan, codigo="M3", nombre="Sin designaciones")
        docente = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        director = DocenteCurso.objects.get(curso=curso, persona=self.director)
        Tribunal.objects.create(curso=curso, ficha_asignatura=propio, codigo=propio.codigo,
                                coordinador=director, vocal=docente)
        Tribunal.objects.create(curso=curso, ficha_asignatura=ajeno, codigo=ajeno.codigo, coordinador=director)
        Tutoria.objects.create(curso=anterior, persona=self.docente, dia=1, inicio=time(9), fin=time(15))
        inicio = reverse("inicio")

        self.client.force_login(self.ptgas)
        vista = self.client.get(inicio)
        self.assertEqual((vista.context["incompletos"], vista.context["sin_coordinador"]), (3, 1))
        self.assertContains(vista, reverse("tribunales", query={"estado": "sin_coordinador"}))
        self.client.force_login(self.docente)
        vista = self.client.get(inicio)
        self.assertContains(vista, "Mi tribunal")
        self.assertNotContains(vista, "Tribunal ajeno")
        self.assertContains(vista, "Tutorías sin definir")
        tramo = Tutoria.objects.create(curso=curso, persona=self.docente, dia=1, inicio=time(9), fin=time(14))
        self.assertContains(self.client.get(inicio), "Has registrado 5 h de 6 h semanales.")
        Tutoria.objects.filter(pk=tramo.pk).update(fin=time(15))
        self.assertContains(self.client.get(inicio), "Tutorías completas · 6 h semanales.")
        self.client.post(reverse("seleccionar_curso"), {"curso": anterior.pk})
        vista = self.client.get(inicio)
        self.assertNotContains(vista, "Mi tribunal")
        self.assertContains(vista, "Tutorías completas · 6 h semanales.")

    def test_vaciar_tribunal_y_filtrar_designaciones_pendientes(self):
        curso = Curso.objects.get(pk=2026)
        curso.fase_id = FaseCurso.DEFINICION_COORDINADORES
        curso.save(update_fields=["fase"])
        plan = Titulacion.objects.create(curso=curso, codigo="10VV", nombre="Grado")
        completa = Asignatura.objects.create(titulacion=plan, codigo="001", nombre="Asignatura completa")
        parcial = Asignatura.objects.create(titulacion=plan, codigo="002", nombre="Asignatura parcial")
        vacia = Asignatura.objects.create(titulacion=plan, codigo="003", nombre="Asignatura nueva")
        coordinador = DocenteCurso.objects.get(curso=curso, persona=self.docente)
        vocal = DocenteCurso.objects.get(curso=curso, persona=self.director)
        externo = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Externo")
        suplente = DocenteCurso.objects.create(curso=curso, tipo=DocenteCurso.Tipo.EXTERNO, nombre="Suplente")
        tribunal = Tribunal.objects.create(curso=curso, ficha_asignatura=completa, codigo=completa.codigo,
                                           coordinador=coordinador, vocal=vocal, secretario=externo, suplente=suplente)
        Tribunal.objects.create(curso=curso, ficha_asignatura=parcial, codigo=parcial.codigo, coordinador=coordinador)
        listado = reverse("tribunales")
        edicion = reverse("editar_tribunal", args=[tribunal.pk], query={"orden": "codigo"})

        self.client.force_login(self.docente)
        self.assertNotContains(self.client.get(edicion), "Vaciar tribunal")
        self.assertEqual(self.client.post(edicion, {"accion": "vaciar_tribunal"}).status_code, 403)
        self.assertRedirects(self.client.post(edicion, {
            "coordinador": coordinador.pk, "vocal": vocal.pk, "secretario": suplente.pk,
        }), listado + "?orden=codigo")
        propuesta = tribunal.cambios.get()

        self.client.force_login(self.ptgas)
        self.assertNotContains(self.client.get(listado), 'name="desempate"')
        self.assertEqual([fila[0].ficha_asignatura_id for fila in self.client.get(
            listado, {"estado": "sin_coordinador"},
        ).context["tribunales"]], [vacia.pk])
        self.assertEqual({fila[0].ficha_asignatura_id for fila in self.client.get(
            listado, {"estado": "incompletos"},
        ).context["tribunales"]}, {parcial.pk, vacia.pk})
        vista = self.client.get(edicion)
        self.assertContains(vista, "Vaciar tribunal")
        datos = {"accion": "vaciar_tribunal", "huella": vista.context["huella_tribunal"]}
        self.assertContains(self.client.post(edicion, datos), "Se retirarán todas las designaciones")
        self.assertTrue(Tribunal.objects.filter(pk=tribunal.pk, coordinador=coordinador).exists())
        self.assertRedirects(self.client.post(edicion, {**datos, "confirmar": "1"}), listado + "?orden=codigo")
        tribunal.refresh_from_db()
        self.assertEqual(tribunal.ficha_asignatura, completa)
        self.assertEqual((tribunal.coordinador, tribunal.secretario, tribunal.vocal, tribunal.suplente), (None,) * 4)
        propuesta.refresh_from_db()
        self.assertEqual(propuesta.estado, CambioTribunal.Estado.RECHAZADO)
        self.assertEqual(set(tribunal.cambios.get(estado=CambioTribunal.Estado.APLICADO).cambios),
                         {"coordinador", "secretario", "vocal", "suplente"})
        self.assertEqual({fila[0].ficha_asignatura_id for fila in self.client.get(
            listado, {"estado": "sin_coordinador"},
        ).context["tribunales"]}, {completa.pk, vacia.pk})

    def test_administracion_restaurar_fases_sustituye_configuracion_y_conserva_cursos(self):
        extra = FaseCurso.objects.create(codigo="extra", nombre="Revisión", orden=5)
        Curso.objects.filter(pk=2026).update(fase=extra)
        FaseCurso.objects.filter(pk="carga-docente").update(
            nombre="Otra carga", descripcion="Temporal", importar_asignaturas=True,
        )
        ruta = reverse("restaurar_fases")
        self.client.force_login(self.ptgas)
        self.assertEqual(self.client.post(ruta, {"confirmar": "1"}).status_code, 403)
        self.client.force_login(self.director)
        self.assertRedirects(self.client.get(reverse("administracion")), reverse("configurar_fases"))
        vista = self.client.get(reverse("configurar_fases"))
        for pestana in ("Fases", "Gestión de cursos", "Valores de formularios"):
            self.assertContains(vista, pestana)
        self.assertContains(self.client.get(ruta), "Se eliminarán las fases añadidas")
        self.assertTrue(FaseCurso.objects.filter(pk=extra.pk).exists())
        self.assertRedirects(self.client.post(ruta, {"confirmar": "1"}), reverse("configurar_fases"))
        self.assertEqual(FaseCurso.objects.count(), 4)
        self.assertEqual(Curso.objects.get(pk=2026).fase_id, FaseCurso.EDICION_INICIAL)
        fase = FaseCurso.objects.get(pk="carga-docente")
        self.assertEqual(fase.nombre, "Carga docente")
        self.assertNotEqual(fase.descripcion, "Temporal")
        self.assertFalse(fase.importar_asignaturas)
        self.assertEqual(fase.periodos_editables_docencia(self.director), ("1S", "2S", "A", "I"))
        self.assertEqual(fase.periodos_editables_docencia(self.docente), ("1S", "2S", "A", "I"))
        self.assertEqual(FaseCurso.objects.get(pk="solo-lectura").periodos_editables_docencia(self.docente), ())

    def test_backup_curso_restaurado_con_su_historial_y_carpeta_enlazada(self):
        Trabajo.objects.create(curso_id=2026, modalidad="real", tutor=self.docente, cotutor=self.director,
                                alumno="Estudiante", titulacion="010", ects=12, aprobado=True,
                                no_presentado=True, bloqueado=True)
        volumen = self.backup.with_name("volumen")
        volumen.mkdir()
        self.backup.symlink_to(volumen, target_is_directory=True)
        materia = Asignatura.objects.create(
            titulacion=Titulacion.objects.create(curso_id=2026, codigo="010", nombre="Grado"),
            codigo="001", nombre="Programación", imparticion={"1S": [{"codigo_grupo": "01"}]},
            departamentos_participantes=["D520"], responsabilidad=80, responsabilidades_externas={"D520": "20"},
            reporte_docencia_habilitado=False,
        )
        docente = DocenteCurso.objects.get(curso_id=2026, persona=self.docente)
        externo = DocenteCurso.objects.create(curso_id=2026, nombre="Docente externo de prueba",
                                              tipo=DocenteCurso.Tipo.EXTERNO, escuela_id="ETSIT", departamento_upm_id="D520")
        tribunal = Tribunal.objects.create(curso_id=2026, ficha_asignatura=materia, coordinador=docente, vocal=externo)
        propuesta = CambioTribunal.objects.create(tribunal=tribunal, autor=self.docente, cambios={
            "coordinador": {"anterior": {"id": None, "nombre": "—"}, "nuevo": {"id": docente.pk, "nombre": str(docente)}},
        })
        Auditoria.objects.create(actor=self.director, persona=self.director,
                                 accion="resolver_cambio_tribunal", detalle={"propuesta": propuesta.pk})
        otro = Curso.objects.create(inicio=2027)
        Tutoria.objects.create(curso=otro, persona=self.docente, dia=1, inicio=time(9), fin=time(10))
        self.client.force_login(self.director)
        self.assertRedirects(self.client.post(reverse("copias"), {"cursos": [2026]}), reverse("copias"))
        copia, = listar_copias()[0]
        self.assertTrue((volumen / copia.dia / copia.nombre).is_file())
        with ZipFile(volumen / copia.dia / copia.nombre) as zip_copia:
            self.assertIn("cursos/2026-2027/coordinadores-y-tribunales.json", zip_copia.namelist())
            self.assertNotIn("personal.json", zip_copia.namelist())
        Asignatura.objects.filter(pk=materia.pk).update(nombre="Modificada")
        ruta = reverse("restaurar_copia", args=[copia.dia, copia.nombre])
        vista = self.client.get(ruta)
        self.assertContains(vista, "Confirmar restauración")
        self.assertEqual(Asignatura.objects.get(pk=materia.pk).nombre, "Modificada")
        self.assertRedirects(self.client.post(ruta, {"restaurar": "1", "confirmacion": vista.context["confirmacion"]}),
                             reverse("copias"))
        trabajo = Trabajo.objects.get(curso_id=2026)
        self.assertEqual((trabajo.tutor, trabajo.cotutor, trabajo.parte), (self.docente, self.director, 6))
        self.assertTrue(trabajo.aprobado and trabajo.bloqueado and trabajo.no_presentado)
        nuevo = Tribunal.objects.get(curso_id=2026)
        self.assertEqual((nuevo.vocal.escuela_id, nuevo.vocal.departamento_upm_id), ("ETSIT", "D520"))
        self.assertEqual(nuevo.ficha_asignatura.nombre, "Programación")
        self.assertEqual(nuevo.ficha_asignatura.responsabilidades_externas, {"D520": "20"})
        self.assertFalse(nuevo.ficha_asignatura.reporte_docencia_habilitado)
        self.assertEqual(nuevo.ficha_asignatura.codigo, "001")
        self.assertEqual(nuevo.cambios.get().cambios["coordinador"]["nuevo"]["id"], nuevo.coordinador_id)
        self.assertEqual(nuevo.cambios.get().fecha, propuesta.fecha)
        self.assertTrue(Auditoria.objects.filter(detalle__propuesta=nuevo.cambios.get().pk).exists())
        self.assertTrue(Tutoria.objects.filter(curso=otro).exists())

    def test_restaurar_todo_o_personal_conserva_credenciales_vigentes_y_cierra_sesiones(self):
        self.client.force_login(self.director)
        sesion = self.client.session.session_key
        anterior = self.director.first_name
        EscuelaUPM.objects.create(codigo="PRUEBA", nombre="Centro de prueba")
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={
            "centro_referencia_id": "PRUEBA", "considerar_tft": False, "modalidad_tft": "real",
            "considerar_tesis": False, "considerar_coordinacion_pie": False,
        })
        copia_total, copia_general = crear_copias([TODO, Alcance(personal=True, administracion=True)])
        with ZipFile(copia_total) as zip_copia:
            personal = zip_copia.read("personal.json")
            self.assertNotIn(b'"password"', personal)
            self.assertNotIn(b'"clave"', zip_copia.read("administracion.json"))
            admin = json.loads(zip_copia.read("administracion.json"))
            self.assertIn({"codigo": "PRUEBA", "nombre": "Centro de prueba", "campus_id": None}, admin["escuelas_upm"])
        for ruta_archivo, cursos in ((copia_general, True), (copia_total, False)):
            self.client.force_login(self.director)
            Persona.objects.filter(pk=self.director.pk).update(first_name="Cambio")
            ConfiguracionGeneral.objects.update(centro_referencia_id="ETSIINF", considerar_tft=True, modalidad_tft="upm",
                                               considerar_tesis=True, considerar_coordinacion_pie=True,
                                               considerar_participacion_pie=False)
            EscuelaUPM.objects.filter(pk="PRUEBA").update(nombre="Modificado")
            Curso.objects.get_or_create(inicio=2027)
            ruta = reverse("restaurar_copia", args=[ruta_archivo.parent.name, ruta_archivo.name])
            confirmacion = self.client.get(ruta).context["confirmacion"]
            self.assertRedirects(self.client.post(ruta, {"restaurar": "1", "confirmacion": confirmacion}), reverse("acceso"))
            self.director.refresh_from_db()
            self.assertEqual(self.director.first_name, anterior)
            self.assertTrue(self.director.check_password(self.clave))
            self.assertFalse(Session.objects.filter(session_key=sesion).exists())
            self.assertEqual(Curso.objects.filter(pk=2027).exists(), cursos)
            self.assertEqual(EscuelaUPM.objects.get(pk="PRUEBA").nombre, "Centro de prueba")
            general = ConfiguracionGeneral.objects.get(pk=1)
            self.assertEqual(general.centro_referencia_id, "PRUEBA")
            self.assertEqual(general.modalidad_tft, "real")
            self.assertFalse(general.considerar_tft or general.considerar_tesis or general.considerar_coordinacion_pie)
            self.assertTrue(general.considerar_participacion_pie)

    def test_restaurar_personal_rechaza_eliminar_una_fase_en_uso(self):
        copia, = crear_copias([Alcance(personal=True, administracion=True)])
        fase = FaseCurso.objects.create(codigo="privada", nombre="Revisión", orden=1)
        Curso.objects.create(inicio=2027, fase=fase)
        self.client.force_login(self.director)
        ruta = reverse("restaurar_copia", args=[copia.parent.name, copia.name])
        confirmacion = self.client.get(ruta).context["confirmacion"]
        respuesta = self.client.post(ruta, {"restaurar": "1", "confirmacion": confirmacion}, follow=True)
        self.assertContains(respuesta, "La restauración se ha cancelado")
        self.assertEqual(Curso.objects.get(pk=2027).fase_id, fase.pk)
        self.assertTrue(self.director.administra)

    def test_backup_automatico_antes_del_cambio_y_permisos(self):
        ruta = reverse("cambiar_fase", args=[FaseCurso.DEFINICION_COORDINADORES])
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(reverse("copias"), {"personal": "on", "administracion": "on", "todos_cursos": "on"}).status_code, 403)
        self.client.force_login(self.director)
        confirmacion = self.client.post(ruta)
        self.assertFalse(self.backup.exists())
        campos = {**dict(confirmacion.context["datos"]), "confirmar": "1"}
        def fallo_segunda_copia(alcance, *args):
            if not alcance.completo:
                raise OSError("Sin espacio")
            return guardar_zip(alcance, *args)

        with patch("personas.copias.guardar_zip", side_effect=fallo_segunda_copia):
            respuesta = self.client.post(ruta, campos, follow=True)
        self.assertContains(respuesta, "No se pudieron guardar todas las copias")
        self.assertEqual(listar_copias(), ([], 0))
        self.assertEqual(Curso.objects.get(pk=2026).fase_id, FaseCurso.EDICION_INICIAL)
        self.assertRedirects(self.client.post(ruta, campos), reverse("inicio"))
        copias, _ = listar_copias()
        self.assertCountEqual([copia.alcance for copia in copias], [Alcance(True, True, True, (2026,)), Alcance(cursos=(2026,))])
        for copia in copias:
            _, datos = leer_copia(copia.dia, copia.nombre)
            self.assertEqual(copia.manifiesto["motivo"], "cambio_fase")
            self.assertEqual(datos["cursos/2026-2027/administracion.json"]["curso"][0]["fase_id"],
                             FaseCurso.EDICION_INICIAL)
        self.assertEqual(Curso.objects.get(pk=2026).fase_id, FaseCurso.DEFINICION_COORDINADORES)
        self.client.force_login(self.ptgas)
        self.assertEqual(self.client.get(reverse("copias")).status_code, 200)
        self.assertEqual(self.client.get(reverse("restaurar_copia", args=[copias[0].dia, copias[0].nombre])).status_code, 403)

    def test_backup_por_partes_y_cursos_seleccionados(self):
        Curso.objects.create(inicio=2027)
        Curso.objects.create(inicio=2028)
        self.client.force_login(self.director)
        formulario = self.client.get(reverse("copias"))
        for etiqueta in ("Personal", "Administración", "Todos los cursos"):
            self.assertNotContains(formulario, f">{etiqueta}:</label>")
        archivo_personal, archivo_admin = crear_copias([Alcance(personal=True), Alcance(administracion=True)])
        ConfiguracionGeneral.objects.filter(pk=1).update(codigo_departamento="D271")
        self.assertRegex(archivo_personal.name, rf"^{archivo_personal.parent.name}-[0-9]{{6}}-personal-")
        self.assertIn("-personal-", archivo_personal.name)
        self.assertIn("-administracion-", archivo_admin.name)
        self.assertRedirects(self.client.post(reverse("copias"), {
            "administracion": "on", "cursos": [2026, 2028],
        }), reverse("copias"))
        mezcla = next(copia for copia in listar_copias()[0] if copia.alcance.cursos)
        self.assertEqual(mezcla.alcance, Alcance(administracion=True, cursos=(2026, 2028)))
        self.assertIn("administracion_cursos-2026-2027_2028-2029", mezcla.nombre)
        _, documentos = leer_copia(mezcla.dia, mezcla.nombre)
        self.assertEqual(documentos["administracion.json"]["general"][0]["codigo_departamento"], "D271")
        self.assertNotIn("personal.json", documentos)
        self.assertIn("cursos/2028-2029/tutorias.json", documentos)
        self.assertNotIn("cursos/2027-2028/tutorias.json", documentos)

        descripcion = FaseCurso.objects.get(pk=FaseCurso.EDICION_INICIAL).descripcion
        FaseCurso.objects.filter(pk=FaseCurso.EDICION_INICIAL).update(descripcion="Descripción cambiada")
        Persona.objects.filter(pk=self.docente.pk).update(despacho="Despacho nuevo")
        Persona.objects.filter(pk=self.ptgas.pk).update(ptgas_autorizado=False)
        ruta = reverse("restaurar_copia", args=[archivo_admin.parent.name, archivo_admin.name])
        token = self.client.get(ruta).context["confirmacion"]
        self.assertRedirects(self.client.post(ruta, {"restaurar": "1", "confirmacion": token}), reverse("acceso"))
        self.docente.refresh_from_db()
        self.ptgas.refresh_from_db()
        self.assertEqual(self.docente.despacho, "Despacho nuevo")
        self.assertTrue(self.ptgas.ptgas_autorizado)
        self.assertEqual(ConfiguracionGeneral.objects.get(pk=1).codigo_departamento, "D470")
        self.assertEqual(FaseCurso.objects.get(pk=FaseCurso.EDICION_INICIAL).descripcion, descripcion)

        FaseCurso.objects.filter(pk=FaseCurso.EDICION_INICIAL).update(descripcion="Conservar")
        Persona.objects.filter(pk=self.ptgas.pk).update(ptgas_autorizado=False)
        self.director.refresh_from_db()
        self.client.force_login(self.director)
        ruta = reverse("restaurar_copia", args=[archivo_personal.parent.name, archivo_personal.name])
        token = self.client.get(ruta).context["confirmacion"]
        self.assertRedirects(self.client.post(ruta, {"restaurar": "1", "confirmacion": token}), reverse("acceso"))
        self.docente.refresh_from_db()
        self.ptgas.refresh_from_db()
        self.assertNotEqual(self.docente.despacho, "Despacho nuevo")
        self.assertFalse(self.ptgas.ptgas_autorizado)
        self.assertEqual(FaseCurso.objects.get(pk=FaseCurso.EDICION_INICIAL).descripcion, "Conservar")
        self.assertTrue(Curso.objects.filter(pk=2027).exists())

    def test_backup_filtra_y_borra_solo_la_seleccion_confirmada(self):
        anterior = timezone.localtime() - timedelta(days=2)
        with patch("personas.copias.timezone.localtime", return_value=anterior):
            vieja, = crear_copias([Alcance(personal=True)])
        personal, curso, mixta = crear_copias([
            Alcance(personal=True), Alcance(cursos=(2026,)), Alcance(personal=True, cursos=(2026,)),
        ])
        self.client.force_login(self.director)
        listado = reverse("copias")
        fecha = timezone.localdate().isoformat()
        filtro = f"?contenido=2026&desde={fecha}&hasta={fecha}"
        respuesta = self.client.get(listado + filtro)
        self.assertEqual({copia.nombre for copia in respuesta.context["archivos"]}, {curso.name, mixta.name})
        solo_vieja = self.client.get(listado, {"contenido": "personal", "hasta": anterior.date().isoformat()})
        self.assertEqual([copia.nombre for copia in solo_vieja.context["archivos"]], [vieja.name])
        self.assertFormError(self.client.get(listado, {"desde": fecha, "hasta": anterior.date().isoformat()}).context["filtros"],
                             "hasta", "La fecha final debe ser igual o posterior a la inicial.")

        borrar = reverse("borrar_copias") + filtro
        clave_personal = f"{personal.parent.name}/{personal.name}"
        fuera_del_filtro = self.client.post(borrar, {"copias": clave_personal}, follow=True)
        self.assertContains(fuera_del_filtro, "Alguna copia ya no está disponible en la selección.")
        seleccion = "\n".join(f"{ruta.parent.name}/{ruta.name}" for ruta in (curso, mixta))
        previa = self.client.post(borrar, {"copias": seleccion})
        self.assertContains(previa, curso.name)
        self.assertContains(previa, mixta.name)
        self.assertTrue(curso.exists())
        self.assertTrue(mixta.exists())
        token = previa.context["confirmacion"]
        self.client.force_login(self.secretaria)
        self.assertRedirects(self.client.post(borrar, {"confirmacion": token}), listado + filtro)
        self.assertTrue(curso.exists())
        self.client.force_login(self.director)
        self.assertRedirects(self.client.post(borrar, {"confirmacion": token}), listado + filtro)
        self.assertFalse(curso.exists())
        self.assertFalse(mixta.exists())
        self.assertTrue(vieja.exists())
        self.assertTrue(personal.exists())
        self.assertContains(self.client.get(listado + filtro), "No hay copias que coincidan con los filtros.")

        previa = self.client.post(reverse("borrar_copias"), {"copias": clave_personal})
        self.assertRedirects(self.client.post(reverse("borrar_copias"), {
            "confirmacion": previa.context["confirmacion"],
        }), listado)
        self.assertFalse(personal.exists())
        self.assertTrue(vieja.exists())

    def test_backup_descarga_y_subida_validada(self):
        original, = crear_copias([Alcance(personal=True)])
        clave = [original.parent.name, original.name]
        descargar = reverse("descargar_copia", args=clave)
        subir = reverse("subir_copia")
        listado = reverse("copias")
        contenido = original.read_bytes()

        for persona in (self.docente, self.ptgas):
            self.client.force_login(persona)
            self.assertEqual(self.client.get(descargar).status_code, 403)
            self.assertEqual(self.client.post(subir).status_code, 403)
            self.assertEqual(self.client.post(reverse("borrar_copias")).status_code, 403)

        self.client.force_login(self.director)
        self.assertEqual(self.client.get(subir).status_code, 405)
        descarga = self.client.get(descargar)
        self.assertEqual(descarga.status_code, 200)
        self.assertEqual(descarga.headers["Content-Disposition"], f'attachment; filename="{original.name}"')
        self.assertEqual(b"".join(descarga.streaming_content), contenido)
        descarga.close()
        self.assertRedirects(self.client.post(subir, {
            "archivo": SimpleUploadedFile("otra-instalacion.zip", contenido, content_type="application/zip"),
        }), listado)
        copias, invalidas = listar_copias()
        self.assertEqual((len(copias), invalidas), (2, 0))
        copia_subida = next(copia for copia in copias if copia.nombre != original.name)
        self.assertEqual(copia_subida.dia, original.parent.name)
        self.assertEqual((original.parent / copia_subida.nombre).read_bytes(), contenido)

        alterado = io.BytesIO()
        with ZipFile(io.BytesIO(contenido)) as fuente, ZipFile(alterado, "w") as destino:
            destino.writestr("manifiesto.json", fuente.read("manifiesto.json"))
            destino.writestr("personal.json", b'{"personas":[]}')
        respuesta = self.client.post(subir, {"archivo": SimpleUploadedFile("alterado.zip", alterado.getvalue())}, follow=True)
        self.assertContains(respuesta, "no coincide con el manifiesto")
        respuesta = self.client.post(subir, {"archivo": SimpleUploadedFile("vacio.zip", b"ZIP incorrecto")}, follow=True)
        self.assertContains(respuesta, "No se pudo leer el ZIP")
        self.assertEqual(len(listar_copias()[0]), 2)

    def test_backup_restauracion_de_formato_anterior(self):
        archivo, = crear_copias([Alcance(personal=True, administracion=True)])
        copia, documentos = leer_copia(archivo.parent.name, archivo.name)
        admin = documentos["administracion.json"]
        for fila in admin["categorias"]:
            del fila["maximo"], fila["tras_dos"], fila["tutorias"]
        for fila in admin["cargos"]:
            del fila["reduccion"], fila["limite"]
        for fila in admin["general"]:
            del fila["reparto_docente"], fila["modalidad_tft"], fila["considerar_tft"], fila["considerar_tesis"]
            del fila["considerar_coordinacion_pie"], fila["considerar_participacion_pie"]
        for fila in admin["fases"]:
            del fila["ver_tft"]
        for clave in ("unidades_docentes", "grupos", "unidades_gasto"):
            admin.pop(clave)
        admin.pop("nombramientos")
        categorias = {fila["persona_id"]: fila["categoria"] for fila in documentos["personal.json"].pop("figuras")}
        for fila in documentos["personal.json"]["personas"]:
            for campo in ("unidad_docente", "grupo", "unidad_gasto"):
                fila.pop(campo)
            fila["categoria"] = categorias.get(fila["email"])
        admin.pop("incidencias")
        admin.pop("campus_upm")
        admin.pop("escuelas_upm")
        for general in admin["general"]:
            del general["centro_referencia_id"], general["max_grupos_grado"], general["max_grupos_master"]
        for fase in admin["fases"]:
            fase["editar_cargos"] = False
            del fase["historial_tutorias"], fase["historial_tutorias_admin"]
            del fase["publicar_api"], fase["ver_tutorias"]
        admin["general"][0]["codigo_departamento"] = "D271"
        for version in (4, 3, 2, 1):
            with self.subTest(version=version):
                manifiesto = {**copia.manifiesto, "version": version}
                if version == 3:
                    for fase in admin["fases"]:
                        for campo in PERMISOS_AUTORIZACIONES:
                            del fase[campo]
                        fase.update(dict.fromkeys(PERMISOS_ANUALES_ANTERIORES, False))
                if version == 2:
                    admin.pop("general")
                    admin["apiupm"] = [{"id": 1, "endpoint": ConfiguracionApiUPM().endpoint, "departamento": "D271"}]
                if version == 1:
                    # Las categorías se referenciaban por id y los permisos de PTGAS estaban en personal.json.
                    documentos["personal.json"]["personas"] = [
                        {**fila, "categoria_id": Persona.objects.get(email=fila["email"]).categoria.pk
                         if categorias.get(fila["email"]) else None} for fila in filas(Persona, {})
                    ]
                    documentos["administracion.json"].pop("permisos_ptgas")
                    del manifiesto["alcance"]
                    manifiesto.update(tipo="general", cursos=[])
                contenidos = {nombre: serializar(datos) for nombre, datos in documentos.items()}
                manifiesto["documentos"] = {k: sha256(v).hexdigest() for k, v in contenidos.items()}
                ruta_archivo = archivo.with_name(f"120000-{str(version) * 32}.zip")
                with ZipFile(ruta_archivo, "w") as zip_copia:
                    zip_copia.writestr("manifiesto.json", serializar(manifiesto))
                    for nombre, datos in contenidos.items():
                        zip_copia.writestr(nombre, datos)
                ConfiguracionGeneral.objects.filter(pk=1).update(codigo_departamento="D470")
                FaseCurso.objects.update(publicar_api=True)
                Persona.objects.filter(pk=self.ptgas.pk).update(ptgas_autorizado=False)
                self.director.refresh_from_db()
                self.client.force_login(self.director)
                ruta = reverse("restaurar_copia", args=[ruta_archivo.parent.name, ruta_archivo.name])
                token = self.client.get(ruta).context["confirmacion"]
                self.assertRedirects(self.client.post(ruta, {"restaurar": "1", "confirmacion": token}), reverse("acceso"))
                self.ptgas.refresh_from_db()
                self.assertTrue(self.ptgas.ptgas_autorizado)
                self.assertEqual(ConfiguracionGeneral.objects.get(pk=1).codigo_departamento, "D271")
                self.assertEqual(set(FaseCurso.objects.filter(publicar_api=True).values_list("pk", flat=True)),
                                 {"carga-docente", "solo-lectura"})


class CargaInicial(TestCase):
    def test_backup_ficticio_restaura_la_instalacion_inicial(self):
        archivo = settings.ROOT / "examples" / "backup-prueba-completo.zip"
        from .copias import VERSION

        with ZipFile(archivo) as copia:
            self.assertEqual(json.loads(copia.read("manifiesto.json"))["version"], VERSION)
        call_command("restaurar_copia_inicial", str(archivo), stdout=io.StringIO())

        self.assertEqual(list(Curso.objects.order_by("pk").values_list("pk", "fase_id")), [
            (2025, "solo-lectura"), (2026, "definicion-coordinadores"), (2027, "carga-docente"),
        ])
        direccion = Responsabilidad.objects.get(pk=Responsabilidad.Tipo.DIRECCION)
        self.assertEqual(direccion.titular.email, "direccion.pruebas@upm.es")
        self.assertFalse(direccion.titular.has_usable_password())
        self.assertEqual(Tutoria.objects.filter(curso_id=2027).count(), 8)
        self.assertTrue(Asignatura.objects.filter(titulacion__curso_id=2026, codigo="DE102").exists())
        self.assertFalse(Asignatura.objects.filter(titulacion__curso_id=2027, codigo="DE102").exists())
        self.assertTrue(CambioTribunal.objects.filter(tribunal__curso_id=2026, estado="pendiente").exists())
        fusion = FusionDeClase.objects.get(origen__curso_id=2027)
        self.assertEqual((fusion.semana, fusion.aula, fusion.destino.subgrupos), (5, "LAB-DE03", 2))
        self.assertEqual(fusion.origen.matriculas.count(), 2)
        self.assertEqual(fusion.destino.matriculas.count(), 2)
        self.assertEqual(fusion.destino.horas.count(), 3)
        self.assertTrue(SolicitudDocente.objects.filter(asignatura__titulacion__curso_id=2027, estado="upm").exists())
        self.assertTrue(Auditoria.objects.filter(accion="restaurar_backup", detalle__operador="consola").exists())
        with self.assertRaisesMessage(CommandError, "La base ya contiene datos"):
            call_command("restaurar_copia_inicial", str(archivo), stdout=io.StringIO())
        self.assertEqual(GrupoClase.objects.count(), 17)

    def test_casos_de_aceptacion_en_la_copia_ficticia(self):
        from .calculo_docente import validar_carga

        archivo = settings.ROOT / "examples" / "backup-prueba-completo.zip"
        call_command("restaurar_copia_inicial", str(archivo), stdout=io.StringIO())
        docente = Persona.objects.get(email="docente.pruebas@upm.es")
        self.assertEqual((docente.unidad_docente.nombre, docente.grupo.nombre, docente.unidad_gasto.nombre),
                         ("Programación", "Compiladores", "Ingeniería de Software"))
        self.assertEqual(Persona.objects.get(email="predoctoral.pruebas@upm.es").horas_tutorias, 4)
        self.assertEqual(ConfiguracionGeneral.objects.get().modalidad_tft, "real")
        self.assertTrue(Nombramiento.objects.filter(persona=docente, cargo_id="coordinador_pie").exists())
        self.client.force_login(Persona.objects.get(email="direccion.pruebas@upm.es"))
        for curso in Curso.objects.all():
            with self.subTest(curso=curso.pk):
                sesion = self.client.session
                sesion["curso"] = curso.pk
                sesion.save()
                grupos = GrupoClase.objects.filter(curso=curso)
                validar_carga(curso, grupos.values_list("pk", flat=True))
                self.assertEqual(grupos.exclude(nombre_union="").count(), 2)
                self.assertEqual(FusionDeClase.objects.get(origen__curso=curso).centro_id, "ETSISI")
                fichas = Asignatura.objects.filter(titulacion__curso=curso)
                compartida = fichas.get(codigo="DE401")
                self.assertEqual(compartida.maximo_prevision, 36)
                self.assertEqual(compartida.coordinador_prevision.curso, curso)
                self.assertFalse(fichas.get(codigo="DE402").admite_prevision)
                self.assertFalse(Tribunal.objects.filter(ficha_asignatura=compartida).exists())
                self.assertEqual(Tribunal.objects.get(curso=curso, codigo="DE101").coordinador.persona, docente)
                self.assertContains(self.client.get(reverse("no_coordinadas")), compartida.nombre)
                self.assertContains(self.client.get(reverse("carga_asignatura", args=[compartida.pk])), "SUR-A")
                self.assertContains(self.client.get(reverse("tribunales")), "Redes de sistemas")
                solicitudes = self.client.get(reverse("colaboraciones")).context["tablas"]
                self.assertEqual({s.estado for s in solicitudes[0]["filas"]}, {"solicitada", "departamento"})
                self.assertEqual({s.beneficiario.tipo for s in solicitudes[1]["filas"]},
                                 {"pre"} if curso.pk == 2025 else {"pre", "venia"})
                tabla = self.client.get(reverse("trabajos"))
                self.assertEqual(tabla.context["modo"], "real")
                self.assertEqual(len(tabla.context["filas"]), 5)
                self.assertContains(tabla, "Monitor de redes")
                self.assertContains(self.client.get(reverse("trabajos"), {"tesis": 1}), f"Doctorando {curso.pk}-2")

        sesion = self.client.session
        sesion["curso"] = 2026
        sesion.save()
        with patch("personas.tutorias.timezone.localdate", return_value=timezone.datetime(2026, 12, 1).date()):
            self.assertContains(self.client.get(reverse("tutorias"), {"fecha": "2026-10-04"}), "09:00")
        for filtro, cantidad in (("mas", 1), ("menos", 2), ("cero", 1)):
            self.assertEqual(len(self.client.get(reverse("tutorias"), {"horas": filtro}).context["filas"]), cantidad)
        ConfiguracionGeneral.objects.update(modalidad_tft="upm")
        apolo = self.client.get(reverse("trabajos"), {"pendientes": 1})
        self.assertContains(apolo, "Diseño de interfaces")
        self.assertNotContains(apolo, "Análisis de trazas")
        ConfiguracionGeneral.objects.update(modalidad_tft="real")
        panel = self.client.get(reverse("panel_docente")).context
        self.assertGreater(panel["totales"]["tesis"], 0)
        self.assertGreater(panel["totales"]["pie"], 0)
        fila = next(f for f in panel["filas"] if f["persona"] == docente)
        self.client.force_login(docente)
        sesion = self.client.session
        sesion["curso"] = 2026
        sesion.save()
        self.assertContains(self.client.get(reverse("trabajos")), "Pruebas de aplicaciones web")
        datos = self.client.get(reverse("mi_ficha")).context["dedicacion"]
        self.assertEqual(fila["total"], datos["carga"]["total"])
        self.assertEqual(fila["disponible"], datos["anual"])
        self.assertEqual(datos["carga"]["ects"], 30)
        self.assertEqual(datos["carga"]["tft"], 1.25)
        self.assertEqual(datos["carga"]["bloques"][1]["total"], 27)
        self.assertIn("Tutoría doctoral (2)", [fila["motivo"] for fila in datos["filas"]])

    def test_importacion_repetible_en_desarrollo(self):
        fixture = settings.ROOT / "src" / "operacion" / "personas-pruebas.json"
        call_command("cargar_personas", str(fixture), stdout=io.StringIO())
        Persona.objects.filter(username="docente.pruebas@upm.es").update(is_active=False)
        call_command("cargar_personas", str(fixture), stdout=io.StringIO())
        self.assertEqual(Persona.objects.count(), 4)
        self.assertFalse(Persona.objects.get(username="docente.pruebas@upm.es").is_active)

class CorreoLocal(SimpleTestCase):
    def solicitud_correo(self, tls="starttls"):
        solicitud = Mock(path="/acceso")
        solicitud.server.clave = b"Bearer prueba"
        solicitud.server.capturas = None
        solicitud.server.origen = "https://pruebas.example.org/gestion"
        solicitud.server.configuracion.read_text.return_value = json.dumps({
            "destinatariosPermitidos": ["destino@upm.es"], "envioHabilitado": True,
            "smtp": {"servidor": "smtp.example.org", "puerto": 465 if tls == "tls" else 587,
                     "tls": tls, "verificarCertificado": True, "remitente": "origen@upm.es",
                     "usuario": "origen@upm.es", "contrasena": "clave-privada"},
        })
        cuerpo = json.dumps({"destinatario": "destino@upm.es", "token": "x" * 43}).encode()
        solicitud.headers.get.side_effect = {"Authorization": "Bearer prueba", "Content-Length": str(len(cuerpo))}.get
        solicitud.headers.get_content_type.return_value = "application/json"
        solicitud.rfile = io.BytesIO(cuerpo)
        return solicitud

    @patch("correo_local.descontar_cuota", return_value=True)
    def test_entrega_smtp_aceptada(self, cuota):
        solicitud = self.solicitud_correo()
        with patch("correo_local.smtplib.SMTP") as smtp, self.assertLogs("correo_local") as registro:
            Solicitud.do_POST(solicitud)
        cuota.assert_called_once()
        smtp.return_value.starttls.assert_called_once()
        smtp.return_value.login.assert_called_once()
        smtp.return_value.send_message.assert_called_once()
        solicitud.responder.assert_called_once_with(204)
        self.assertIn("aceptado por SMTP", registro.output[0])

    @patch("correo_local.descontar_cuota", return_value=True)
    def test_diagnostico_smtp_sin_datos_privados(self, cuota):
        privado = "clave-privada destino@upm.es " + "x" * 43
        for paso, error, etapa, detalle in [
            ("SMTP", TimeoutError(privado), "conexión", "tiempo de espera agotado"),
            ("SMTP_SSL", ssl.SSLCertVerificationError(privado), "conexión TLS directa", "certificado"),
            ("starttls", smtplib.SMTPServerDisconnected(privado), "negociación STARTTLS", "SMTPServerDisconnected"),
            ("login", smtplib.SMTPAuthenticationError(535, privado.encode()), "autenticación", "código 535"),
            ("send_message", smtplib.SMTPRecipientsRefused({"destino@upm.es": (550, privado.encode())}),
             "entrega", "código 550"),
            ("__exit__", smtplib.SMTPResponseException(421, privado.encode()), "cierre", "código 421"),
        ]:
            with self.subTest(paso=paso), patch("correo_local.smtplib.SMTP") as smtp, \
                    patch("correo_local.smtplib.SMTP_SSL") as directo:
                solicitud = self.solicitud_correo("tls" if paso == "SMTP_SSL" else "starttls")
                fallo = {"SMTP": smtp, "SMTP_SSL": directo}.get(paso)
                if fallo is None:
                    fallo = getattr(smtp.return_value, paso)
                fallo.side_effect = error
                with self.assertLogs("correo_local", level="WARNING") as registro:
                    Solicitud.do_POST(solicitud)
                cuota.assert_called()
                solicitud.responder.assert_called_once_with(503)
                salida = " ".join(registro.output)
                self.assertIn(etapa, salida)
                self.assertIn(detalle, salida)
                for dato in privado.split() + ["origen@upm.es"]:
                    self.assertNotIn(dato, salida)

    def test_json_invalido_indica_posicion_sin_mostrar_contenido(self):
        solicitud = self.solicitud_correo()
        solicitud.server.configuracion.read_text.return_value = '{\n"contrasena": privada}'
        with self.assertLogs("correo_local", level="WARNING") as registro:
            Solicitud.do_POST(solicitud)
        solicitud.responder.assert_called_once_with(503)
        self.assertIn("línea 2, columna", registro.output[0])
        self.assertNotIn("privada", registro.output[0])

    def test_mysql_consulta_la_cuenta_en_cada_solicitud(self):
        config = {"cuentasMySQL": {"base": "dlsiis_correo", "usuario": "proxy", "contrasena": "clave-prueba"}}
        correo = "docente.pruebas@upm.es"
        driver = Mock()
        cursor = driver.connect.return_value.cursor.return_value
        cursor.fetchone.side_effect = [(1,), None]
        with patch.dict("sys.modules", {"MySQLdb": driver}):
            self.assertEqual(resolver_destino(config, correo), correo)
            self.assertIsNone(resolver_destino(config, correo))
            self.assertIsNone(resolver_destino(config, "cuenta@example.org"))
            with self.assertRaises(ValueError):
                resolver_destino({**config, "destinatariosPermitidos": [correo]}, correo)
        cursor.execute.assert_called_with("SELECT 1 FROM cuentas_activas WHERE email = %s LIMIT 1", (correo,))
        self.assertEqual(driver.connect.call_count, 2)

    def test_mysql_fallido_no_autoriza_envios(self):
        config = {"cuentasMySQL": {"base": "dlsiis_correo", "usuario": "proxy", "contrasena": "clave-prueba"}}
        driver = Mock(Error=RuntimeError)
        driver.connect.side_effect = RuntimeError
        with patch.dict("sys.modules", {"MySQLdb": driver}), self.assertRaises(ErrorDirectorioCorreo):
            resolver_destino(config, "docente.pruebas@upm.es")

    def test_entrega_real_de_prueba_solo_al_buzon_configurado(self):
        config = {"entorno": "pruebas", "destinoPruebas": "pruebas@example.org",
                  "destinatariosPermitidos": ["pruebas@example.org"],
                  "cuentasPruebaPermitidas": ["docente.pruebas@upm.es"]}
        self.assertEqual(resolver_destino(config, "docente.pruebas@upm.es"), "pruebas@example.org")
        self.assertIsNone(resolver_destino(config, "docente.ordinario@upm.es"))
        with self.assertRaises(ValueError):
            resolver_destino({**config, "entorno": "produccion"}, "docente.pruebas@upm.es")

    def test_cuotas_independientes_del_servicio_web(self):
        with tempfile.TemporaryDirectory(dir=settings.ROOT / "private") as carpeta:
            base = Path(carpeta) / "cuotas.sqlite3"
            self.assertTrue(descontar_cuota(base, "uno@upm.es", 2, 1))
            self.assertFalse(descontar_cuota(base, "uno@upm.es", 2, 1))
            self.assertTrue(descontar_cuota(base, "dos@upm.es", 2, 1))
            self.assertFalse(descontar_cuota(base, "tres@upm.es", 2, 1))

    def test_plantilla_fija_usa_fragmento_en_origen_configurado(self):
        token = secrets.token_urlsafe(32)
        origen = "https://pruebas.example.org/gestion"
        email = mensaje(origen, "origen@upm.es", "destino@upm.es", token)
        enlace = f"{origen}/acceso/confirmar/#token={token}"
        self.assertEqual(email["To"], "destino@upm.es")
        self.assertIn(enlace.encode(), email.as_bytes().splitlines())
        self.assertIn(enlace, email.get_body(("plain",)).get_content().splitlines())
        self.assertIn(f'href="{enlace}"', email.get_body(("html",)).get_content())
