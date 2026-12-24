"""Project journal and structural audit. Called from the isolated knowledge CLI."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def read_note(root, relative, maximum, header=False):
    # Open components relative to their parent so links cannot redirect a read.
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = relative.split("/")
        for i, part in enumerate(parts):
            if part in ("", ".", ".."):
                raise ValueError("invalid note path")
            flags = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY
            if i < len(parts) - 1:
                flags |= os.O_DIRECTORY
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > maximum:
            raise ValueError("unsafe or oversized note")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.readline(maximum + 1).rstrip(b"\n") if header else stream.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError("oversized note")
        return raw.decode("utf-8")
    finally:
        os.close(fd)


STATES = {"decision": ("accepted", "superseded"), "troubleshooting": ("failed", "resolved"),
          "task": ("active", "completed", "blocked")}
SLUG = r"[a-z0-9][a-z0-9-]{0,63}"
FILE = re.compile(rf"({SLUG})[.]([0-9]{{6}})[.]md")
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[\w]{20,}|gh[pousr]_\w{20,}|https?://[^/ ]+:[^/ ]+@", re.I)


def directory(kind, state):
    if kind == "task":
        return "tasks/" + state
    return "decisions" if kind == "decision" else "troubleshooting"


def history(root):
    paths = {}
    for kind, states in STATES.items():
        for folder in sorted({directory(kind, state) for state in states}):
            base = root / folder
            if base.parent.is_symlink() or base.is_symlink():
                raise ValueError("unsafe journal directory")
            if not base.exists():
                continue
            for file in base.iterdir():
                match = FILE.fullmatch(file.name)
                if match:
                    info = file.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                        raise ValueError("unsafe journal revision")
                    key = (kind, match[1])
                    revision = int(match[2])
                    versions = paths.setdefault(key, {})
                    if not revision or revision in versions:
                        raise ValueError("ambiguous journal revision")
                    versions[revision] = str(file.relative_to(root))
    for versions in paths.values():
        if max(versions) != len(versions):
            raise ValueError("incomplete journal history")
    return paths


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def latest(root, paths=None):
    if paths is None:
        paths = history(root)
    for (kind, slug), versions in sorted(paths.items()):
        path = versions[len(versions)]
        header = read_note(root, path, 65536, header=True)
        if not header.startswith("<!-- ") or not header.endswith(" -->"):
            raise ValueError("invalid journal header")
        note = json.loads(header[5:-4], object_pairs_hook=unique_fields)
        project = "." if root.name == "_root" else root.name.replace("@", "/")
        if (note["project"] != project or not isinstance(note["title"], str)
                or not isinstance(note["tags"], list) or not all(isinstance(t, str) for t in note["tags"])
                or note["kind"] != kind or note["id"] != slug or note["revision"] != len(versions)
                or note["state"] not in STATES[kind] or directory(kind, note["state"]) != str(Path(path).parent)):
            raise ValueError("invalid journal metadata")
        yield dict(note, path=path)


def append(root, repo, project, head, dirty, raw):
    if len(raw) > 65536:
        raise ValueError("record exceeds 64 KiB")
    note = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(note, dict) or set(note) != {"project", "kind", "id", "state", "revision", "title", "tags", "body"}:
        raise ValueError("expected project, kind, id, state, revision, title, tags and body")
    kind, slug, state = note["kind"], note["id"], note["state"]
    body = note.pop("body")
    if (note["project"] != project or kind not in STATES or state not in STATES[kind]
            or not re.fullmatch(SLUG, slug) or type(note["revision"]) is not int
            or not isinstance(note["tags"], list) or len(note["tags"]) > 24
            or not all(isinstance(s, str) and s.strip() and s.isprintable() and len(s) <= 150
                       for s in [note["title"], *note["tags"]])
            or not isinstance(body, str) or not body.strip() or len(body) > 8000 or "\0" in body
            or SECRET.search(json.dumps([note, body], ensure_ascii=False))):
        raise ValueError("invalid record or possible credential")
    paths = history(root)
    list(latest(root, paths))  # Reject corrupt headers before appending.
    revision = len(paths.get((kind, slug), {})) + 1
    if revision != note["revision"] or revision > 999999:
        raise ValueError("stale revision; inspect knowledge journal")
    note.update(commit=head, tracked=dirty, recorded=datetime.now(timezone.utc).isoformat())
    base = root / directory(kind, state)
    base.mkdir(parents=True, exist_ok=True)
    target = base / f"{slug}.{revision:06}.md"
    header = json.dumps(note, ensure_ascii=False).replace(">", r"\u003e")
    text = f"<!-- {header} -->\n# {note['title']} ({state})\n\n{body}\n"
    if len(text.encode()) > 65536:
        raise ValueError("encoded record exceeds 64 KiB")
    with tempfile.NamedTemporaryFile(dir=base, mode="w", encoding="utf-8") as tmp:
        tmp.write(text)
        tmp.flush()
        if git(repo, "rev-parse", "HEAD").decode().strip() != head:
            raise ValueError("HEAD moved; retry")
        os.link(tmp.name, target)
    print(target.relative_to(root))


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def audit(root, repo, head, snapshot, indexed, dirty, notes, link):
    findings = []
    if not snapshot:
        findings.append({"issue": "no-generated-documentation"})
    if indexed != head:
        findings.append({"issue": "outdated-inventory"})
    if dirty == "dirty":
        findings.append({"issue": "tracked-edits"})
    titles = {}
    for line in read_note(root, "INDEX.md", 262144).splitlines():
        match = link.fullmatch(line)
        if match:
            titles.setdefault(match[1].casefold(), []).append(match[2])
            try:
                if not read_note(root, match[2], 262144).strip():
                    raise ValueError("empty")
            except (OSError, ValueError):
                findings.append({"issue": "invalid-manual-link", "path": match[2]})
    for note in notes:
        titles.setdefault(note["title"].casefold(), []).append(note["path"])
    if snapshot:
        data = json.loads(read_note(root, "generated/manifest.json", 4194304))
        if data["commit"] != snapshot:
            raise ValueError("snapshot changed; retry")
        index = read_note(root, "generated/INDEX.md", 4194304)
        if snapshot != head:
            findings.append({"issue": "outdated-documentation"})
        changed = set(git(repo, "diff", "--no-renames", "--no-ext-diff", "--no-textconv",
                          "--name-only", "-z", snapshot, head, "--").split(b"\0"))
        tracked = {e.split(b"\t", 1)[1] for e in git(repo, "ls-tree", "-rz", head).split(b"\0")
                   if e.startswith((b"100644 blob ", b"100755 blob "))}
        for topic in data["topics"]:
            key = topic["id"]
            path = "generated/" + key + ".md"
            titles.setdefault(topic["title"].casefold(), []).append(path)
            page = read_note(root, path, 262144)
            if (f"]({key}.md)" not in index or not page.startswith("# " + topic["title"] + "\n")
                    or any("- `" + p + "`" not in page for p in topic["sources"])):
                findings.append({"issue": "inconsistent-page", "topic": key})
            for source in topic["sources"]:
                if source.encode() not in tracked or source.encode() in changed:
                    issue = "changed-source" if source.encode() in tracked else "missing-source"
                    findings.append({"issue": issue, "topic": key, "source": source})
    for paths in titles.values():
        if len(paths) > 1:
            findings.append({"issue": "review-overlap", "paths": paths})
    return findings


def run(mode, root, head, snapshot, dirty, repo, project, indexed, raw, link):
    if mode == "record":
        return append(root, repo, project, head, dirty, raw)
    paths = history(root)
    notes = list(latest(root, paths))
    result = dict(project=project, head=head)
    if mode == "audit":
        result["findings"] = audit(root, repo, head, snapshot, indexed, dirty, notes, link)
    else:
        for note in notes:
            note["history"] = [path for _, path in sorted(paths[note["kind"], note["id"]].items())]
        result["records"] = notes
    print(json.dumps(result, ensure_ascii=False, indent=2))
