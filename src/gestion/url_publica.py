import re
from urllib.parse import urlsplit


def descomponer_url_publica(url):
    partes = urlsplit(url)
    if (not partes.hostname or partes.username is not None or partes.password is not None
            or partes.query or partes.fragment or not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*", partes.path)):
        raise ValueError("Indica un origen con una ruta opcional, sin credenciales, consulta ni fragmento.")
    return partes
