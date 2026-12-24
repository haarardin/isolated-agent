"""Exercise the in-container CLI against real Git trees in a temporary workspace."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("deps", ROOT / "scripts/dependencies.py")
deps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deps)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.storage = self.root / "knowledge"
        self.storage.mkdir()
        self.command = self.root / "knowledge.sh"
        script = (ROOT / "scripts/knowledge.sh").read_text()
        script = script.replace("/opt/isolated-agent/knowledge-publish.jq",
                                str(ROOT / "scripts/knowledge-publish.jq"))
        script = script.replace("/opt/isolated-agent/knowledge-search.py",
                                str(ROOT / "scripts/knowledge-search.py"))
        script = script.replace("/opt/isolated-agent/knowledge-update.py",
                                str(ROOT / "scripts/knowledge-update.py"))
        self.command.write_text(script.replace("workspace=/workspace", f'workspace="{self.workspace}"')
                                .replace("storage=/knowledge", f'storage="{self.storage}"'))

    def cli(self, *args, ok=True, data=None):
        result = subprocess.run(["bash", self.command, *args], input=data, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def repo(self, name):
        repo = self.workspace / name
        repo.mkdir(exist_ok=True)
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.org",
                            "-c", "commit.gpgsign=false", *args], cwd=repo, check=True,
                           capture_output=True)
        git("init")
        for path in ("README.md", "go.mod", "cmd/api/main.go", "pkg/api_test.go",
                     "vendor/external/main.go", "bad\nname/main.go"):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("do not copy contents")
        git("add", ".")
        git("commit", "-m", "initial")
        return git

    def test_nested_names_do_not_collide(self):
        for parent in ("sipdeps", "sipprojects"):
            (self.workspace / parent).mkdir()
            project = parent + "/base-images"
            self.repo(project)
            self.cli("init", project)
            self.cli("status", project)
            manifest = self.storage / (parent + "@base-images") / "manifest.json"
            self.assertEqual(json.loads(manifest.read_text())["project"], project)
        (self.workspace / "alias").symlink_to(self.workspace / "sipdeps")
        self.cli("init", "alias/base-images", ok=False)

    def test_inventory_and_repeated_init(self):
        git = self.repo("api")
        self.assertIn("Not initialized", self.cli("status", "api"))
        self.assertFalse((self.storage / "api").exists())
        self.assertIn("current", self.cli("init", "api"))
        folder = self.storage / "api"
        manifest = json.loads((folder / "manifest.json").read_text())
        self.assertEqual(manifest["entry_candidates"], ["cmd/api/main.go"])
        self.assertEqual(manifest["test_locations"], ["pkg"])
        notes = (folder / "architecture/inventory.md").read_text()
        self.assertIn("go.mod", notes)
        self.assertNotIn("do not copy", notes)
        (folder / "INDEX.md").write_text("manual notes")
        git("commit", "--allow-empty", "-m", "next")
        self.assertIn("outdated", self.cli("status", "api"))
        self.assertIn("outdated", self.cli("init", "api"))
        self.assertEqual((folder / "INDEX.md").read_text(), "manual notes")
        self.assertEqual(json.loads((folder / "manifest.json").read_text()), manifest)

    def test_incomplete_or_ambiguous_snapshot_fails_closed(self):
        self.repo("api")
        self.cli("init", "api")
        folder = self.storage / "api"
        manifest = folder / "manifest.json"
        original = manifest.read_text()
        manifest.write_text(original + original)
        self.cli("status", "api", ok=False)
        manifest.write_text(original)
        (folder / "architecture/inventory.md").unlink()
        self.cli("status", "api", ok=False)
        self.cli("init", "api", ok=False)

    def test_single_checkout_and_boundaries(self):
        self.repo(".")
        self.cli("init")
        self.assertTrue((self.storage / "_root/INDEX.md").is_file())
        for name in ("..", "../outside", "child/sub", "_root", "/tmp", "missing"):
            self.cli("init", name, ok=False)
        (self.workspace / "alias").symlink_to(self.workspace)
        self.cli("init", "alias", ok=False)
        self.repo("api")
        (self.storage / "api").symlink_to(self.workspace)
        self.cli("init", "api", ok=False)
        self.assertFalse((self.workspace / "INDEX.md").exists())

    def payload(self, project="api"):
        repo = self.workspace / project
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        return dict(project=project, commit=sha, topics=[
            dict(id=topic, title=topic.split("/")[1], tags=["startup", "запуск"],
                 sources=[source], symbols=["main"] if topic.startswith("features") else [],
                 body="Verified documentation\n\nSecond paragraph.")
            for topic, source in [("architecture/overview", "go.mod"),
                                  ("features/startup", "cmd/api/main.go"),
                                  ("testing/strategy", "pkg/api_test.go")]])

    def test_publish_preserves_notes_and_separate_snapshot(self):
        git = self.repo("api")
        self.assertIn("READY", self.cli("prepare", "api"))
        folder = self.storage / "api"
        (folder / "INDEX.md").write_text("handwritten")
        git("commit", "--allow-empty", "-m", "newer")
        payload = self.payload()
        self.cli("publish", "api", data=json.dumps(payload))
        generated = folder / "generated"
        self.assertIn("запуск", (generated / "INDEX.md").read_text())
        self.assertIn("cmd/api/main.go", (generated / "features/startup.md").read_text())
        self.assertEqual((folder / "INDEX.md").read_text(), "handwritten")
        self.assertEqual(json.loads((generated / "manifest.json").read_text())["commit"], payload["commit"])
        status = self.cli("status", "api")
        self.assertIn("Inventory: outdated", status)
        self.assertIn("Documentation: current", status)
        self.assertIn("EXISTING", self.cli("generate", "api"))
        self.cli("publish", "api", data=json.dumps(payload), ok=False)
        git("commit", "--allow-empty", "-m", "newer still")
        self.assertIn("Documentation: outdated", self.cli("status", "api"))
        (generated / "features/startup.md").unlink()
        self.cli("status", "api", ok=False)
        self.cli("generate", "api", ok=False)

    def test_invalid_publication_is_atomic(self):
        git = self.repo("api")
        (self.workspace / "api/link").symlink_to("go.mod")
        git("add", "link")
        git("commit", "-m", "link")
        folder = self.storage / "api"
        for field, value in [("id", "../unsafe"), ("id", "features/startup"),
                             ("sources", ["missing"]), ("sources", ["link"]),
                             ("sources", ["../api/README.md"]), ("sources", [".env"]),
                             ("body", "ghp_" + "X"*30), ("body", ""), ("tags", [])]:
            with self.subTest(field=field, value=value):
                payload = self.payload()
                payload["topics"][0][field] = value
                self.cli("publish", "api", data=json.dumps(payload), ok=False)
                self.assertFalse((folder / "generated").exists())
                self.assertFalse(list(folder.glob(".publish.*")))
        payload = self.payload()
        for bad in [dict(payload, project="other"), dict(payload, commit="bad")]:
            self.cli("publish", "api", data=json.dumps(bad), ok=False)
        (self.workspace / "api/go.mod").write_text("dirty")
        self.cli("prepare", "api", ok=False)
        self.cli("publish", "api", data=json.dumps(payload), ok=False)
        self.assertFalse((folder / "generated").exists())

    def test_status_rejects_duplicate_and_invalid_topic_metadata(self):
        self.repo("api")
        self.cli("publish", "api", data=json.dumps(self.payload()))
        path = self.storage / "api/generated/manifest.json"
        original = path.read_text()
        for change in ({"id": "features/startup"}, {"tags": []}, {"sources": ["../outside"]},
                       {"symbols": "not a list"}, {"title": ""}):
            manifest = json.loads(original)
            manifest["topics"][0].update(change)
            path.write_text(json.dumps(manifest))
            with self.subTest(change=change):
                self.cli("status", "api", ok=False)

    def test_staged_changes_masked_by_worktree(self):
        git = self.repo("api")
        path = self.workspace / "api/go.mod"
        original = path.read_text()
        path.write_text("staged only")
        git("add", "go.mod")
        path.write_text(original)
        self.cli("prepare", "api", ok=False)

    def test_generate_runs_only_once_and_checks_result(self):
        self.repo("api")
        fake = self.root / "codex"
        fake.write_text("#!/bin/bash\nexit 0\n")
        fake.chmod(0o700)
        with mock.patch.dict(os.environ, {"PATH": str(self.root) + ":" + os.environ["PATH"]}):
            self.cli("generate", "api", ok=False)
            fixture = self.root / "fixture.json"
            fixture.write_text(json.dumps(self.payload()))
            fake.write_text(f"""#!/bin/bash
