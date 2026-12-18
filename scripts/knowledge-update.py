"""Plan Git deltas and publish a reviewed, project-scoped documentation patch."""
import ctypes
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], env=dict(
        os.environ, GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0"))


def changes(repo, *revisions):
    raw = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--find-renames", "--ignore-submodules=none",
              "--name-status", "-z", *revisions, "--")
    fields = iter(raw.decode("utf-8").split("\0")[:-1])
    rows = []
    for status in fields:
        row = {"status": status, "path": next(fields)}
        if status.startswith(("R", "C")):
            row["previous"] = row["path"]
            row["path"] = next(fields)
        rows.append(row)
    return rows


def tracked_edits(repo):
    return {"staged": changes(repo, "--cached", "HEAD"), "unstaged": changes(repo)}


def plan(repo, project, manifest, head):
    base = manifest["commit"]
    # Allow branch switches with common history, never adopt an unrelated checkout.
    try:
        git(repo, "merge-base", base, head)
    except subprocess.CalledProcessError:
        raise ValueError("missing or unrelated snapshot history; verify the checkout and its Git history") from None
    rows = changes(repo, base, head)
    topics = manifest["topics"]
    edits = tracked_edits(repo)
    for group in (rows, *edits.values()):
        for row in group:
            paths = {row["path"], row.get("previous")}
            row["topics"] = [t["id"] for t in topics if paths.intersection(t["sources"])]
    affected = {key for row in rows for key in row["topics"]}
    symbols = {symbol for t in topics if t["id"] in affected for symbol in t["symbols"]}
    related = [t["id"] for t in topics if t["id"] not in affected and symbols.intersection(t["symbols"])]
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")[:-1]
    return {"project": project, "base": base, "commit": head, "changes": rows,
            "affected": sorted(affected), "related_by_symbol": related,
            "unmapped": [r["path"] for r in rows if not r["topics"]],
            **edits, "untracked_excluded": untracked,
            "state": "dirty" if any(edits.values()) else "current" if base == head else "pending"}


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON field")
        result[key] = value
    return result


def merge_patch(old, delta, patch):
    require(isinstance(patch, dict) and set(patch) == {
        "project", "base", "commit", "topics", "remove", "unchanged", "review"
    }, "expected project, base, commit, topics, remove, unchanged and review")
    require(all(patch[k] == delta[k] for k in ("project", "base", "commit")),
            "stale or wrong-project update; run knowledge plan again")
    require(isinstance(patch["review"], str) and patch["review"].strip(), "missing change review")
    existing = {t["id"]: t for t in old["topics"]}
    require(isinstance(patch["topics"], list) and isinstance(patch["remove"], list)
            and isinstance(patch["unchanged"], dict), "invalid patch lists")
    replacements = {t["id"]: t for t in patch["topics"]}
    removed = set(patch["remove"])
    kept = set(patch["unchanged"])
    require(len(replacements) == len(patch["topics"]) and len(removed) == len(patch["remove"]),
            "duplicate patch entries")
    require(removed <= existing.keys() and kept <= existing.keys() and not removed & kept
            and not replacements.keys() & (removed | kept), "unknown or conflicting topic actions")
    require(all(isinstance(v, str) and v.strip() for v in patch["unchanged"].values()),
            "give a reason for each reviewed unchanged topic")
    require(set(delta["affected"]) <= replacements.keys() | removed | kept,
            "every directly affected topic needs a decision")
    # Use the same schema and secret checks as initial publication. Placeholder
    # bodies never reach disk: unaffected files are copied verbatim below.
    merged = {key: dict(t, body="preserved") for key, t in existing.items() if key not in removed}
    merged.update(replacements)
    request = dict(project=delta["project"], commit=delta["commit"], topics=list(merged.values()))
    args = ["jq", "-es", "--arg", "project", delta["project"], "--arg", "head", delta["commit"],
            "--arg", "mode", "publish", "-f", Path(__file__).with_name("knowledge-publish.jq")]
    validated = subprocess.check_output(args, input=json.dumps(request, ensure_ascii=False).encode())
    return json.loads(validated), set(replacements)


