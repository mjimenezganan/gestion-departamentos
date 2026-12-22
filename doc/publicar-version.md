# Publicar una versión

Las releases se publican en [Gestión de Departamentos](https://github.com/mjimenezganan/gestion-departamentos/releases). Prepara y comprueba el commit en el repositorio de trabajo. Desde ese checkout, configura este remoto una sola vez:

```bash
git remote add publicacion git@github.com:mjimenezganan/gestion-departamentos.git
```

Añade las notas a `CHANGELOG.md` bajo un encabezado como `## 0.2.2 — fecha`. El flujo de GitHub extrae la sección de la etiqueta correspondiente. Antes de publicar, prepara el commit público y revisa sus archivos:

```bash
src/operacion/publicar-version.sh 0.2.2 HEAD --preparar
git ls-tree -r --name-only SHA_PUBLICO
```

Sustituye `SHA_PUBLICO` por el hash que imprime el script. Comprueba que solo se distribuyen los SVG de la web y quedan fuera las guías internas y los documentos de arquitectura. Revisa que `examples/` contiene únicamente el ZIP ficticio, su generador y el README. El script toma los archivos del commit elegido y utiliza como padre la rama pública, cuando ya existe. Así se conservan los cambios publicados y las revisiones privadas quedan fuera del historial del repositorio de distribución.

Publica la revisión aprobada:

```bash
src/operacion/publicar-version.sh 0.2.2 HEAD
```

El script sube `main` y la etiqueta `v0.2.2` en una operación atómica. GitHub Actions crea la release con título **0.2.2**. Para la siguiente entrega, indica el número nuevo en los dos comandos y comprueba el resultado en la [página de releases](https://github.com/mjimenezganan/gestion-departamentos/releases). Cada servidor puede instalar esa versión desde el [asistente de despliegue](despliegue-servidor.md#actualizar-código-y-base-de-datos).
