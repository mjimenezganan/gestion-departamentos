import io
import json

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Asignatura, Curso, DocenteCurso, FaseCurso, FusionDeClase, MatriculaEnClase, Persona, Titulacion


class APIPublica(TestCase):
    @classmethod
    def setUpTestData(cls):
        archivo = settings.ROOT / "examples" / "backup-prueba-completo.zip"
        call_command("restaurar_copia_inicial", str(archivo), stdout=io.StringIO())
        cls.profesor = "docente.pruebas"
        cls.redes = "10DE:DE101"
        cls.pars = "10DP:DE201"
        cls.curso = Curso.objects.get(pk=2027)

    def consultar(self, nombre, *args, **consulta):
        return self.client.get(reverse(f"api_{nombre}", args=args), consulta)

    def test_profesorado_tutorias_y_curso_no_dependen_de_la_sesion(self):
        sesion = self.client.session
        sesion["curso"] = 2025
        sesion.save()
        respuesta = self.consultar("profesores")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.headers["Access-Control-Allow-Origin"], "*")
        self.assertIn("no-store", respuesta.headers["Cache-Control"])
        self.assertEqual(respuesta.json()["curso"], "202728")
        self.assertEqual([fila["id"] for fila in respuesta.json()["profesores"]],
                         ["direccion.pruebas", self.profesor, "predoctoral.pruebas", "secretaria.pruebas"])
        profesor = self.consultar("profesor", self.profesor).json()["profesor"]
        self.assertEqual(set(profesor), {"id", "nombre", "apellidos", "tutorias"})
        self.assertEqual(profesor["tutorias"], [
            {"dia": 2, "inicio": "10:00", "fin": "13:00"}, {"dia": 4, "inicio": "10:00", "fin": "13:00"},
        ])
        self.assertEqual(self.consultar("profesor", "ptgas.pruebas").status_code, 404)
        self.assertEqual(self.consultar("profesor", "baja.gestion.docencia.pruebas").status_code, 404)
        self.assertEqual(self.consultar("profesores", curso="202526").json()["curso"], "202526")
        self.assertEqual(self.consultar("profesores", curso="202628").json()["error"], "curso_invalido")
        self.assertEqual(self.consultar("profesores", curso="202829").json()["error"], "curso_no_encontrado")
        self.assertEqual(self.client.post(reverse("api_profesores")).status_code, 405)
        self.assertEqual(self.client.head(reverse("api_profesores")).headers["Allow"], "GET")

    def test_catalogo_filtra_departamento_y_estado_y_distingue_codigos_repetidos(self):
        grado = Titulacion.objects.get(curso=self.curso, codigo="10DE")
        pars = Titulacion.objects.get(curso=self.curso, codigo="10DP")
        ignorada = Titulacion.objects.create(curso=self.curso, codigo="IGN", ignorada=True)
        for plan, codigo, opciones in (
            (pars, "DE101", {"coordinada": False, "departamento_responsable": "D520", "departamentos_participantes": ["D470"]}),
            (grado, "BAJA", {"borrada": True}),
            (grado, "SIN-REPORTE", {"reporte_docencia_habilitado": False}),
            (grado, "AJENA", {"departamento_responsable": "D520"}),
            (ignorada, "IGN", {}),
        ):
            Asignatura.objects.create(titulacion=plan, codigo=codigo, nombre=codigo, **opciones)
        fichas = self.consultar("asignaturas").json()["asignaturas"]
        self.assertEqual({ficha["id"] for ficha in fichas}, {"10DE:DE101", "10DE:DE103", "10DE:DE401",
                                                           "10DP:DE101", self.pars, "09DE:DE301"})
        ficha = self.consultar("asignatura", self.redes).json()["asignatura"]
        self.assertEqual((ficha["ects"], ficha["curso_plan"], ficha["titulacion"]["id"]), (6, "3", "10DE"))
        self.assertEqual(self.consultar("asignatura", "10DE:SIN-REPORTE").status_code, 404)
        filtradas = self.consultar("asignaturas", titulacion="10DP").json()["asignaturas"]
        self.assertEqual({ficha["id"] for ficha in filtradas}, {"10DP:DE101", self.pars})
        plan = self.consultar("titulacion", "10DP").json()["titulacion"]
        self.assertEqual(plan["asignaturas"], filtradas)
        self.assertEqual(self.consultar("asignaturas_de_titulacion", "10DP").json()["asignaturas"], filtradas)
        self.assertEqual(self.consultar("titulacion", "IGN").status_code, 404)

    def test_docencia_incluye_uniones_y_fusiones_solo_del_profesorado_publicado(self):
        grupo = FusionDeClase.objects.get(origen__curso=self.curso).origen
        plan = Titulacion.objects.get(curso=self.curso, codigo="10DE")
        compartida = Asignatura.objects.create(
            titulacion=plan, codigo="DE499", nombre="Asignatura fusionada",
            imparticion={"1S": [{"codigo_grupo": "G"}]},
        )
        MatriculaEnClase.objects.create(clase=grupo, asignatura=compartida, periodo="1S", codigo="G")
        fichas = self.consultar("asignaturas_de_profesor", "secretaria.pruebas").json()["asignaturas"]
        self.assertEqual({ficha["id"] for ficha in fichas}, {self.redes, self.pars, "10DE:DE401", "10DE:DE499", "09DE:DE301"})
        profesores = self.consultar("profesores_de_asignatura", "10DE:DE499").json()["profesores"]
        self.assertEqual({p["id"] for p in profesores}, {self.profesor, "secretaria.pruebas"})
        titulacion = self.consultar("profesores_de_titulacion", "10DE").json()["profesores"]
        self.assertEqual({p["id"] for p in titulacion}, {self.profesor, "secretaria.pruebas", "direccion.pruebas"})
        self.assertEqual(self.consultar("profesores_de_titulaciones", titulacion="10DE").json()["profesores"], titulacion)
        Asignatura.objects.filter(pk=compartida.pk).update(imparticion={"1S": [{"codigo_grupo": "G", "excluido": True}]})
        self.assertEqual(self.consultar("profesores_de_asignatura", "10DE:DE499").json()["profesores"], [])

    def test_permiso_unico_editable_en_todas_las_fases_y_reservado_a_direccion(self):
        fases = dict(FaseCurso.objects.values_list("codigo", "publicar_api"))
        self.assertEqual(fases, {"edicion-asignaturas": False, "definicion-coordinadores": False,
                                 "carga-docente": True, "solo-lectura": True})
        fase = FaseCurso.objects.get(pk=FaseCurso.DEFINICION_COORDINADORES)
        url = reverse("editar_fase", args=[fase.pk])
        datos = {"nombre": fase.nombre, "orden": fase.orden, "publicar_api": "on"}
        self.client.force_login(Persona.objects.get(email=f"{self.profesor}@upm.es"))
        self.assertEqual(self.client.post(url, datos).status_code, 403)

        self.client.force_login(Persona.objects.get(email="direccion.pruebas@upm.es"))
        for codigo in fases:
            vista = self.client.get(reverse("editar_fase", args=[codigo]))
            self.assertContains(vista, 'name="publicar_api"', count=1)
            self.assertContains(vista, f'href="{reverse("api_documentacion")}"')
            self.assertContains(vista, f'href="{reverse("api_base")}"')
            self.assertFalse(vista.context["form"].fields["publicar_api"].disabled)
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        for recurso in ("profesores", "asignaturas", "titulaciones"):
            self.assertEqual(self.consultar(recurso, curso="202627").status_code, 200)
        profesor = self.consultar("profesor", self.profesor, curso="202627").json()["profesor"]
        self.assertIn("tutorias", profesor)
        datos.pop("publicar_api")
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        for recurso in ("profesores", "asignaturas", "titulaciones"):
            self.assertEqual(self.consultar(recurso, curso="202627").json()["error"], "curso_no_publicado")

    def test_api_elige_el_ultimo_curso_con_el_permiso_activo(self):
        Curso.objects.create(pk=2028, fase_id=FaseCurso.EDICION_INICIAL)
        for ruta in ("profesores", "asignaturas", "titulaciones"):
            self.assertEqual(self.consultar(ruta).json()["curso"], "202728")
            self.assertEqual(self.consultar(ruta, curso="202829").json()["error"], "curso_no_publicado")
        FaseCurso.objects.filter(pk=self.curso.fase_id).update(publicar_api=False)
        self.assertEqual(self.consultar("profesor", self.profesor).json()["curso"], "202526")
        FaseCurso.objects.update(publicar_api=False)
        self.assertEqual(self.consultar("profesores").json()["error"], "curso_no_publicado")

    def test_el_curso_historico_utiliza_la_adscripcion_de_ese_curso(self):
        persona = Persona.objects.get(email=f"{self.profesor}@upm.es")
        Persona.objects.filter(pk=persona.pk).update(is_active=False)
        self.assertEqual(self.consultar("profesor", self.profesor).status_code, 404)
        self.assertEqual(self.consultar("profesor", self.profesor, curso="202526").status_code, 200)
        DocenteCurso.objects.filter(curso_id=2025, persona=persona).update(activo=False)
        self.assertEqual(self.consultar("profesor", self.profesor, curso="202526").status_code, 404)

    def test_openapi_esta_disponible_sin_iniciar_sesion(self):
        respuesta = self.consultar("openapi")
        self.assertEqual(respuesta.status_code, 200)
        contrato = json.loads(b"".join(respuesta.streaming_content))
        self.assertEqual(contrato["openapi"], "3.1.1")
        self.assertIn("/profesores/{id_profesor}/asignaturas", contrato["paths"])
        self.assertIn("/asignaturas/{id_asignatura}/profesores", contrato["paths"])
        self.assertIn("/titulaciones/{id_titulacion}/profesores", contrato["paths"])
        self.assertTrue(all(set(metodos) == {"get"} for metodos in contrato["paths"].values()))
        pagina = self.consultar("documentacion")
        self.assertContains(pagina, reverse("api_openapi"))
        self.assertContains(pagina, "/profesores/{id_profesor}/asignaturas")
        self.assertContains(pagina, "GET")
        self.assertContains(pagina, "202728")

    def test_endpoint_base_enlaza_a_los_recursos_sin_publicar_datos_del_curso(self):
        FaseCurso.objects.update(publicar_api=False)
        respuesta = self.consultar("base")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json(), {ruta: reverse(f"api_{ruta}") for ruta in (
            "documentacion", "openapi", "profesores", "asignaturas", "titulaciones",
        )})
