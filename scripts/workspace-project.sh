#!/usr/bin/env bash
# Resolve a direct Git checkout in the running container. No global selection.
set -euo pipefail
workspace=/workspace

is_project() {
  local LC_ALL=C
  [[ $1 =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ && -d $workspace/$1 && ! -L $workspace/$1 &&
     ! -L $workspace/$1/.serena && ! -L $workspace/$1/.serena/memories &&
     -e $workspace/$1/.git && ! -L $workspace/$1/.git ]] &&
    [[ $(git -C "$workspace/$1" rev-parse --show-toplevel 2>/dev/null) == "$workspace/$1" ]]
}

case ${1:-} in
  list)
    for path in "$workspace"/*; do
      if is_project "${path##*/}"; then printf '%s\n' "$path"; fi
    done
    ;;
  path|run)
    name=${2:-}
    if ! is_project "$name"; then
      echo "Expected a direct Git checkout under /workspace. Run workspace-project list." >&2
      exit 2
    fi
    if [[ $1 == path ]]; then printf '%s\n' "$workspace/$name"; exit 0; fi
    shift 2
    cd -- "$workspace/$name"
    exec "$@"
    ;;
  *) echo 'Usage: workspace-project list | path NAME | run NAME COMMAND ...' >&2; exit 2 ;;
esac