set -eu
[[ $1 == exec && $2 == -C && $3 == '{self.workspace}/api' && $4 == '$knowledge-init api '* ]]
bash '{self.command}' publish api < '{fixture}'
""")
            self.cli("generate", "api")
            self.assertIn("EXISTING", self.cli("generate", "api"))

    def publish_search_fixture(self):
        git = self.repo("api")
        payload = self.payload()
        payload["topics"][0]["tags"] = ["watchdog", "обзор"]
        payload["topics"][1].update(
            tags=["watchdog", "контроль", "таймаут", "отчёт"],
            symbols=["Watchdog", "HandleFeedTimeout"],
            body="General.\n\n" + "large " * 300 + "таймаут: закрыть разрешение на торговлю.")
        payload["topics"][2]["tags"] = ["тесты", "watchdog"]
        self.cli("publish", "api", data=json.dumps(payload, ensure_ascii=False))
        return git

    def test_search_rank_bilingual_symbols_and_paths(self):
        self.publish_search_fixture()
        for query in ("Watchdog", "handle feed timeout", "cmd/api/main.go",
                      "КОНТРОЛЬ таймаут", "ОТЧЕТ", "HandleFeedTimeout"):
            result = self.cli("search", "api", query, "--limit", "1")
            self.assertTrue(result.startswith("generated/features/startup.md"), (query, result))
            self.assertNotIn("General.", result)
        result = self.cli("search", "api", "Watchdog")
        self.assertLess(result.index("architecture/overview"), result.index("testing/strategy"))
        self.assertIn("No indexed matches", self.cli("search", "api", "other[.*]"))
        self.assertIn("No indexed matches", self.cli("search", "api", "торговлю"))
        for args in (("",), ("*",), ("x", "--chars", "12"), ("x", "--limit", "11"),
                     ("x", "--limit", "0"), ("x", "--chars", "12001")):
            self.cli("context", "api", *args, ok=False)

    def test_query_survives_make_and_compose_dispatch(self):
        podman = self.root / "podman"
        compose = self.root / "podman-compose"
        podman.write_text("#!/bin/sh\nexit 0\n")
        compose.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        for script in (podman, compose):
            script.chmod(0o700)
        env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"])
        query = "Контроль $test; watch dog"
        output = subprocess.check_output(
            ["make", "--no-print-directory", "knowledge-context", "AGENT_KNOWLEDGE=true",
             "PROJECT=api", "QUERY=" + query, "LIMIT=2", "CHARS=333"], cwd=ROOT, env=env, text=True)
        self.assertEqual(output.splitlines()[-8:],
                         ["knowledge", "context", "api", query, "--limit", "2", "--chars", "333"])

    def test_context_is_bounded_and_reads_only_hits(self):
        git = self.publish_search_fixture()
        folder = self.storage / "api/generated"
        # The unselected page is not valid UTF-8. Opening it would fail.
        (folder / "testing/strategy.md").write_bytes(bytes([255]))
        self.assertIn("features/startup.md", self.cli("context", "api", "watchdog таймаут"))
        self.assertIn("testing/strategy.md", self.cli("search", "api", "watchdog таймаут"))
        self.cli("context", "api", "тесты", ok=False)
        result = self.cli("context", "api", "таймаут", "--chars", "256")
        self.assertLessEqual(len(result), 256)
        self.assertIn("закрыть разрешение", result)
        self.assertNotIn("General.", result)
        self.assertLessEqual(len(self.cli("search", "api", "watchdog", "--chars", "256")), 256)
        git("commit", "--allow-empty", "-m", "changed")
        (self.workspace / "api/go.mod").write_text("dirty")
        self.assertIn("features/startup.md", self.cli("context", "api", "watchdog таймаут"))
        self.assertIn("testing/strategy.md", self.cli("search", "api", "watchdog таймаут"))
        self.cli("context", "api", "тесты", ok=False)
        result = self.cli("context", "api", "таймаут", "--chars", "256")
        self.assertIn("OUTDATED", result)
        self.assertIn("Tracked changes", result)
        self.assertLessEqual(len(result), 256)

    def test_manual_index_and_project_boundaries(self):
        self.repo("api")
        self.repo("web")
        self.cli("init", "api")
        self.cli("init", "web")
        root = self.storage / "api"
        (root / "INDEX.md").write_text(
            "- [Login](features/login.md) — вход, авторизация\n"
            "- [Escape](../web/INDEX.md) — danger\n")
        note = root / "features/login.md"
        note.write_text("Проект API")
        self.assertIn("Проект API", self.cli("context", "api", "Вход"))
        self.assertIn("No indexed matches", self.cli("context", "web", "Вход"))
        self.assertIn("No indexed matches", self.cli("context", "api", "danger"))
        note.unlink()
        note.symlink_to(self.storage / "web/INDEX.md")
        self.cli("context", "api", "Вход", ok=False)
        self.cli("context", "../api", "Вход", ok=False)

    def test_unknown_snapshot_does_not_return_other_repository_notes(self):
        self.publish_search_fixture()
        path = self.storage / "api/generated/manifest.json"
        data = json.loads(path.read_text())
        data["commit"] = "0" * 40
        path.write_text(json.dumps(data))
        self.cli("search", "api", "watchdog", ok=False)

    def update_fixture(self):
        git = self.repo("api")
        payload = self.payload()
        payload["topics"][2]["symbols"] = ["main"]
        self.cli("publish", "api", data=json.dumps(payload))
        return git, self.workspace / "api", self.storage / "api/generated"

    def update_patch(self):
        plan = json.loads(self.cli("plan", "api"))
        return dict(project="api", base=plan["base"], commit=plan["commit"], topics=[],
                    remove=[], unchanged={}, review="Reviewed changed code and calls")

    def test_orphan_branch_cannot_reuse_snapshot(self):
        git, _, _ = self.update_fixture()
        git("checkout", "--orphan", "other")
        git("commit", "-m", "unrelated")
        for args in (("plan", "api"), ("context", "api", "startup"), ("update", "api")):
            self.cli(*args, ok=False)

    def test_duplicate_patch_and_hardlinked_page_rejected(self):
        git, _, folder = self.update_fixture()
        git("commit", "--allow-empty", "-m", "empty")
        patch = json.dumps(self.update_patch())
        self.cli("apply", "api", data='{"remove":["features/startup"],' + patch[1:], ok=False)
        page = folder / "features/startup.md"
        os.link(page, self.root / "other")
        self.cli("update", "api", ok=False)
        self.assertEqual(json.loads(self.cli("plan", "api"))["state"], "pending")

    def test_plan_and_refresh_only_affected_topics(self):
        git, repo, folder = self.update_fixture()
        self.assertIn("Already current", self.cli("update", "api"))
        manual = folder.parent / "features/local.md"
        manual.write_text("manual")
        preserved = folder / "testing/strategy.md"
        before = (preserved.read_bytes(), preserved.stat().st_mtime_ns)
        git("mv", "cmd/api/main.go", "cmd/api/start.go")
        (repo / "new.go").write_text("new file")
        git("add", "new.go")
        git("commit", "-m", "rename and add")
        plan = json.loads(self.cli("plan", "api"))
        self.assertEqual(plan["affected"], ["features/startup"])
        self.assertEqual(plan["related_by_symbol"], ["testing/strategy"])
        self.assertEqual(plan["unmapped"], ["new.go"])
        self.assertIn("cmd/api/main.go", [r.get("previous") for r in plan["changes"]])
        patch = self.update_patch()
        changed = self.payload()["topics"][1]
        changed.update(sources=["cmd/api/start.go"], body="Updated start", tags=["bootstrap"])
        patch["topics"] = [changed]
        self.assertIn("2 preserved", self.cli("apply", "api", data=json.dumps(patch)))
        self.assertEqual(before, (preserved.read_bytes(), preserved.stat().st_mtime_ns))
        self.assertEqual(manual.read_text(), "manual")
        self.assertIn("Updated start", self.cli("context", "api", "bootstrap"))
        self.assertIn("cmd/api/start.go", (folder / "features/startup.md").read_text())
        self.assertNotIn("cmd/api/main.go", (folder / "inventory/architecture/inventory.md").read_text())
        self.assertEqual(json.loads((folder / "inventory/manifest.json").read_text())["inventory_commit"],
                         plan["commit"])
        self.assertIn("Inventory: current", self.cli("status", "api"))
        self.assertIn("Documentation: current", self.cli("status", "api"))
        self.cli("apply", "api", data=json.dumps(patch), ok=False)
        self.assertFalse(list(folder.parent.glob(".update.*")))

    def test_deleted_sources_and_rejected_patches_preserve_snapshot(self):
        git, repo, folder = self.update_fixture()
        git("rm", "cmd/api/main.go")
        git("commit", "-m", "deleted")
        patch = self.update_patch()
        original = (folder / "manifest.json").read_bytes()
        for change in ({}, {"base": "bad"}, {"commit": "bad"}, {"project": "other"},
                       {"unchanged": {"features/startup": "no change"}},
                       {"remove": ["features/startup"]}, {"topics": [{"id": "../unsafe"}]}):
            self.cli("apply", "api", data=json.dumps(dict(patch, **change)), ok=False)
            self.assertEqual((folder / "manifest.json").read_bytes(), original)
            self.assertFalse(list(folder.parent.glob(".update.*")))
        topic = self.payload()["topics"][1]
        topic.update(id="features/replacement", sources=["go.mod"])
        patch.update(remove=["features/startup"], topics=[topic])
        self.cli("apply", "api", data=json.dumps(patch))
        self.assertFalse((folder / "features/startup.md").exists())
        self.assertTrue((folder / "features/replacement.md").is_file())

    def test_dirty_and_pending_changes(self):
        git, repo, folder = self.update_fixture()
        (repo / "go.mod").write_text("staged")
        git("add", "go.mod")
        (repo / "README.md").write_text("unstaged")
        (repo / "other.go").write_text("untracked")
        plan = json.loads(self.cli("plan", "api"))
        self.assertEqual(plan["state"], "dirty")
        self.assertEqual(plan["untracked_excluded"], ["other.go"])
        self.assertEqual(plan["staged"][0]["path"], "go.mod")
        self.assertEqual(plan["staged"][0]["topics"], ["architecture/overview"])
        self.assertEqual(plan["unstaged"][0]["path"], "README.md")
        self.cli("update", "api", ok=False)
        git("commit", "-am", "changes")
        patch = self.update_patch()
        patch["unchanged"] = {"architecture/overview": "No behavior change"}
        git("commit", "--allow-empty", "-m", "moved")
        self.cli("apply", "api", data=json.dumps(patch), ok=False)
        patch["commit"] = self.payload()["commit"]
        self.cli("apply", "api", data=json.dumps(patch))
        self.assertEqual(json.loads(self.cli("plan", "api"))["state"], "current")

    def test_empty_diff_advances_without_codex_and_protects_unknown_notes(self):
        git, repo, folder = self.update_fixture()
        git("commit", "--allow-empty", "-m", "empty")
        local = folder / "extra.md"
        local.write_text("manual")
        self.cli("update", "api", ok=False)
        self.assertEqual(local.read_text(), "manual")
        local.unlink()
        self.assertIn("3 preserved", self.cli("update", "api"))
        self.assertIn("Already current", self.cli("update", "api"))

    def test_update_dispatch_checks_codex_publication(self):
        git, repo, folder = self.update_fixture()
        (repo / "go.mod").write_text("new module")
        git("commit", "-am", "change")
        fake = self.root / "codex"
        fake.write_text("#!/bin/bash\nexit 0\n")
        fake.chmod(0o700)
        with mock.patch.dict(os.environ, {"PATH": str(self.root) + ":" + os.environ["PATH"]}):
            self.cli("update", "api", ok=False)
            patch = self.update_patch()
            patch["topics"] = [self.payload()["topics"][0]]
            fixture = self.root / "patch.json"
            fixture.write_text(json.dumps(patch))
            fake.write_text(f"""#!/bin/bash
