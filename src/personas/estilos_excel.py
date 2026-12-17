from colorsys import hls_to_rgb
from hashlib import sha256
from unicodedata import normalize


def fondo_titulacion(nombre):
    digest = sha256(normalize("NFC", nombre).encode("utf-8")).digest()
    tono = int.from_bytes(digest[:2], "big") / 65536
    luminosidad = .83 + digest[2] / 255 * .07
    saturacion = .45 + digest[3] / 255 * .20
    return "#" + "".join(f"{round(canal * 255):02X}" for canal in hls_to_rgb(tono, luminosidad, saturacion))
