import json
import re
import ssl
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener


from .exclusiones_matricula import excluir_grupos_iniciales


class ErrorApiUPM(Exception):
    pass


def validar_endpoint(valor):
    partes = urlsplit(valor)
    if (partes.scheme != "https" or partes.hostname not in {"www.upm.es", "upm.es"}
            or partes.username is not None or partes.password is not None or partes.netloc != partes.hostname
            or not partes.path or partes.query or partes.fragment):
        raise ErrorApiUPM("Introduce una dirección HTTPS de ApiUPM en upm.es, sin parámetros.")
    return valor.rstrip("/") + "/"


class SinRedirecciones(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def codigo_api(valor):
    if not isinstance(valor, str) or not re.fullmatch(r"[A-Za-z0-9]{1,32}", valor):
        raise ErrorApiUPM("ApiUPM ha proporcionado un código inválido de departamento o plan.")
    return valor


class ApiUPM:
    def __init__(self, configuracion, curso, *, departamento):
        self.endpoint = validar_endpoint(configuracion.endpoint)
        self.departamento = codigo_api(departamento)
        self.curso = curso
        self.anio = f"{curso.inicio}{(curso.inicio + 1) % 100:02d}"
        self.raiz = f"departamento.json/{self.departamento}"

    def obtener(self, recurso, por_curso=True):
        url = self.endpoint + recurso
        if por_curso:
            url += "?" + urlencode({"anio": self.anio})
        contexto = ssl.create_default_context()
        certificados = Path("/etc/ssl/cert.pem")
        if certificados.is_file():
            contexto.load_verify_locations(cafile=str(certificados))
        cliente = build_opener(HTTPSHandler(context=contexto), SinRedirecciones())
        try:
            with cliente.open(Request(url, headers={"Accept": "application/json"}), timeout=7) as respuesta:
                limite = 4 * 1024 * 1024
                cuerpo = respuesta.read(limite + 1)
                if len(cuerpo) > limite:
                    raise ErrorApiUPM("La respuesta de ApiUPM supera el tamaño admitido.")
                return json.loads(cuerpo)
        except (URLError, OSError, ValueError) as error:
            raise ErrorApiUPM(f"No se pudo leer «{recurso}» en ApiUPM.") from error

    def catalogo(self):
        try:
            departamento = self.obtener(self.raiz, por_curso=False)
            if departamento["codigo"] != self.departamento:
                raise ErrorApiUPM("ApiUPM ha devuelto otro departamento.")
            planes = self.obtener(f"{self.raiz}/planes")
            if not isinstance(planes, list) or not planes:
                raise ErrorApiUPM("ApiUPM no ha proporcionado planes para el curso seleccionado.")
            with ThreadPoolExecutor(max_workers=5) as pool:
                catalogo = list(pool.map(self.plan, planes))
            if not any(asignaturas for _, asignaturas in catalogo):
                raise ErrorApiUPM("ApiUPM no ha proporcionado asignaturas para el curso seleccionado.")
            if len({titulo["codigo"] for titulo, _ in catalogo}) != len(catalogo):
                raise ErrorApiUPM("ApiUPM ha proporcionado planes duplicados.")
            return catalogo
        except (KeyError, TypeError, AttributeError) as error:
            raise ErrorApiUPM("La estructura de la respuesta de ApiUPM no coincide con la esperada.") from error

    def plan(self, plan):
        codigo = codigo_api(plan["codigo"])
        materias = self.obtener(f"{self.raiz}/{codigo}/asignaturas")
        if not isinstance(materias, dict):
            raise ErrorApiUPM(f"ApiUPM ha devuelto una lista de asignaturas inválida para el plan {codigo}.")
        titulo = {"codigo": codigo, "acronimo": codigo, "nombre": plan["nombre"].strip()}
        asignaturas = []
        for identificador, materia in materias.items():
            if identificador != materia["codigo"]:
                raise ErrorApiUPM(f"El código de una asignatura del plan {codigo} no coincide con su ficha.")
            imparticion = materia.get("imparticion") or {}
            ficha = self.asignatura(materia, imparticion)
            excluir_grupos_iniciales(ficha["imparticion"], codigo)
            asignaturas.append(ficha)
        return titulo, asignaturas

    def asignatura(self, materia, imparticion):
        departamentos = materia.get("departamentos") or []
        responsables = sorted({d["codigo_departamento"] for d in departamentos if d.get("responsable") == "S"})
        coordina = self.departamento in responsables
        return {
            "codigo": materia["codigo"],
            "nombre": materia["nombre"].strip(),
            "curso_plan": str(materia.get("curso") or ""),
            "tipo_asignatura": materia.get("codigo_tipo_asignatura") or "",
            "nombre_tipo_api": (materia.get("nombre_tipo_asignatura") or "").strip(),
            "departamento_responsable": ", ".join(responsables),
            "departamentos_participantes": sorted({d["codigo_departamento"] for d in departamentos}),
            "idiomas": ", ".join(dict.fromkeys(limpiar_idioma(i) for i in materia.get("idiomas") or [])),
            "imparticion": grupos_por_periodo(imparticion),
            "ects": ects_api(materia.get("credects")),
            "coordinada": coordina,
            "borrada": not responsables,
            "responsabilidad": 100 if coordina and len(departamentos) == 1 else None,
        }

    def departamentos(self):
        datos = self.obtener("departamento.json", por_curso=False)
        if not isinstance(datos, list):
            raise ErrorApiUPM("ApiUPM ha devuelto un listado de departamentos inválido.")
        return {d["codigo"]: d["nombre"].strip() for d in datos if isinstance(d, dict) and d.get("codigo") and d.get("nombre")}


def grupos_por_periodo(imparticion):
    grupos = {}
    for codigo, datos in imparticion.items():
        periodo = datos.get("codigo_duracion") or codigo
        periodo = {"S1": "1S", "S2": "2S"}.get(periodo, periodo)
        if periodo not in {"1S", "2S", "I", "A"}:
            raise ErrorApiUPM(f"ApiUPM ha devuelto un código de impartición desconocido: {periodo}.")
        grupos[periodo] = list((datos.get("grupos_matricula") or {}).values())
    return {"A": grupos["A"]} if "A" in grupos else grupos or {"I": []}


def limpiar_idioma(valor):
    if "Ã" in valor:
        try:
            return valor.encode("latin-1").decode("utf-8").strip()
        except UnicodeError:
            pass
    return valor.strip()


def ects_api(valor):
    if valor is None or str(valor).strip() == "":
        return None
    try:
        creditos = Decimal(str(valor).replace(",", "."))
    except InvalidOperation as error:
        raise ErrorApiUPM("ApiUPM ha proporcionado un valor de ECTS inválido.") from error
    if not creditos.is_finite() or creditos < 0:
        raise ErrorApiUPM("ApiUPM ha proporcionado un valor de ECTS inválido.")
    return creditos
