#!/usr/bin/env bash
# Runs inside the agent. Only inspect committed paths, never project code or remotes.
set -euo pipefail
umask 077
export LC_ALL=C
workspace=/workspace
storage=/knowledge

fail() { printf 'knowledge: %s\n' "$*" >&2; exit 1; }
[[ $# -ge 1 && $# -le 2 && ( $1 == init || $1 == status ) ]] ||
  fail 'usage: knowledge {init|status} [project]'
project=${2:-.}
if [[ $project == . ]]; then
  repo=$workspace
  name=_root
else
  [[ $project =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || fail 'expected a direct repository directory name'
  repo=$workspace/$project
  name=$project
fi
[[ -d $storage && ! -L $storage ]] || fail 'enable AGENT_KNOWLEDGE and recreate the agent'
[[ -d $repo && ! -L $repo && -e $repo/.git && ! -L $repo/.git ]] ||
  fail 'expected a Git checkout in /workspace (specify PROJECT for a child repository)'
dest=$storage/$name
[[ ! -L $dest ]] || fail 'refusing a symlinked project directory'
head=$(git -C "$repo" rev-parse --verify 'HEAD^{commit}') || fail 'commit the project first'

status() {
  local manifest=$dest/manifest.json indexed state
  [[ -f $manifest && ! -L $manifest && -f $dest/INDEX.md && ! -L $dest/INDEX.md &&
     ! -L $dest/architecture && -f $dest/architecture/inventory.md &&
     ! -L $dest/architecture/inventory.md ]] ||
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

if [[ -e $dest ]]; then
  status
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

cat > "$stage/INDEX.md" <<INDEX
# $name

Source: $repo
Snapshot: $head

- [Repository inventory](architecture/inventory.md) — guides, builds, entry points and tests.

## Topics

Add one link per topic with short search terms. Use features/ for behavior,
integrations/ for external systems, decisions/ for verified rationale,
troubleshooting/ for incidents and testing/ for test procedures.
INDEX
mv -T --no-clobber "$stage" "$dest"
status