def render(stage, current, data, updated, repo):
    regular = set()
    for entry in git(repo, "ls-tree", "-rz", data["commit"]).split(b"\0"):
        if entry.startswith((b"100644 blob ", b"100755 blob ")):
            regular.add(entry.split(b"\t", 1)[1])
    index = [f"# {data['project']} — {data['commit']}", "",
             "[Inventory](inventory/architecture/inventory.md)", ""]
    for topic in data["topics"]:
        require(all(p.encode() in regular for p in topic["sources"]),
                "missing or non-regular source; review removed or renamed files")
        key = topic["id"]
        path = stage / (key + ".md")
        path.parent.mkdir(exist_ok=True)
        index.append(f"- [{topic['title']}]({key}.md) — {', '.join(topic['tags'])}")
        body = topic.pop("body")
        if key not in updated:
            original = current / (key + ".md")
            require(not original.parent.is_symlink() and stat.S_ISREG(original.lstat().st_mode),
                    "unsafe preserved topic")
            require(original.stat().st_size <= 262144, "oversized preserved topic")
            shutil.copy2(original, path)
            continue
        lines = ["# " + topic["title"], "", body, "", "## Sources", ""]
        lines.extend(f"- `{p}`" for p in topic["sources"])
        if topic["symbols"]:
            lines.extend(["", "Symbols: " + ", ".join(topic["symbols"])])
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (stage / "INDEX.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    require(len(encoded) <= 4194304, "updated manifest exceeds search limit")
    (stage / "manifest.json").write_bytes(encoded)


def exchange(stage, current):
    # Linux renameat2(RENAME_EXCHANGE) never exposes a partially updated index.
    # After success the shell's staging cleanup removes the previous snapshot.
    libc = ctypes.CDLL(None, use_errno=True)
    require(hasattr(libc, "renameat2"), "atomic directory exchange unavailable")
    if libc.renameat2(-100, os.fsencode(stage), -100, os.fsencode(current), 2):
        raise OSError(ctypes.get_errno(), "atomic snapshot exchange failed; previous notes retained")


def main(action, project, checkout, folder, base, head, tmp):
    repo, root = Path(checkout), Path(folder)
    current = root / "generated"
    manifest = current / "manifest.json"
    original = manifest.read_bytes()
    old = json.loads(original)
    require(old["project"] == project and old["commit"] == base, "snapshot changed; retry")
    delta = plan(repo, project, old, head)
    if action == "plan":
        print(json.dumps(delta, ensure_ascii=False, indent=2))
        return
    require(delta["state"] != "dirty", "tracked changes detected; inspect knowledge plan")
    if action == "update":
        if base == head:
            print("Already current. No model call.")
            return
        prompt = (f"$knowledge-update {project} — follow /etc/codex/skills/knowledge-update/SKILL.md "
                  f"for {base} to {head}. Do not start another Codex process.")
        subprocess.run(["codex", "exec", "-C", repo, prompt], stdin=subprocess.DEVNULL, check=True)
        require(json.loads(manifest.read_bytes())["commit"] == head, "no update published for requested HEAD")
        require(git(repo, "rev-parse", "HEAD").decode().strip() == head, "HEAD moved during update")
        require(not any(tracked_edits(repo).values()), "tracked files changed during update")
        return

    require(action == "apply" and base != head, "nothing to apply")
    raw = sys.stdin.buffer.read(2097153)
    require(len(raw) <= 2097152, "patch exceeds 2 MiB")
    patch = json.loads(raw, object_pairs_hook=unique_fields)
    data, updated = merge_patch(old, delta, patch)
    stage = Path(tmp)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        require(manifest.read_bytes() == original, "another update was published first")
        # Never discard unindexed material placed inside generated/ by hand.
        managed = {"manifest.json", "INDEX.md", "inventory/manifest.json",
                   "inventory/architecture/inventory.md"}
        managed.update(t["id"] + ".md" for t in old["topics"])
        for path in current.rglob("*"):
            require(not path.is_symlink() and (path.is_dir() or
                    (path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 4194304
                     and str(path.relative_to(current)) in managed)),
                    "unexpected file in generated/; move manual notes outside it")
        render(stage, current, data, updated, repo)
        require(not any(tracked_edits(repo).values()) and git(repo, "rev-parse", "HEAD").decode().strip() == head,
                "checkout changed while preparing update")
        exchange(stage, current)
    finally:
        os.close(fd)
    print(f"Published {head[:12]}: {len(updated)} written, {len(patch['remove'])} removed, "
          f"{len(data['topics']) - len(updated)} preserved")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"knowledge update failed: {exc}")
