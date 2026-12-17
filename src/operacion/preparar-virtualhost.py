"""Añade el fragmento de la aplicación a un VirtualHost HTTPS existente."""

import os
import re
import sys
import tempfile
from pathlib import Path


INCLUDE = "/etc/apache2/dlsiis-gestion.inc"
MARCADOR = "/run/dlsiis-gestion-mantenimiento"
VIRTUALHOST = re.compile(r"(?ims)^([ \t]*<VirtualHost\b[^>]+>[^\S\n]*\n)(.*?)^[ \t]*</VirtualHost[ \t]*>")
SERVIDOR = re.compile(r"(?mi)^[ \t]*ServerName[ \t]+([^\s#]+)")


def configurar(contenido, dominio, fragmento):
    candidatos = []
    for bloque in VIRTUALHOST.finditer(contenido):
        nombre = SERVIDOR.search(bloque[2])
        if nombre and nombre[1].removesuffix(":443").casefold() == dominio.casefold() and ":443" in bloque[1]:
            candidatos.append(bloque)
    if len(candidatos) != 1:
        raise ValueError(f"El archivo debe tener un único VirtualHost :443 con ServerName {dominio}.")

    bloque, = candidatos
    cuerpo = bloque[2]
    incluye = re.search(rf'(?m)^\s*Include(?:Optional)?\s+"?{re.escape(INCLUDE)}"?\s*$', cuerpo)
    if incluye:
        return contenido
    if re.search(r'(?m)^\s*ProxyPass\s+"?/gestion/', cuerpo):
        if MARCADOR in cuerpo:
            return contenido
        # Un despliegue anterior ya tiene el proxy y solo necesita la regla de mantenimiento.
        directivas = fragmento.split("\n\n", 1)[0].splitlines()
    else:
        directivas = [f"Include {INCLUDE}"]
    insercion = "".join(f"    {linea}\n" for linea in directivas)
    return contenido[:bloque.end(1)] + insercion + contenido[bloque.end(1):]


def main():
    archivo = Path(sys.argv[1]).resolve(strict=True)
    if not archivo.is_relative_to(Path("/etc/apache2")):
        raise ValueError("Selecciona un archivo bajo /etc/apache2.")
    anterior = archivo.read_text()
    nuevo = configurar(anterior, sys.argv[2], Path(INCLUDE).read_text())
    if nuevo == anterior:
        return

    estado = archivo.stat()
    with tempfile.NamedTemporaryFile(mode="w", dir=archivo.parent, delete=False) as salida:
        temporal = Path(salida.name)
        try:
            salida.write(nuevo)
            salida.flush()
            os.fchmod(salida.fileno(), estado.st_mode & 0o777)
            os.fchown(salida.fileno(), estado.st_uid, estado.st_gid)
            temporal.replace(archivo)
        finally:
            temporal.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
