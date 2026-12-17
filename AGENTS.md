# AGENTS.md — Gestión de Docencia (DLSIIS)

Este repositorio contiene una aplicación de **Gestión de Docencia** para el Departamento de Lenguajes y Sistemas Informáticos e Ingeniería de Software (DLSIIS).

El objetivo es facilitar procesos de recopilación de información por parte de profesorado y coordinadores, que actualmente se realizan con hojas de cálculo compartidas o por correo electrónico y se procesan manualmente.

## Restricciones (obligatorias)

- **No tocar ningún fichero fuera de la carpeta de este proyecto** (este repositorio).
- **Hacer un commit cada vez que se realicen cambios en ficheros**.
  - Si el entorno impide hacer commits (p. ej., falta de herramientas), se debe **detener el trabajo de cambios** y pedir que se habilite Git correctamente antes de continuar.

## Estructura de carpetas (convención)

- `src/`: código fuente de la aplicación.
- `doc/`: documentación generada (manuales, guías, diagramas exportados, etc.).
- `examples/`: datos ficticios y reproducibles para comprobar los requisitos.
- `datos-privados/`: ficheros reales del Departamento, excluidos de Git.
- `arch/`: decisiones, requisitos, conclusiones de discusiones, ideas futuras, y estado del trabajo.
  - Recomendación: usar ficheros Markdown con un formato tipo ADR (Architecture Decision Record) cuando aplique.

## Build/artefactos

- Es esperable que existan carpetas de salida de build (p. ej. `build/`, `dist/`, etc.).
- **Estas salidas no deben versionarse en Git** (se gestionarán con `.gitignore` cuando definamos el stack).

## Modo de trabajo

- Al retomar el proyecto en otra sesión, leer [arch/contexto-del-proyecto.md](arch/contexto-del-proyecto.md). Actualizar ese documento cuando se acuerden cambios en la estructura de herramientas, el diseño, el estilo o las decisiones generales.
- Mantener cambios **pequeños y enfocados** por commit.
- Antes de implementar funcionalidad nueva, aclarar requisitos en `arch/` cuando sea necesario.
- Registrar las funcionalidades que se planteen en `arch/alcance-funcional.md` y en `arch/roadmap.md`. Si se ha indicado cuándo implementarlas, situarlas en la fase correspondiente. Si la fecha o fase queda abierta, anotarlas en el roadmap como futuras, sin asignarles fecha ni fase de entrega.
- Respetar convenciones del proyecto y evitar introducir tecnologías o estructura “de más” sin acordarlo.

