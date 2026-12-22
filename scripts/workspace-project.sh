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
  add)
    # A direct checkout only. Never pass userinfo or a refspec to Git.
    export LC_ALL=C GIT_TERMINAL_PROMPT=0
    url=${2:-}
    name=${3:-}
    [[ $url =~ ^https://[a-zA-Z0-9.-]+(:[0-9]+)?/([a-zA-Z0-9_.-]+/)+[a-zA-Z0-9_.-]+$ &&
       ! $url =~ /[.][.]?(/|$) ]] || { echo "Use an HTTPS clone URL without credentials" >&2; exit 2; }
    [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ && ! -e $workspace/.git && ! -L $workspace/.git ]] ||
      { echo "Expected a repository name and a multi-project workspace" >&2; exit 2; }
    dest="$workspace/$name"
    [[ ! -e $dest && ! -L $dest ]] || { echo "Project path already exists" >&2; exit 1; }
    stage=$(mktemp -d "$workspace/.clone.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    git -c protocol.allow=never -c protocol.https.allow=always clone --quiet -- "$url" "$stage"
    [[ ! -L $stage/.serena && ! -L $stage/.serena/memories ]] ||
      { echo "Refusing linked Serena state" >&2; exit 1; }
    mv -T --no-clobber "$stage" "$dest"
    [[ ! -d $stage ]] || { echo "Concurrent project creation" >&2; exit 1; }
    trap - EXIT
    printf 'Checkout: %s\n' "$dest"
    declare -A seen=()
    while IFS= read -r -d '' path; do
      case "$path" in
        *.go) lang=Go; server=gopls ;;
        *.py) lang=Python; server=pylsp ;;
        *.js|*.jsx|*.ts|*.tsx) lang=JS/TS; server=typescript-language-server ;;
        *.rs) lang=Rust; server=rust-analyzer ;;
        *.c|*.cc|*.cpp|*.h|*.hpp) lang=C/C++; server=clangd ;;
        *.java) lang=Java; server=jdtls ;;
        *.php) lang=PHP; server=intelephense ;;
        *.sh) lang=Shell; server=bash-language-server ;;
        *) continue ;;
      esac
      [[ -z ${seen[$server]:-} ]] || continue
      seen[$server]=1
      printf '%s: %s %s\n' "$lang" "$server" "$(command -v "$server" || echo 'missing from PATH')"
    done < <(git -C "$dest" ls-files -z)
    if [[ ${4:-false} == true ]]; then
      if git -C "$dest" rev-parse --verify HEAD >/dev/null 2>&1; then
        knowledge init "$name"
      else
        echo "No commits yet. Initialize knowledge after the first commit."
      fi
    fi
    ;;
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
  *) echo 'Usage: workspace-project list | add URL NAME | path NAME | run NAME COMMAND ...' >&2; exit 2 ;;
esac
