#!/usr/bin/env bash
# Publica solo el árbol revisado sobre el historial que ya es público.
set -euo pipefail

uso() {
  printf 'Uso: %s VERSION [REVISION] [--preparar]\n' "${0##*/}" >&2
  exit 2
}

version=${1:-}
revision=${2:-HEAD}
modo=${3:-}
[[ $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ && $# -le 3 && ( -z $modo || $modo == --preparar ) ]] || uso

cd "$(git rev-parse --show-toplevel)"
url=git@github.com:mjimenezganan/gestion-departamentos.git
tag="v$version"
origen=$(git rev-parse --verify "${revision}^{commit}")
if [[ $(git remote get-url publicacion 2>/dev/null || true) != "$url" ]]; then
  printf 'Configura el remoto publicacion con %s antes de continuar.\n' "$url" >&2
  exit 1
fi

# El índice de publicación excluye también las guías internas del DLSIIS.
mkdir -p private
indice=$(mktemp "$PWD/private/indice-publicacion.XXXXXXXX")
rm "$indice"
trap 'rm -f "$indice"' EXIT
export GIT_INDEX_FILE="$indice"
git read-tree "$origen"
while IFS= read -r -d '' ruta; do
  case "$ruta" in
    logo/svg/gestion-docencia.svg|logo/svg/departamento-simbolo.svg) ;;
    .vscode/*|doc/guias-dlsiis/*|arch/*|AGENTS.md|logo/*) git update-index --force-remove -- "$ruta" ;;
    .dockerignore|.gitignore|README.md|CHANGELOG.md|Dockerfile|compose.yaml|requirements.txt|.github/workflows/publicar-version.yml) ;;
    examples/README.md|examples/backup-prueba-completo.zip|examples/generar_backup_pruebas.py) ;;
    *.sqlite*|*.pem|*.key|*.xlsx|*.csv|*.pdf|*.eml|*/.env|*/.DS_Store)
      printf 'Archivo fuera de la publicación: %s\n' "$ruta" >&2
      exit 1 ;;
    doc/*|src/*) ;;
    *) printf 'Ruta fuera del alcance de publicación: %s\n' "$ruta" >&2; exit 1 ;;
  esac
done < <(git ls-files -z)
arbol=$(git write-tree)
unset GIT_INDEX_FILE

etiqueta=$(git ls-remote --refs publicacion "refs/tags/$tag")
if [[ -n $etiqueta ]]; then
  git fetch --no-tags publicacion "refs/tags/$tag"
  if [[ $(git rev-parse 'FETCH_HEAD^{tree}') != "$arbol" ]]; then
    printf 'La etiqueta %s ya existe con otro contenido.\n' "$tag" >&2
    exit 1
  fi
  printf 'La etiqueta %s ya está publicada con este contenido.\n' "$tag"
  exit 0
fi

padres=()
if [[ -n $(git ls-remote --heads publicacion refs/heads/main) ]]; then
  git fetch --no-tags publicacion refs/heads/main
  padres=(-p "$(git rev-parse 'FETCH_HEAD^{commit}')")
fi

export GIT_AUTHOR_NAME='Gestión de Departamentos'
export GIT_AUTHOR_EMAIL='gestion-departamentos@users.noreply.github.com'
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
publico=$(git -c commit.gpgsign=false commit-tree "$arbol" "${padres[@]}" -m "Versión $version")
printf 'Versión %s preparada desde %s\nCommit público: %s\n' "$version" "$origen" "$publico"
if [[ $modo != --preparar ]]; then
  git push --atomic publicacion "$publico:refs/heads/main" "$publico:refs/tags/$tag"
fi
