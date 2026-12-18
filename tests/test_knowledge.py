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

    def payload(self):
        repo = self.workspace / "api"
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        return dict(project="api", commit=sha, topics=[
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