set -eu
[[ $1 == exec && $2 == -C && $3 == '{repo}' && $4 == '$knowledge-update api '* ]]
bash '{self.command}' apply api < '{fixture}'
""")
            self.cli("update", "api")
            self.assertIn("Already current", self.cli("update", "api"))

    def test_second_update_and_single_checkout(self):
        git = self.repo(".")
        data = self.payload(".")
        self.cli("publish", data=json.dumps(data))
        for value in ("second", "third"):
            (self.workspace / "cmd/api/main.go").write_text(value)
            git("commit", "-am", value)
            delta = json.loads(self.cli("plan"))
            self.assertEqual(delta["base"], data["commit"])
            data = self.payload(".")
            topic = data["topics"][1]
            topic["body"] = value
            patch = dict(project=".", base=delta["base"], commit=data["commit"],
                         topics=[topic], remove=[], unchanged={}, review="Startup changed")
            self.cli("apply", data=json.dumps(patch))
            self.assertIn(value, self.cli("context", ".", "main"))
            self.assertEqual(json.loads(self.cli("plan"))["state"], "current")

    def test_concurrent_apply_has_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        git, repo, folder = self.update_fixture()
        (repo / "README.md").write_text("change")
        git("commit", "-am", "new readme")
        request = json.dumps(self.update_patch())
        def attempt(_):
            return subprocess.run(["bash", self.command, "apply", "api"], input=request,
                                  text=True, capture_output=True).returncode
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), [0, 1])
        self.assertIn("Documentation: current", self.cli("status", "api"))

    def record(self, **args):
        return json.dumps(dict(dict(project="api", kind="task", id="retry", state="blocked",
                                    revision=1, title="Повторы", tags=["retry"], body="Waiting for QA"), **args))

    def test_journal_preserves_history_and_searches_latest(self):
        git, _, folder = self.update_fixture()
        self.cli("record", "api", data=self.record())
        self.assertIn("Waiting for QA", self.cli("context", "api", "retry"))
        for revision, state in enumerate(("active", "completed"), 2):
            self.cli("record", "api", data=self.record(revision=revision, state=state, body="New progress"))
        git("commit", "--allow-empty", "-m", "advance")
        self.cli("update", "api")
        record = json.loads(self.cli("journal", "api"))["records"][0]
        self.assertEqual(record["state"], "completed")
        self.assertEqual(len(record["history"]), 3)
        self.assertIn("Waiting for QA", (folder.parent / record["history"][0]).read_text())
        result = self.cli("context", "api", "повторы")
        self.assertIn("New progress", result)
        self.assertNotIn("Waiting for QA", result)
        self.assertNotIn("<!--", result)
        self.assertNotIn("tasks/blocked", self.cli("search", "api", "blocked"))

    def test_record_rejects_unsafe_and_conflicting_input(self):
        self.repo("api")
        self.cli("init", "api")
        for kwargs in (dict(id="../escape"), dict(state="other"), dict(project="web"), dict(revision=2),
                       dict(body="ghp_" + "x"*30), dict(title="bad\nheader")):
            self.cli("record", "api", data=self.record(**kwargs), ok=False)
        self.cli("record", "api", data=self.record())
        self.cli("record", "api", data=self.record(state="completed"), ok=False)
        (self.storage / "api/tasks/active").symlink_to(self.workspace)
        self.cli("record", "api", data=self.record(revision=2, state="active"), ok=False)
        self.assertFalse(list(self.workspace.glob("*.md")))

    def test_single_checkout_concurrent_journal_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        self.repo(".")
        self.cli("init")
        def attempt(state):
            return subprocess.run(["bash", self.command, "record"], input=self.record(project=".", state=state),
                                  text=True, capture_output=True).returncode
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, ("active", "blocked"))), [0, 1])
        self.assertEqual(len(json.loads(self.cli("journal"))["records"]), 1)
        self.assertIn("Waiting for QA", self.cli("context", ".", "retry"))

    def test_decisions_and_failures_are_project_local(self):
        for name in ("api", "web"):
            self.repo(name)
            self.cli("init", name)
        for kind, state in (("decision", "accepted"), ("troubleshooting", "failed")):
            self.cli("record", "api", data=self.record(kind=kind, state=state))
        self.assertEqual(len(json.loads(self.cli("journal", "api"))["records"]), 2)
        self.assertIn("review-overlap", self.cli("audit", "api"))
        self.assertIn("No indexed matches", self.cli("search", "web", "retry"))

    def test_audit_reports_changed_missing_and_inconsistent_without_writing(self):
        git, repo, folder = self.update_fixture()
        self.assertEqual(json.loads(self.cli("audit", "api"))["findings"], [])
        (folder.parent / "INDEX.md").write_text("- [Missing](features/absent.md)")
        (folder / "INDEX.md").write_text("broken")
        (repo / "go.mod").write_text("changed")
        git("rm", "cmd/api/main.go")
        git("commit", "-am", "changes")
        (repo / "README.md").write_text("dirty")
        report = json.loads(self.cli("audit", "api"))
        issues = {x["issue"] for x in report["findings"]}
        self.assertTrue({"missing-source", "changed-source", "inconsistent-page", "tracked-edits",
                         "invalid-manual-link", "outdated-documentation"} <= issues)
        self.assertEqual((folder / "INDEX.md").read_text(), "broken")

    def test_overlay(self):
        with mock.patch.object(deps, "ROOT", self.root), mock.patch.dict(os.environ, {
            "PROJECT_DIR": "workspace", "AGENT_KNOWLEDGE": "false",
            "COMPOSE_PROJECT_NAME": "test", "AGENT_GIT_CREDENTIALS": "false",
        }):
            def overlay():
                deps.generate({}, self.root)
                return (self.root / "compose.tools.yaml").read_text()
            self.assertNotIn("/knowledge", overlay())
            os.environ["AGENT_KNOWLEDGE"] = "true"
            deps.prepare_tool_state({})
            folder = deps.knowledge_directory()
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            self.assertIn(str(folder), overlay())
            os.environ["AGENT_GIT_CREDENTIALS"] = "true"
            combined = overlay()
            self.assertIn("target: /knowledge\n        read_only: false", combined)
            self.assertIn("target: /root/.config/git\n        read_only: true", combined)
            os.environ["PROJECT_DIR"] = "another"
            self.assertNotEqual(deps.knowledge_directory(), folder)
            os.environ["PROJECT_DIR"] = "."
            with self.assertRaises(ValueError):
                deps.knowledge_directory()
