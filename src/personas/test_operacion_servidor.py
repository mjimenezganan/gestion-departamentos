import subprocess
from pathlib import Path
from runpy import run_path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[2]
configurar = run_path(str(ROOT / "src/operacion/preparar-virtualhost.py"))["configurar"]
FRAGMENTO = (
    "RewriteEngine On\n"
    "RewriteCond /run/dlsiis-gestion-mantenimiento -f\n"
    "RewriteRule ^/gestion(?:/|$) - [R=503,L]\n\n"
    "ProxyPass /gestion/ http://127.0.0.1:8001/\n"
)


class VirtualHostDeInstalacion(TestCase):
    def test_incluye_el_fragmento_una_sola_vez_en_el_host_https_elegido(self):
        conf = (
            "<VirtualHost *:80>\n    ServerName dept.example.org\n</VirtualHost>\n"
            "<VirtualHost *:443>\n    ServerName otro.example.org\n</VirtualHost>\n"
            "<VirtualHost *:443>\n    ServerName dept.example.org\n"
            "    SSLCertificateFile /certificado.pem\n</VirtualHost>\n"
        )
        nuevo = configurar(conf, "dept.example.org", FRAGMENTO)
        self.assertIn("ServerName otro.example.org\n</VirtualHost>", nuevo)
        self.assertIn("Include /etc/apache2/dlsiis-gestion.inc\n    ServerName dept.example.org", nuevo)
        self.assertIn("SSLCertificateFile /certificado.pem", nuevo)
        self.assertEqual(configurar(nuevo, "dept.example.org", FRAGMENTO), nuevo)

    def test_conserva_el_proxy_de_una_instalacion_previa(self):
        conf = (
            "<VirtualHost *:443>\n    ServerName dept.example.org\n"
            "    ProxyPass /gestion/ http://127.0.0.1:8001/\n</VirtualHost>\n"
        )
        nuevo = configurar(conf, "dept.example.org", FRAGMENTO)
        self.assertIn("/run/dlsiis-gestion-mantenimiento", nuevo)
        self.assertEqual(nuevo.count("ProxyPass /gestion/"), 1)
        self.assertEqual(configurar(nuevo, "dept.example.org", FRAGMENTO), nuevo)

    def test_pide_un_host_https_inequivoco(self):
        conf = "<VirtualHost *:443>\n    ServerName dept.example.org\n</VirtualHost>\n"
        for contenido in ("", conf * 2):
            with self.assertRaises(ValueError):
                configurar(contenido, "dept.example.org", FRAGMENTO)


class AccesosDeInstalacion(TestCase):
    def ejecutar(self, accion, existentes, personas=1, aceptar=True):
        instalador = (ROOT / "src/operacion/instalar-servidor.sh").read_text()
        funciones = instalador[instalador.index("crear_cuenta_inicial() {"):instalador.index("asignar_env() {")]
        # Solo se ejecutan las funciones de alta, sin tocar servicios ni cuentas reales.
        prueba = r"""
set -Eeuo pipefail
accion=$1
log=/dev/null
fase() { :; }
install() { exit 1; }
ui() { echo dialogo; [[ "$ACEPTAR" == si ]]; }
django() {
  echo consulta >&2
  if [[ "$*" == *Persona.objects.count* ]]; then echo "$PERSONAS"; else echo "$EXISTENTES"; fi
}
preguntar() {
  case "$1" in
    Ruta*) return 0 ;;
    Primera*) echo uno@example.org ;;
    Segunda*) echo dos@example.net ;;
    *) exit 1 ;;
  esac
}
secreto() { echo 'Prueba-de-asistente-123'; }
crear_cuenta_inicial() {
  read -r email
  read -r clave
  read -r confirmacion
  [[ "$clave" == "$confirmacion" ]] || return 1
  echo "$email" >&3
}
exec 3>&1
configurar_accesos
resumir_accesos
"""
        resultado = subprocess.run(
            ["bash", "-c", funciones + prueba, "prueba", accion], capture_output=True, text=True, timeout=5,
            env={"PERSONAS": str(personas), "EXISTENTES": str(existentes), "ACEPTAR": "si" if aceptar else "no"},
            check=True,
        )
        self.assertNotIn("Prueba-de-asistente", resultado.stdout + resultado.stderr)
        return resultado

    def test_instalacion_con_correos_elegidos_y_pasos_finales(self):
        for personas in (0, 1):
            salida = self.ejecutar("instalar", 0, personas).stdout
            for texto in ("uno@example.org", "dos@example.net", "Administración → General",
                          "Personal → Personal del Departamento", "Administración → Accesos"):
                self.assertIn(texto, salida)

    def test_reanudar_solo_ofrece_cuentas_pendientes(self):
        salida = self.ejecutar("instalar", 1).stdout
        self.assertNotIn("uno@example.org", salida)
        self.assertIn("dos@example.net", salida)
        self.assertNotIn("dialogo", self.ejecutar("instalar", 2).stdout)
        salida = self.ejecutar("instalar", 0, personas=0, aceptar=False).stdout
        self.assertIn("Carga del ZIP inicial pendiente", salida)
        self.assertNotIn("@example", salida)

    def test_actualizar_omite_toda_la_configuracion_de_accesos(self):
        resultado = self.ejecutar("actualizar", 0, personas=0)
        self.assertEqual(resultado.stderr, "")
        self.assertNotIn("dialogo", resultado.stdout)
        self.assertIn("Se conservan las cuentas", resultado.stdout)
