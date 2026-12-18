"""Rank one project's indexed topics. Read page bodies only for selected excerpts."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

TOPIC = r"(?:architecture|features|testing|integrations|decisions|troubleshooting)/[a-z0-9][a-z0-9-]*"
LINK = re.compile(r"^\s*[-*] \[([^\]\n]{1,150})\]\((" + TOPIC + r"\.md)\)(.*)$")
WORD = re.compile(r"[^\W_]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def read_note(root, relative, maximum):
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
            raw = stream.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError("oversized note")
        return raw.decode("utf-8")
    finally:
        os.close(fd)


def fold(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def words(text):
    return set(WORD.findall(fold(text))) | set(WORD.findall(fold(CAMEL.sub(" ", text))))


def clean(text):
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def topics(root, snapshot):
    seen = set()
    for line in read_note(root, "INDEX.md", 262144).splitlines():
        match = LINK.fullmatch(line)
        if match and match[2] not in seen and len(match[2]) <= 99:
            title, path, tags = match.groups()
            seen.add(path)
            yield path, title, [tags[:512]], [], []
    if snapshot:
        data = json.loads(read_note(root, "generated/manifest.json", 4194304))
        if data["commit"] != snapshot:
            raise ValueError("snapshot changed during lookup")
        for topic in data["topics"]:
            if not re.fullmatch(TOPIC, topic["id"]):
                raise ValueError("invalid topic ID")
            yield ("generated/" + topic["id"] + ".md", topic["title"],
                   topic["tags"], topic["symbols"], topic["sources"])


def rank(query, terms, entry):
    path, title, tags, symbols, sources = entry
    slug = path.split("/")[-1][:-3]
    fields = [(symbols, 10), ([slug, title], 8), (tags, 6), (sources, 4)]
    weights = {}
    exact = 0
    for values, weight in fields:
        for value in values:
            if fold(value) == query:
                exact = max(exact, weight)
            for word in terms & words(value):
                weights[word] = max(weight, weights.get(word, 0))
    return (len(weights), exact, sum(weights.values()))


def excerpt(text, terms, size):
    # Prefer the paragraph covering most query terms. Keep surrounding context.
    paragraphs = [clean(p) for p in re.split(r"\n\s*\n", text.partition("\n## Sources\n")[0])]
    if paragraphs and paragraphs[0].startswith("# ") and len(paragraphs) > 1:
        paragraphs.pop(0)
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        return ""
    best = max(range(len(paragraphs)), key=lambda i: len(terms & words(paragraphs[i])))
    text = " ".join(paragraphs[best:])
    if len(text) <= size:
        return text
    pos = next((m.start() for m in WORD.finditer(text) if terms & words(m.group())), 0)
    start = min(max(0, pos - size // 4), len(text) - size + 2)
    return ("…" if start else "") + text[start:start + size - 2] + "…"


def main():
    root, head, snapshot, dirty, mode = sys.argv[1:6]
    parser = argparse.ArgumentParser(prog="knowledge " + mode + " PROJECT")
    parser.add_argument("query")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--chars", type=int, default=3200)
    args = parser.parse_args(sys.argv[6:])
    if not 1 <= args.limit <= 10 or not 256 <= args.chars <= 12000:
        parser.error("limit must be 1..10 and chars must be 256..12000")
    terms = words(args.query)
    if not terms or len(args.query) > 512 or len(terms) > 32:
        parser.error("provide 1..32 keywords in at most 512 characters")
    query = fold(args.query.strip())
    hits = []
    for entry in topics(Path(root), snapshot):
        score = rank(query, terms, entry)
        if score[0]:
            hits.append((score, entry))
    hits.sort(key=lambda hit: (tuple(-x for x in hit[0]), hit[1][0]))
    if hits and mode == "context":
        coverage = hits[0][0][0]
        hits = [hit for hit in hits if hit[0][0] == coverage]
    hits = hits[:args.limit]
    lines = []
    if snapshot and snapshot != head:
        lines.append(f"OUTDATED: notes {snapshot[:12]}, HEAD {head[:12]}. Verify in source.")
    if dirty == "dirty":
        lines.append("Tracked changes: verify against the working tree.")
    if not hits:
        lines.append("No indexed matches. Try a symbol, a tag or a source path.")
    remaining = args.chars - 1 - sum(len(line) + 1 for line in lines)
    for i, (_, entry) in enumerate(hits):
        path, title, _, symbols, sources = entry
        header = f"{path} | {clean(title)}"
        if len(header) > remaining:
            header = header[:remaining - 1] + "…"
        remaining -= len(header) + 1
        lines.append(header)
        if remaining < 64:
            break
        share = remaining // (len(hits) - i)
        if mode == "context" and share < 64:
            share = remaining
        if mode == "context":
            body = read_note(root, path, 262144)
            detail = excerpt(body, terms, share - 4)
        else:
            detail = clean(" ".join(symbols[:2] + sources[:2]))[:max(0, share - 4)]
        if detail:
            lines.append("  " + detail)
            remaining -= len(detail) + 3
        if remaining < 64:
            break
    print("\n".join(lines)[:args.chars - 1])


if __name__ == "__main__":
    try:
        # Keep the selected manifest and its page bodies in one generation.
        lock = os.open(sys.argv[1], os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock, fcntl.LOCK_SH)
            main()
        finally:
            os.close(lock)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"knowledge lookup failed: {exc}")
