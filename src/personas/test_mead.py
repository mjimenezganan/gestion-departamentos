from datetime import date
from decimal import Decimal
from importlib import import_module
from io import StringIO

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .dedicacion import dedicacion, horas_tft
from .mead_catalogo import AYUDANTE_DOCTOR, PREDOCTORAL, PREDOCTORAL_ANTERIOR, maximos_iniciales
from .models import Cargo, Categoria, ConfiguracionGeneral, Curso, Nombramiento, PeriodoCategoria, Persona, Trabajo


class PruebasMEAD(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_personas", str(settings.ROOT / "src/operacion/personas-pruebas.json"), stdout=StringIO())
        cls.admin = Persona.objects.get(username="direccion.pruebas@upm.es")
        cls.docente = Persona.objects.get(username="docente.pruebas@upm.es")
        Nombramiento.objects.filter(persona=cls.docente).delete()
        cls.curso = Curso.objects.get_or_create(inicio=2023)[0]

    def ficha(self):
        return dedicacion(self.docente, self.curso, ConfiguracionGeneral(modalidad_tft="real"),
                          self.docente.periodocategoria_set.all(),
                          self.docente.nombramiento_set.all())

    def test_tramos(self):
        for ects, ponderado in [(60, "60"), (66, "64.8"), (84, "79.2"), (120, "97.2"), (121, "97.3")]:
            self.assertEqual(horas_tft(ects), Decimal(ponderado) / 24)

    def test_aniversario_cambio_y_bisiesto(self):
        PeriodoCategoria.objects.filter(persona=self.docente).update(
            categoria=Categoria.objects.get(nombre=AYUDANTE_DOCTOR + " (LOU)"),
            inicio=date(2022, 1, 1), fin=date(2024, 8, 30))
        PeriodoCategoria.objects.create(persona=self.docente, inicio=date(2024, 8, 31),
                                        categoria=Categoria.objects.get(maximo=12))
        Nombramiento.objects.create(persona=self.docente, cargo_id="coordinador_pie", inicio=date(2024, 8, 31))
        self.assertEqual(self.ficha()["bruto"], Decimal(122 * 6 + 243 * 8 + 12) / 366)
        self.assertEqual(self.ficha()["gestion"], Decimal("0.5") / 366)

    def test_tesis(self):
        for i in range(6):
            Trabajo.objects.create(curso=self.curso, tutor=self.docente, modalidad="tesis", alumno=str(i))
        self.assertEqual(self.ficha()["gestion"], Decimal("0.5"))

    def test_tutorias_predoctorales(self):
        for nombre in ("L.D. PREDOCT. INI. CARRERA DOC", "PREDOCTORAL DE INICIO A LA CARRERA DOCENTE"):
            with self.subTest(nombre=nombre):
                figura = Categoria(nombre=nombre, maximo=maximos_iniciales(nombre)[0])
                self.assertEqual(figura.horas_tutorias, 4)
                figura.tutorias = 5
                self.assertEqual(figura.horas_tutorias, 5)
                self.assertEqual(figura.maximo, 2)
        self.assertEqual(Categoria(nombre=AYUDANTE_DOCTOR + " (LOSU)").horas_tutorias, 6)

    def test_fusion_predoctorales_conserva_contratos_y_configuracion(self):
        unificar = import_module("personas.migrations.0041_unificar_predoctorales").unificar
        corta = Categoria.objects.get(nombre=PREDOCTORAL)
        corta.tutorias = 3
        corta.save()
        larga = Categoria.objects.create(nombre=PREDOCTORAL_ANTERIOR, maximo=2)
        periodo = self.docente.periodocategoria_set.get()
        PeriodoCategoria.objects.filter(pk=periodo.pk).update(categoria=larga, fin=date(2023, 8, 31))
        actual = PeriodoCategoria.objects.create(persona=self.docente, categoria=larga, inicio=date(2023, 9, 1))
        unificar(apps, connection.schema_editor())
        self.assertFalse(Categoria.objects.filter(pk=larga.pk).exists())
        periodo.refresh_from_db()
        actual.refresh_from_db()
        self.assertEqual((periodo.categoria_id, periodo.fin), (corta.pk, date(2023, 8, 31)))
        self.assertEqual((actual.categoria_id, actual.categoria.tutorias), (corta.pk, 3))
        corta.nombre = PREDOCTORAL_ANTERIOR
        corta.save()
        unificar(apps, connection.schema_editor())
        self.assertEqual(Categoria.objects.get(nombre=PREDOCTORAL).pk, corta.pk)

    def test_copia_con_ambas_figuras_predoctorales(self):
        from .restauracion import categorias_de_copia
        antigua = {"id": 11, "nombre": PREDOCTORAL_ANTERIOR, "maximo": 2, "tutorias": 6}
        corta = {**antigua, "id": 5, "nombre": PREDOCTORAL, "tutorias": 3}
        for filas, horas in (([antigua], 6), ([antigua, corta], 3), ([corta, antigua], 3)):
            self.assertEqual(categorias_de_copia(filas), {PREDOCTORAL})
            self.assertEqual(Categoria.objects.get(nombre=PREDOCTORAL).tutorias, horas)
            self.assertFalse(Categoria.objects.filter(nombre=PREDOCTORAL_ANTERIOR).exists())

    def test_alta_edicion_y_borrado_de_figura(self):
        url = reverse("capacidad")
        volver = url + "#figuras"
        alta = {"nueva_figura": "1", "nombre": "Profesora visitante"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(url, alta).status_code, 403)
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(url, alta), volver)
        figura = Categoria.objects.get(nombre=alta["nombre"])
        self.assertEqual((figura.maximo, figura.horas_tutorias), (8, 6))
        self.assertEqual(self.client.post(url, {**alta, "nombre": PREDOCTORAL_ANTERIOR}).status_code, 200)
        self.assertFalse(Categoria.objects.filter(nombre=PREDOCTORAL_ANTERIOR).exists())
        datos = {"figura": figura.pk, "maximo": "6.5", "tras_dos": "8", "tutorias": "4"}
        self.assertRedirects(self.client.post(url, datos), volver)
        self.assertEqual(self.client.post(url, {**datos, "maximo": "7", "tutorias": "-1"}).status_code, 200)
        figura.refresh_from_db()
        self.assertEqual((figura.maximo, figura.tras_dos, figura.tutorias), (Decimal("6.5"), 8, 4))
        borrar = {"borrar_figura": figura.pk}
        self.assertContains(self.client.post(url, borrar), "Eliminar figura de profesorado")
        self.assertTrue(Categoria.objects.filter(pk=figura.pk).exists())
        self.assertRedirects(self.client.post(url, {**borrar, "confirmar": "1"}), volver)
        self.assertFalse(Categoria.objects.filter(pk=figura.pk).exists())

    def test_figura_con_contrato_historico_protegida(self):
        periodo = self.docente.periodocategoria_set.get()
        periodo.fin = date(2020, 8, 31)
        periodo.save()
        datos = {"borrar_figura": periodo.categoria_id, "confirmar": "1"}
        self.client.force_login(self.docente)
        self.assertEqual(self.client.post(reverse("capacidad"), datos).status_code, 403)
        self.client.force_login(self.admin)
        pagina = self.client.post(reverse("capacidad"), datos, follow=True)
        self.assertContains(pagina, "contratos actuales o históricos")
        periodo.refresh_from_db()
        self.assertEqual(periodo.categoria_id, datos["borrar_figura"])

    def test_configurar(self):
        url = reverse("capacidad")
        self.client.force_login(self.docente)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), "Máximo tras 24 meses")
        self.assertRedirects(self.client.post(url, dict(codigo="nuevo", nombre="Nuevo", reduccion=2, limite=1)), url)
        self.assertEqual(Cargo.objects.get(pk="nuevo").limite, 1)

    def entrar(self, actor):
        self.client.force_login(actor)
        sesion = self.client.session
        sesion["curso"] = self.curso.pk
        sesion.save()
        return reverse("trabajos")

    def test_importar_y_asociar(self):
        url = self.entrar(self.admin)
        nombre = self.docente.get_full_name()
        cabecera = "Alumno\tTítulo proyecto\tDirector\tCodirector\tSuma\tCréd.\tPonderación: suma*créd/12\n"
        fila = f"Estudiante\tTítulo\t{nombre}\tOtra persona\t0.50\t12\t0.50\n"
        datos = dict(curso=2023, modo="upm", accion="importar", texto=cabecera + fila * 2)
        for _ in range(2):
            self.assertRedirects(self.client.post(url, datos), url)
        t = Trabajo.objects.get()
        self.assertEqual(t.tutor, self.docente)
        self.assertIsNone(t.cotutor)
        self.assertEqual(t.parte, 6)
        self.assertContains(self.client.get(url + f"?editar={t.pk}"), "Otra persona")
        respuesta = self.client.post(url + f"?editar={t.pk}", dict(
            curso=2023, modo="upm", accion="guardar", alumno=t.alumno, titulo=t.titulo, director=nombre,
            codirector=t.codirector, tutor=t.tutor_id, cotutor=self.admin.pk, ects=12))
        self.assertRedirects(respuesta, url)
        t.refresh_from_db()
        self.assertEqual(t.cotutor, self.admin)
        self.curso.fase.ver_tft = True
        self.curso.fase.save()
        self.entrar(self.docente)
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.assertEqual(self.client.get(url).context["resumen"], [(self.docente, 6, Decimal("0.25"))])

    def test_solicitud_aprobacion_y_bloqueo(self):
        from .models import Titulacion
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"modalidad_tft": "real"})
        Titulacion.objects.create(curso=self.curso, codigo="01", acronimo="G", nombre="Grado")
        url = self.entrar(self.docente)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.curso.fase.ver_tft = True
        self.curso.fase.save()
        self.assertEqual(self.client.get(url + "?tesis=1").status_code, 403)
        datos = dict(curso=2023, modo="real", accion="guardar", alumno="Alumno", titulacion="01", ects=12,
                     tutor=self.admin.pk)
        self.assertRedirects(self.client.post(url + "?editar=nuevo", datos), url)
        t = Trabajo.objects.get()
        self.assertEqual(t.tutor, self.docente)
        self.assertEqual(self.ficha()["carga"]["tft"], 0)
        otro = Trabajo.objects.create(curso=self.curso, modalidad="real", alumno="Privado", tutor=self.admin,
                                      titulacion="01", ects=6)
        self.assertNotContains(self.client.get(url), "Privado")
        cambios = dict(curso=2023, modo="real", accion="aprobar", todos="1")
        self.assertEqual(self.client.post(url, cambios).status_code, 403)
        self.entrar(self.admin)
        filtro = url + f"?profesor={self.docente.pk}&plan=01"
        revision = self.client.post(filtro, cambios)
        self.assertContains(revision, "Confirmar")
        self.assertNotContains(revision, "Privado")
        self.assertRedirects(self.client.post(filtro, {**cambios, "confirmacion_lote": revision.context["firma"]}), filtro)
        self.assertEqual(self.ficha()["carga"]["tft"], Decimal("0.5"))
        otro.refresh_from_db()
        self.assertFalse(otro.aprobado)
        cambios = dict(curso=2023, modo="real", accion="ausente", id=t.pk, confirmar="1")
        self.assertRedirects(self.client.post(url, cambios), url)
        self.assertEqual(self.ficha()["carga"]["tft"], 0)
        self.entrar(self.docente)
        self.assertEqual(self.client.post(url, {**cambios, "accion": "presentado"}).status_code, 403)
        self.assertEqual(self.client.post(url + f"?editar={t.pk}", datos).status_code, 403)

    def test_finalizacion_por_lote(self):
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"modalidad_tft": "real"})
        t = Trabajo.objects.create(curso=self.curso, modalidad="real", tutor=self.docente, alumno="Alumno", ects=12)
        url = self.entrar(self.admin)
        datos = dict(curso=2023, modo="real", accion="finalizar", seleccion=t.pk)
        self.assertRedirects(self.client.post(url, datos), url)
        t.aprobado = True
        t.save()
        firma = self.client.post(url, datos).context["firma"]
        t.ects = 6
        t.save()
        self.assertRedirects(self.client.post(url, dict(datos, confirmacion_lote=firma)), url)
        t.refresh_from_db()
        self.assertFalse(t.finalizado)
        firma = self.client.post(url, datos).context["firma"]
        self.curso.fase.ver_tft = True
        self.curso.fase.save()
        self.entrar(self.docente)
        self.assertEqual(self.client.post(url, dict(datos, confirmacion_lote=firma)).status_code, 403)
        self.entrar(self.admin)
        self.assertRedirects(self.client.post(url, dict(datos, confirmacion_lote=firma)), url)
        self.assertContains(self.client.get(url + "?estado=finalizado"), "Alumno")
        t.refresh_from_db()
        self.assertTrue(t.finalizado)
        self.assertEqual(self.ficha()["carga"]["tft"], Decimal("0.25"))
        self.assertEqual(self.client.get(url + f"?editar={t.pk}").status_code, 403)
        self.assertEqual(self.client.post(url, dict(datos, accion="ausente", id=t.pk)).status_code, 403)

    def test_titulos_y_ayuda_de_trabajos(self):
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"modalidad_tft": "real"})
        url = self.entrar(self.admin)
        trabajos = self.client.get(url)
        self.assertContains(trabajos, "<h1>TFTs y tesis</h1>")
        self.assertContains(trabajos, 'data-detalle-catalogo="Los aprobados computan salvo si se marcan como no presentados.')
        self.assertNotContains(trabajos, '<p class="detalle-mead">Solo cuentan')
        tesis = self.client.get(url + "?tesis=1")
        self.assertContains(tesis, ">Tutorías de tesis</h2>")
        self.assertNotContains(tesis, "tesis por doctorando</h2>")

    def test_tutela_manual(self):
        url = self.entrar(self.admin) + "?tesis=1"
        datos = dict(curso=2023, modo="tesis", accion="guardar", alumno="Doctorando", tutor=self.docente.pk)
        self.assertRedirects(self.client.post(url + "&editar=nuevo", datos), url)
        self.assertEqual(self.ficha()["gestion"], Decimal("0.1"))

    def test_clasificar_contrato_sin_presuponer_regimen(self):
        pendiente = Categoria.objects.create(nombre=AYUDANTE_DOCTOR)
        figura = self.docente.periodocategoria_set.get()
        figura.categoria = pendiente
        figura.save()
        self.entrar(self.docente)
        respuesta = self.client.get(reverse("mi_ficha"))
        self.assertContains(respuesta, "Régimen LOU o LOSU pendiente")
        self.assertNotContains(respuesta, reverse("trabajos"))
        self.entrar(self.admin)
        enlace = reverse("periodo", args=[self.docente.pk, "figura", figura.pk])
        self.assertContains(self.client.get(reverse("capacidad")), enlace)
        self.client.post(reverse("capacidad"), {"figura": pendiente.pk, "tutorias": "5", "maximo": "25"})
        pendiente.refresh_from_db()
        self.assertEqual((pendiente.maximo, pendiente.tutorias), (8, 5))
        categoria = Categoria.objects.get(nombre=AYUDANTE_DOCTOR + " (LOSU)")
        self.assertEqual(self.client.post(enlace, {"categoria": categoria.pk}).status_code, 302)
        self.assertEqual(self.ficha()["capacidad"], 6)

    def test_error_de_importacion_no_deja_filas_parciales(self):
        from .tft_apolo import importar_apolo
        texto = ("Alumno\tTítulo proyecto\tDirector\tCodirector\tSuma\tCréd.\tPonderación\n"
                 "Una\tProyecto\tDocente\t\t1\t12\t1\nOtra\tTítulo\tDocente\t\t1\t-1\t0\n")
        with self.assertRaises(ValueError):
            importar_apolo(self.curso, texto)
        self.assertFalse(Trabajo.objects.exists())

    def test_direccion_solapada_no_traspasa_permisos(self):
        from .models import Responsabilidad
        self.entrar(self.admin)
        cargo = Responsabilidad.Tipo.DIRECCION
        enlace = reverse("nuevo_periodo", args=[self.docente.pk, "cargo"])
        datos = {"cargo": cargo, "inicio": "2023-01-01", "mandato": "on"}
        self.assertRedirects(self.client.post(enlace, datos), reverse("editar", args=[self.docente.pk]))
        fila = self.docente.nombramiento_set.get()
        self.assertFalse(fila.mandato)
        ficha = self.client.get(reverse("editar", args=[self.docente.pk]))
        self.assertContains(ficha, "Solape de cargos (1)")
        self.assertContains(ficha, self.admin.get_full_name())
        self.assertFalse(self.docente.dirige)
        self.assertTrue(self.admin.dirige)
        self.assertEqual(self.ficha()["gestion"], 3)
        editar = reverse("periodo", args=[self.docente.pk, "cargo", fila.pk])
        self.assertEqual(self.client.post(editar, {"accion": "borrar", "confirmar": "1"}).status_code, 302)
        self.assertFalse(self.docente.nombramiento_set.exists())

    def test_solapes_inclusivos_sin_duplicar_reduccion(self):
        self.entrar(self.admin)
        alta = reverse("nuevo_periodo", args=[self.docente.pk, "cargo"])
        ficha = reverse("editar", args=[self.docente.pk])
        for fechas in ({"fin": "2024-02-29"}, {"inicio": "2024-02-29"}):
            self.assertRedirects(self.client.post(alta, {"cargo": "coordinador_pie", **fechas}), ficha)
        respuesta = self.client.get(ficha)
        self.assertContains(respuesta, "Solape de cargos (1)", count=2)
        self.assertContains(respuesta, "29/02/2024 – 29/02/2024", count=2)
        self.assertEqual(self.ficha()["gestion"], Decimal("0.5"))
        self.assertRedirects(self.client.post(alta, {"cargo": "vicerrector"}), ficha)
        self.assertContains(self.client.get(ficha), "Solape de cargos (2)", count=3)
        self.assertEqual(self.ficha()["gestion"], Decimal("5.5"))
        self.assertContains(self.client.post(alta, {
            "cargo": "vicerrector", "inicio": "2024-03-01", "fin": "2024-02-29",
        }), "El fin no puede ser anterior")

    def test_ficha_con_gestion_y_dos_trabajos_de_apolo(self):
        Nombramiento.objects.create(persona=self.docente, cargo_id="director_departamento")
        for alumno in ("Uno", "Dos"):
            Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=self.docente, alumno=alumno, ects=18)
        for actor, url in [(self.docente, reverse("mi_ficha")), (self.admin, reverse("editar", args=[self.docente.pk]))]:
            self.entrar(actor)
            respuesta = self.client.get(url)
            self.assertContains(respuesta, "5 h/semana · 150 h/curso")
            self.assertContains(respuesta, "Apolo · 36 ECTS ponderados")
            self.assertContains(respuesta, "1,5 h/semana · 45 h/curso")
            self.assertNotContains(respuesta, "Saldo tras TFT")
            self.assertContains(respuesta, 'class="panel listado historial"', count=4)
            self.assertFalse(any("TFT" in f["motivo"] for f in respuesta.context["dedicacion"]["filas"]))

    def test_resumen_independiente_por_profesor_y_ects_efectivos(self):
        url = self.entrar(self.admin)
        for persona, ects in [(self.admin, 66), (self.docente, 9)]:
            Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=persona, director="Texto original",
                                    alumno=str(persona.pk), ects=ects)
        respuesta = self.client.get(url, {"orden": "-ects", "profesor": self.docente.pk})
        self.assertEqual(respuesta.context["resumen"][0], (self.admin, 66, Decimal("2.7")))
        self.assertContains(respuesta, "<td>64,8</td>")
        self.assertContains(respuesta, '<small class="nombre-apolo">Texto original</small>', count=1)
        self.assertContains(respuesta, 'aria-label="Editar trabajo de ')
        self.assertContains(respuesta, "Importar de Apolo")
        respuesta = self.client.get(url, {"profesor_resumen": self.docente.pk})
        self.assertEqual(respuesta.context["resumen"], [(self.docente, 9, Decimal("0.375"))])
        self.assertEqual(len(respuesta.context["filas"]), 2)
        self.assertEqual(self.client.get(url, {"orden": "ects"}).context["resumen"][-1][0], self.admin)
        nombres = [p.pk for p, *_ in self.client.get(url, {"orden": "profesor"}).context["resumen"]]
        inverso = [p.pk for p, *_ in self.client.get(url, {"orden": "-profesor"}).context["resumen"]]
        self.assertEqual(nombres, inverso[::-1])

    def test_busquedas_independientes_de_tft_sin_tildes(self):
        url = self.entrar(self.admin)
        trabajo = Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=self.docente,
                                         cotutor=self.admin, alumno="Ejemplo", ects=12)
        Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=self.docente, alumno="Otro", ects=6)
        respuesta = self.client.get(url, {"profesor": "pruebas direccion", "profesor_resumen": "docen"})
        self.assertEqual(list(respuesta.context["filas"]), [trabajo])
        self.assertEqual(respuesta.context["resumen"], [(self.docente, 12, Decimal("0.5"))])
        self.assertContains(respuesta, 'placeholder="Nombre o apellidos"', count=2)
        self.assertContains(respuesta, 'data-filtros="resultados-trabajos"')
        self.assertContains(respuesta, 'data-filtros="resultados-resumen"')
        self.assertContains(respuesta, 'data-detalle-catalogo="El resumen incluye')
        self.assertContains(respuesta, '>Resumen anual por profesor</h2>')
        self.assertNotContains(respuesta, "MEAD 2.13")
        for tabla in ("trabajos", "resumen"):
            filtros = respuesta.content.decode().split(f'data-filtros="resultados-{tabla}"')[1].split("</form>")[0]
            self.assertNotIn("<button", filtros.split("<noscript>")[0])

    def test_activar_reducciones_por_separado(self):
        for codigo in ("coordinador_pie", "participante_pie_financiacion_externa", "tutor_tesis_doctoral"):
            Nombramiento.objects.create(persona=self.docente, cargo_id=codigo)
        Trabajo.objects.create(curso=self.curso, modalidad="tesis", tutor=self.docente, alumno="Tesis")
        Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=self.docente, alumno="Trabajo", ects=12)
        self.entrar(self.docente)
        config = ConfiguracionGeneral.objects.get_or_create(pk=1)[0]

        def comprobar(gestion, tft):
            config.save()
            ficha = self.client.get(reverse("mi_ficha")).context["dedicacion"]
            self.assertEqual(ficha["gestion"], Decimal(gestion))
            self.assertEqual(ficha["carga"]["tft"], Decimal(tft))

        comprobar("1.6", "0.5")
        config.considerar_tesis = False
        comprobar("1.5", "0.5")
        config.considerar_coordinacion_pie = False
        comprobar("1", "0.5")
        config.considerar_tft = False
        config.considerar_participacion_pie = False
        comprobar("0", "0")
        config.considerar_tft = config.considerar_tesis = True
        comprobar("0.1", "0.5")
        self.assertEqual(Trabajo.objects.count(), 2)

    def test_panel_repartos_y_permisos(self):
        from .models import DocenteCurso, GrupoClase, HorasDeClase
        url = reverse("panel_docente")
        self.entrar(self.docente)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.entrar(self.admin)
        self.assertContains(self.client.get(url), "No hay profesorado interno")
        config, _ = ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"modalidad_tft": "real"})
        personas = [self.admin, self.docente]
        Nombramiento.objects.filter(persona__in=personas).delete()
        PeriodoCategoria.objects.filter(persona__in=personas).delete()
        for p, horas in zip(personas, (4, 8)):
            PeriodoCategoria.objects.create(persona=p, categoria=Categoria.objects.create(nombre=f"Prueba {horas}", maximo=horas))
            DocenteCurso.objects.create(curso=self.curso, persona=p, tipo="interno")
        cargo = Cargo.objects.create(codigo="prueba", nombre="Prueba", reduccion=2)
        Nombramiento.objects.create(persona=self.docente, cargo=cargo)
        clase = GrupoClase.objects.create(curso=self.curso, periodo="1S")
        persona = DocenteCurso.objects.get(persona=self.docente, curso=self.curso)
        HorasDeClase.objects.create(clase=clase, docente=persona, horas=45)
        for periodo, horas in (("2S", 36), ("A", 27), ("I", 27)):
            grupo = GrupoClase.objects.create(curso=self.curso, periodo=periodo)
            HorasDeClase.objects.create(clase=grupo, docente=persona, horas=horas)
        externo = DocenteCurso.objects.create(curso=self.curso, tipo="externo", nombre="Externo")
        HorasDeClase.objects.create(clase=clase, docente=externo, horas=20)
        Trabajo.objects.create(curso=self.curso, tutor=self.docente, alumno="Ejemplo", modalidad="real", aprobado=True, ects=12)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Proporcional · Referencia")
        self.assertEqual(respuesta.context["cantidad"], 2)
        self.assertEqual(respuesta.context["otras"], 20)
        totales = respuesta.context["totales"]
        self.assertEqual((totales["maxima"], totales["cargos"], totales["disponible"]), (360, 60, 300))
        self.assertEqual((totales["presenciales"], totales["tft"], totales["total"]), (135, 15, 150))
        filas = {f["persona"]: f for f in respuesta.context["filas"]}
        self.assertContains(respuesta, "Cobertura de la capacidad docente")
        self.assertEqual(filas[self.admin]["cobertura"], [0] * 5)
        self.assertEqual(filas[self.docente]["cobertura"], [25, 20, 30, Decimal(25) / 3, Decimal(250) / 3])
        self.assertEqual(filas[self.admin]["objetivo"], 60)
        self.assertEqual(filas[self.docente]["objetivo"], 90)
        self.assertEqual(filas[self.docente]["igual"], 45)
        config.reparto_docente = "igual"
        config.save()
        contexto = self.client.get(url, {"q": self.docente.first_name, "unidad": "semana"}).context
        self.assertEqual(contexto["totales"]["total"], 5)
        fila, = contexto["filas"]
        self.assertEqual(fila["diferencia"], Decimal("3.5"))
        self.assertEqual(fila["cobertura"], filas[self.docente]["cobertura"])
        DocenteCurso.objects.filter(persona=self.admin).update(activo=False)
        PeriodoCategoria.objects.filter(persona=self.docente).delete()
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.context["cantidad"], 1)
        self.assertContains(respuesta, "Sin capacidad disponible")
        self.assertIsNone(respuesta.context["filas"][0]["proporcional"])
        self.assertIsNone(respuesta.context["filas"][0]["cobertura"])

    def test_medias_y_filtros_del_panel(self):
        from .models import DocenteCurso, GrupoClase, GrupoDepartamento, HorasDeClase, UnidadDocente

        self.entrar(self.admin)
        url = reverse("panel_docente")
        unidad = UnidadDocente.objects.get(nombre="Programación")
        grupo = GrupoDepartamento.objects.get(nombre="Redes")
        Persona.objects.filter(pk=self.docente.pk).update(unidad_docente=unidad, grupo=grupo)
        Persona.objects.filter(pk=self.admin.pk).update(unidad_docente=unidad, grupo=None)
        for persona in (self.docente, self.admin):
            d = DocenteCurso.objects.create(curso=self.curso, persona=persona, tipo="interno")
            if persona == self.docente:
                clase = GrupoClase.objects.create(curso=self.curso, periodo="2S")
                HorasDeClase.objects.create(clase=clase, docente=d, horas=90)

        respuesta = self.client.get(url, {"grupo": grupo.pk})
        self.assertContains(respuesta, 'name="unidad_docente"')
        self.assertContains(respuesta, 'name="grupo"')
        self.assertContains(respuesta, 'data-detalle-catalogo="Cada porcentaje')
        self.assertContains(respuesta, 'data-detalle-catalogo="La diferencia')
        self.assertNotContains(respuesta, reverse("ficha_docente", args=[self.admin.pk]))
        self.assertContains(respuesta, reverse("ficha_docente", args=[self.docente.pk]), count=2)
        departamento, redes = respuesta.context["comparacion"]
        self.assertEqual((departamento["total"], redes["total"]), (45, 90))
        self.assertEqual(respuesta.context["totales"]["total"], 90)
        filtros = {"grupo": grupo.pk, "unidad_docente": unidad.pk, "unidad": "semana", "q": "nadie"}
        datos = self.client.get(url, filtros).context
        self.assertFalse(datos["filas"])
        self.assertEqual([m["total"] for m in datos["comparacion"]], [Decimal("1.5"), Decimal("1.5"), 3, 3])
        datos = self.client.get(url, {"unidad_docente": "sin"}).context
        self.assertFalse(datos["filas"])
        self.assertIsNone(datos["comparacion"][1]["total"])
        fila, = self.client.get(url, {"grupo": "sin"}).context["filas"]
        self.assertEqual(fila["persona"], self.admin)

    def test_general_selector_y_conservacion_de_fuente(self):
        self.entrar(self.admin)
        url = reverse("configurar_general")
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Cómo considerar carga por TFTs")
        self.assertContains(respuesta, "Datos UPM del curso anterior")
        self.assertContains(respuesta, "Datos reales del curso actual")
        self.assertContains(respuesta, 'type="radio" name="modalidad_tft"', count=2)
        datos = {"nombre_departamento": "Pruebas", "siglas_departamento": "PR", "codigo_departamento": "D470",
                 "centro_referencia": "ETSIINF", "max_grupos_master": 1, "max_grupos_grado": 5}
        self.assertRedirects(self.client.post(url, {
            **datos, "reparto_docente": "igual", "considerar_tft": "on", "modalidad_tft": "real", "considerar_participacion_pie": "on",
        }), url)
        config = ConfiguracionGeneral.objects.get(pk=1)
        self.assertEqual(config.reparto_docente, "igual")
        self.assertTrue(config.considerar_tft and config.considerar_participacion_pie)
        self.assertFalse(config.considerar_tesis or config.considerar_coordinacion_pie)
        self.assertEqual(config.modalidad_tft, "real")
        self.assertRedirects(self.client.post(url, {**datos, "modalidad_tft": "upm", "considerar_tesis": "on"}), url)
        config.refresh_from_db()
        self.assertEqual(config.modalidad_tft, "real")
        self.assertTrue(config.considerar_tesis)
        self.assertFalse(config.considerar_tft)
        self.assertContains(self.client.get(reverse("trabajos")), "La carga por TFTs está desactivada")

    def test_docencia_registrada_por_clase_semestre_y_curso(self):
        from .models import Asignatura, DocenteCurso, GrupoClase, HorasDeClase, MatriculaEnClase, Titulacion
        curso = self.curso
        docente = DocenteCurso.objects.create(curso=curso, persona=self.docente, tipo="interno")
        otro = DocenteCurso.objects.create(curso=curso, persona=self.admin, tipo="interno")
        clase = GrupoClase.objects.create(curso=curso, periodo="1S", subgrupos=2)
        plan = Titulacion.objects.create(curso=curso, codigo="01", acronimo="G", nombre="Grado")
        asignatura = Asignatura.objects.create(titulacion=plan, nombre="Clase compartida", codigo="01")
        for codigo in ("A", "B"):
            MatriculaEnClase.objects.create(asignatura=asignatura, clase=clase, periodo="1S", codigo=codigo)
        for subgrupo, horas in enumerate((20, 6, 4)):
            HorasDeClase.objects.create(clase=clase, docente=docente, subgrupo=subgrupo, horas=horas)
        HorasDeClase.objects.create(clase=clase, docente=otro, horas=9)
        for periodo, horas in [("2S", 15), ("A", 8), ("I", 7)]:
            grupo = GrupoClase.objects.create(curso=curso, periodo=periodo)
            HorasDeClase.objects.create(clase=grupo, docente=docente, horas=horas)
        diferente = DocenteCurso.objects.get(persona=self.docente, curso_id=2026)
        otra_clase = GrupoClase.objects.create(curso_id=2026, periodo="1S")
        HorasDeClase.objects.create(clase=otra_clase, docente=diferente, horas=12)
        Nombramiento.objects.create(persona=self.docente, cargo_id="coordinador_pie")
        Trabajo.objects.create(curso=curso, modalidad="upm", tutor=self.docente, alumno="Ejemplo", ects=12)
        self.entrar(self.docente)
        respuesta = self.client.get(reverse("mi_ficha"))
        datos = respuesta.context["dedicacion"]
        self.assertEqual(datos["capacidad"], Decimal("7.5"))
        bloques = datos["carga"]["bloques"]
        self.assertEqual([(b["nombre"], b["total"], b["media"]) for b in bloques[:2]],
                         [("Primer semestre", 30, 2), ("Segundo semestre", 15, 1)])
        self.assertContains(respuesta, "Clase compartida", count=1)
        self.assertContains(respuesta, "TFT 1")
        self.assertNotContains(respuesta, "Ejemplo")
        html = respuesta.content.decode()
        orden = [html.index(texto) for texto in ("Clase compartida", "Total · Primer semestre",
                                                 "Total · Segundo semestre", "TFT 1", "Total · TFTs")]
        self.assertEqual(orden, sorted(orden))
        self.assertContains(respuesta, "Incluye 15 h sin semestre")
        self.assertContains(respuesta, "2,5 h/semana · 75 h/curso")
        ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"considerar_tft": False})
        sin_tft = self.client.get(reverse("mi_ficha")).context["dedicacion"]
        self.assertEqual(sin_tft["capacidad"], datos["capacidad"])
        self.assertEqual(sin_tft["carga"]["total"], 60)

    def test_centro_por_tramo_y_responsabilidad_de_cada_matricula(self):
        from .models import Asignatura, DocenteCurso, FusionDeClase, GrupoClase, HorasDeClase, MatriculaEnClase, Titulacion
        docente = DocenteCurso.objects.create(curso=self.curso, persona=self.docente, tipo="interno")
        plan = Titulacion.objects.create(curso=self.curso, codigo="01", acronimo="G", nombre="Grado")
        destino = GrupoClase.objects.create(curso=self.curso, periodo="1S")
        origen = GrupoClase.objects.create(curso=self.curso, periodo="1S", centro_id="ETSISI")
        FusionDeClase.objects.create(origen=origen, destino=destino, semana=6, centro_id="ETSISI")
        HorasDeClase.objects.create(clase=destino, docente=docente, horas=30)
        HorasDeClase.objects.create(clase=origen, docente=docente, horas=5)
        for codigo, porcentaje in [("A", 25), ("B", 0)]:
            materia = Asignatura.objects.create(titulacion=plan, nombre=codigo, codigo=codigo,
                                                responsabilidad=porcentaje)
            MatriculaEnClase.objects.create(asignatura=materia, clase=destino, periodo="1S", codigo="1")
        MatriculaEnClase.objects.create(asignatura=materia, clase=origen, periodo="1S", codigo="2")
        self.entrar(self.docente)
        respuesta = self.client.get(reverse("mi_ficha"))
        carga = respuesta.context["dedicacion"]["carga"]
        self.assertEqual(carga["total"], 40)
        self.assertEqual([(f["base"], f["total"]) for f in carga["bloques"][0]["filas"]], [(15, 20), (20, 20)])
        self.assertContains(respuesta, "ETSISI · 10 h × 1,5 (Otro centro y campus)")
        self.assertContains(respuesta, "Clases · 25 h × 1 · 10 h × 1,5")
        for referencia, aviso in [("ETSIST", "Mismo campus"), ("EID", "Falta asignar campus")]:
            ConfiguracionGeneral.objects.update_or_create(pk=1, defaults={"centro_referencia_id": referencia})
            respuesta = self.client.get(reverse("mi_ficha"))
            self.assertContains(respuesta, aviso)
            self.assertEqual(respuesta.context["dedicacion"]["carga"]["total"], 35)

    def test_tramos_solo_en_subtotal_de_trabajos(self):
        for i in range(5):
            Trabajo.objects.create(curso=self.curso, modalidad="upm", tutor=self.docente, alumno=f"Alumno {i}",
                                   ects=24, codirector="Otra persona" if i == 4 else "")
        self.entrar(self.admin)
        respuesta = self.client.get(reverse("editar", args=[self.docente.pk]))
        self.assertContains(respuesta, "Alumno 4")
        self.assertContains(respuesta, "24 ECTS × 0,5")
        self.assertContains(respuesta, "(60 × 1 + 24 × 0,8 + 24 × 0,5) ECTS")
        self.assertEqual(respuesta.context["dedicacion"]["carga"]["total"], 114)

    def test_datos_basicos_despues_del_historial(self):
        for actor, ruta in [(self.admin, reverse("editar", args=[self.admin.pk])),
                            (self.docente, reverse("mi_ficha")),
                            (self.docente, reverse("ficha_docente", args=[self.docente.pk]))]:
            self.entrar(actor)
            html = self.client.get(ruta).content.decode()
            self.assertLess(html.index("Docencia registrada ·"), html.index("<h2>Datos básicos</h2>"))
            self.assertNotIn("Gestionar acceso por contraseña", html)
            self.assertNotIn("← Personal del Departamento", html)

    def test_campos_y_acciones_de_edicion_personal(self):
        self.entrar(self.admin)
        respuesta = self.client.get(reverse("editar", args=[self.docente.pk]))
        self.assertEqual(list(respuesta.context["form"].fields),
                         ["first_name", "last_name", "email", "despacho", "colectivo", "area",
                          "unidad_docente", "grupo", "unidad_gasto", "is_active"])
        acciones = respuesta.content.decode().split('class="acciones-en-linea acciones-persona"')[1].split("</div>")[0]
        self.assertLess(acciones.index("Guardar ficha"), acciones.index("Eliminar cuenta y datos"))
