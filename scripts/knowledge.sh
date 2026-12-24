#!/usr/bin/env bash
# Inside the agent. Only generate and update launch Codex. Init remains a filenames-only operation.
set -euo pipefail
umask 077
export LC_ALL=C GIT_NO_LAZY_FETCH=1
workspace=/workspace
storage=/knowledge

fail() { printf 'knowledge: %s\n' "$*" >&2; exit 1; }
case ${1:-} in
  search|context) [[ $# -ge 3 ]] || fail 'usage: knowledge {search|context} PROJECT "query" [--limit N] [--chars N]' ;;
  init|status|prepare|generate|publish|plan|update|apply|audit|journal|record) [[ $# -le 2 ]] || fail 'expected at most one project' ;;
  *) fail 'usage: knowledge {init|status|prepare|generate|publish|search|context|plan|update|apply|audit|journal|record} ...' ;;
esac
project=${2:-.}
if [[ $project == . ]]; then
  repo=$workspace
  name=_root
else
  [[ $project =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*(/[a-zA-Z0-9][a-zA-Z0-9._-]*)*$ ]] || fail 'expected a relative checkout path'
  repo=$workspace/$project
  [[ $(realpath -e -- "$repo") == "$repo" ]] || fail 'invalid or linked checkout path'
  name=${project//\//@}
fi
[[ -d $storage && ! -L $storage ]] || fail 'enable AGENT_KNOWLEDGE and recreate the agent'
[[ -d $repo && ! -L $repo && -e $repo/.git && ! -L $repo/.git ]] ||
  fail 'expected a Git checkout in /workspace (specify PROJECT for a child repository)'
dest=$storage/$name
[[ ! -L $dest ]] || fail 'refusing a symlinked project directory'
head=$(git -C "$repo" rev-parse --verify 'HEAD^{commit}') || fail 'cannot read HEAD; check Git errors above or create the first commit'

status() {
  local inventory=$dest state
  if [[ -d $dest/generated/inventory ]]; then
    [[ ! -L $dest/generated && ! -L $dest/generated/inventory ]] || fail 'unsafe inventory'
    inventory=$dest/generated/inventory
  fi
  local manifest=$inventory/manifest.json
  [[ -f $manifest && ! -L $manifest && -f $dest/INDEX.md && ! -L $dest/INDEX.md &&
     ! -L $inventory/architecture && -f $inventory/architecture/inventory.md &&
     ! -L $inventory/architecture/inventory.md ]] ||
    fail 'incomplete project notes; inspect the directory before continuing'
  indexed=$(jq -ser --arg project "$project" '
    select(length == 1) | .[0] |
    select(.schema_version == 1 and .project == $project)
    | .inventory_commit | strings | select(test("^([0-9a-f]{40}|[0-9a-f]{64})$"))
  ' "$manifest") || fail 'invalid project manifest'
  state=current
  [[ $indexed == "$head" ]] || state=outdated
  printf '%s/INDEX.md\nInventory: %s (snapshot %.12s, HEAD %.12s)\n' "$dest" "$state" "$indexed" "$head"
}

generated=$dest/generated
check_snapshot() {
  [[ -d $generated && ! -L $generated && -f $generated/INDEX.md && ! -L $generated/INDEX.md &&
     -f $generated/manifest.json && ! -L $generated/manifest.json ]] ||
    fail 'incomplete generated snapshot'
  local id checked
  checked=$(jq -ser --arg project "$project" --arg head "$head" --arg mode manifest \
    -f /opt/isolated-agent/knowledge-publish.jq "$generated/manifest.json") ||
    fail 'invalid generated manifest'
  snapshot=${checked%%$'\n'*}
  while IFS= read -r id; do
    [[ ! -L $generated/${id%/*} && ! -L $generated/$id.md &&
       -f $generated/$id.md && -s $generated/$id.md ]] || fail 'missing or unsafe generated topic'
  done <<< "${checked#*$'\n'}"
}

check_source() {
  [[ $(git -C "$repo" rev-parse --show-toplevel) == "$repo" ]] || fail 'unexpected checkout root'
  [[ $(git -C "$repo" rev-parse --verify HEAD) == "$head" ]] || fail 'HEAD changed during generation'
  git -C "$repo" diff --ignore-submodules=none --cached --quiet --no-ext-diff --no-textconv "$head" -- &&
    git -C "$repo" diff --ignore-submodules=none --quiet --no-ext-diff --no-textconv -- ||
    fail 'tracked changes detected; generation needs a clean tracked tree'
}

write_inventory() {
  local stage=$1
  mkdir -p "$stage/architecture"
  git -C "$repo" ls-tree -rz --name-only "$head" |
    jq -Rs --arg project "$project" --arg commit "$head" '
      split("\u0000") | map(select(length > 0)) as $all
      | [$all[] | select(test("^[a-zA-Z0-9_./+@ -]+$"))
         | select(test("(^|/)(vendor|node_modules|dist|build|third_party)/") | not)] as $paths
      | {schema_version: 1, project: $project, inventory_commit: $commit,
         tracked_files: ($all|length), documents: {},
         directories: ([$paths[] | select(contains("/")) | split("/")[0]] | unique),
         guides: [$paths[] | select(test("(^|/)(README([.]md)?|AGENTS[.]md|CONTRIBUTING[.]md)$";"i"))],
         build_files: [$paths[] | select(test("(^|/)(go[.](mod|work)|Makefile|Cargo[.]toml|pyproject[.]toml|package[.]json|Containerfile|Dockerfile|compose[.]ya?ml)$"))],
         entry_candidates: [$paths[] | select(test("(^|/)(main[.](go|rs|py)|__main__[.]py|manage[.]py)$"))],
         test_locations: ([$paths[] | select(test("(_test[.]go$|(^|/)tests?/|(^|/)test_.*[.]py$)"))
                           | split("/") | .[:-1] | join("/") | if . == "" then "." else . end] | unique)}
    ' > "$stage/manifest.json"

  jq -r '
    def section($heading; $items):
      "","## " + $heading, "",
      (if ($items|length)==0 then "No matches."
       else ($items[:30][] | "- `" + . + "`"),
            (if ($items|length)>30 then "More entries in manifest.json." else empty end)
       end);
    "# Repository inventory", "",
    "Git snapshot `" + .inventory_commit + "` (" + (.tracked_files|tostring) + " tracked files).",
    "Paths are hints from filenames. Verify behavior in the source.",
    section("Top-level directories"; .directories),
    section("Guides"; .guides),
    section("Build and dependency files"; .build_files),
    section("Possible entry points"; .entry_candidates),
    section("Test directories"; .test_locations)
  ' "$stage/manifest.json" > "$stage/architecture/inventory.md"
}

if [[ $1 == plan || $1 == update || $1 == apply ]]; then
  [[ -d $generated ]] || fail 'generate documentation first with $knowledge-init'
  [[ ! -L $repo/.serena && ! -L $repo/.serena/memories ]] || fail 'unsafe Serena project directory'
  status >/dev/null
  check_snapshot
  command -v python3 >/dev/null || fail 'rebuild the Project image with AGENT_KNOWLEDGE=true'
  if [[ $1 == update && $snapshot != "$head" ]] &&
     git -C "$repo" diff --ignore-submodules=none --quiet --no-ext-diff --no-textconv "$snapshot" "$head" --; then
    # Empty commits or a sequence of changes that fully cancel out.
    jq -nc --arg project "$project" --arg base "$snapshot" --arg commit "$head" \
      '{project:$project,base:$base,commit:$commit,topics:[],remove:[],unchanged:{},review:"Identical Git trees"}' |
      bash "$0" apply "$project"
    exit 0
  fi
  stage=
  if [[ $1 == apply ]]; then
    check_source
    stage=$(mktemp -d "$dest/.update.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    write_inventory "$stage/inventory"
  fi
  python3 -I -B /opt/isolated-agent/knowledge-update.py "$1" "$project" "$repo" "$dest" "$snapshot" "$head" "$stage"
  if [[ $1 == update ]]; then
    check_snapshot
    [[ $snapshot == "$head" ]] || fail 'documentation was not updated'
  fi
  exit 0
fi

if [[ $1 == search || $1 == context || $1 == audit || $1 == journal || $1 == record ]]; then
  [[ -d $dest ]] || fail 'no notes initialized for this project'
  status >/dev/null
  git -C "$repo" merge-base "$indexed" "$head" >/dev/null 2>&1 ||
    fail 'missing or unrelated inventory history'
  snapshot=
  if [[ -e $generated || -L $generated ]]; then
    check_snapshot
    git -C "$repo" merge-base "$snapshot" "$head" >/dev/null 2>&1 ||
      fail 'missing or unrelated documentation commit; verify checkout identity and history'
  fi
  dirty=clean
  git -C "$repo" diff --ignore-submodules=none --cached --quiet --no-ext-diff --no-textconv "$head" -- &&
    git -C "$repo" diff --ignore-submodules=none --quiet --no-ext-diff --no-textconv -- || dirty=dirty
  command -v python3 >/dev/null || fail 'rebuild the Project image with AGENT_KNOWLEDGE=true'
  if [[ $1 == audit || $1 == journal || $1 == record ]]; then
    set -- "$1" "$project" "$repo" "$project" "$indexed"
  fi
  exec python3 -I -B /opt/isolated-agent/knowledge-search.py "$dest" "$head" "$snapshot" "$dirty" "$1" "${@:3}"
fi

if [[ $1 == prepare || $1 == generate || $1 == publish ]]; then
  [[ ! -L $repo/.serena && ! -L $repo/.serena/memories ]] || fail 'unsafe Serena project directory'
  bash "$0" init "$project"
  if [[ -e $generated || -L $generated ]]; then
    check_snapshot
    [[ $1 != publish ]] || fail 'generated notes already exist'
    state=current
    [[ $snapshot == "$head" ]] || state=outdated
    echo "EXISTING $generated/INDEX.md ($snapshot, $state). No changes made."
    exit 0
  fi
  check_source
  if [[ $1 == prepare ]]; then
    printf 'READY project=%s commit=%s notes=%s\n' "$project" "$head" "$dest"
    exit 0
  fi
  if [[ $1 == generate ]]; then
    command -v codex >/dev/null || fail 'knowledge generation requires Codex'
    codex exec -C "$repo" "\$knowledge-init $project — use /etc/codex/skills/knowledge-init/SKILL.md for commit $head. Publish the initial documentation. Do not start another Codex process." </dev/null
    [[ -d $generated ]] || fail 'Codex did not publish documentation; see session output above'
    check_snapshot
    [[ $snapshot == "$head" ]] || fail 'Codex did not publish the requested commit'
    check_source
    echo "$generated/INDEX.md"
    exit 0
  fi

  stage=$(mktemp -d "$dest/.publish.XXXXXXXX")
  trap 'rm -rf -- "$stage"' EXIT
  # Cap untrusted input before parsing. Do not echo model output on errors.
  head -c 2097153 > "$stage/request"
  [[ $(wc -c < "$stage/request") -le 2097152 ]] || fail 'input exceeds 2 MiB'
  jq -es --arg project "$project" --arg head "$head" --arg mode publish -f /opt/isolated-agent/knowledge-publish.jq \
    "$stage/request" > "$stage/data.json" || fail 'invalid documentation payload'
  jq -r '.topics[].sources[]' "$stage/data.json" | sort -u > "$stage/paths"
  while IFS= read -r path; do
    entry=$(git -C "$repo" --literal-pathspecs ls-tree "$head" -- "$path")
    [[ $entry == "100644 blob "* || $entry == "100755 blob "* ]] &&
      [[ ${entry#*$'\t'} == "$path" ]] || fail 'source is not a regular tracked file at HEAD'
  done < "$stage/paths"

  mkdir "$stage/output"
  jq 'del(.topics[].body)' "$stage/data.json" > "$stage/output/manifest.json"
  jq -r '"# " + .project + " — " + .commit, "",
    (.topics[] | "- [" + .title + "](" + .id + ".md) — " + (.tags | join(", ")))' \
    "$stage/data.json" > "$stage/output/INDEX.md"
  jq -r '.topics[].id' "$stage/data.json" > "$stage/ids"
  while IFS= read -r id; do
    mkdir -p "$stage/output/${id%/*}"
    jq -er --arg id "$id" '.topics[] | select(.id == $id) |
      "# " + .title, "", .body, "", "## Sources", "",
      (.sources[] | "- `" + . + "`"),
      (if (.symbols|length) > 0 then "", "Symbols: " + (.symbols|join(", ")) else empty end)' \
      "$stage/data.json" > "$stage/output/$id.md"
  done < "$stage/ids"
  check_source
  mv -T --no-clobber "$stage/output" "$generated"
  [[ ! -d $stage/output ]] || fail 'another session published first'
  echo "$generated/INDEX.md"
  exit 0
fi

if [[ -e $dest ]]; then
  status
  if [[ $1 == status && ( -e $generated || -L $generated ) ]]; then
    check_snapshot
    state=current
    [[ $snapshot == "$head" ]] || state=outdated
    printf 'Documentation: %s (%s/INDEX.md)\n' "$state" "$generated"
  fi
  exit 0
fi
if [[ $1 == status ]]; then
  echo "Not initialized. Run: knowledge init $project"
  exit 0
fi

# Publish once, so an interrupted or competing init cannot overwrite notes.
stage=$(mktemp -d "$storage/.init.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage"/{architecture,features,integrations,decisions,troubleshooting,testing}
write_inventory "$stage"

cat > "$stage/INDEX.md" <<INDEX
# $name

Source: $repo
Snapshot: $head

- [Repository inventory](architecture/inventory.md) — guides, builds, entry points and tests.

Generated topics, when available: generated/INDEX.md

## Topics

Add one link per topic with short search terms. Use features/ for behavior,
integrations/ for external systems, decisions/ for verified rationale,
troubleshooting/ for incidents and testing/ for test procedures.
INDEX
mv -T --no-clobber "$stage" "$dest"
status
