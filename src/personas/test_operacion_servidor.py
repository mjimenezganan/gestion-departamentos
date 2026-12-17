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
