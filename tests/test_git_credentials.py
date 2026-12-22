import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manage", ROOT / "scripts/git-credential.py")
manage = importlib.util.module_from_spec(spec)
with mock.patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    spec.loader.exec_module(manage)
deps = sys.modules["dependencies"]


class GitCredentials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(mock.patch.object(deps, "ROOT", self.root))
        self.enterContext(mock.patch.dict(os.environ, {
            "AGENT_GIT_CREDENTIALS": "true", "PROJECT_DIR": "projects",
            "COMPOSE_PROJECT_NAME": "test", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0", "HOME": str(self.root),
        }))
        os.environ.pop("GIT_CREDENTIALS_DIR", None)
        self.folder = deps.git_directory()
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.external = Path(outside.name).resolve() / "private git"

    def test_external_manual_store_and_helper(self):
        os.environ.pop("AGENT_GIT_CREDENTIALS")
        os.environ["GIT_CREDENTIALS_DIR"] = str(self.external)
        data = {"agents": [{"id": "codex", "enabled": True}]}
        deps.prepare_tool_state(data)
        self.assertEqual(list(self.external.iterdir()), [self.external / "credentials"])
        creds = self.external / "credentials"
        self.assertEqual(creds.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.external.stat().st_mode & 0o777, 0o700)
        creds.write_text("https://a:first@example.org/org/a.git\nhttps://b:second@example.org/org/b.git\n")
        (self.root / ".config").mkdir()
        (self.root / ".config/git").symlink_to(self.external)
        os.environ["GIT_CONFIG_GLOBAL"] = str(deps.GIT_CONFIG_FILE)

        def lookup(name):
            return subprocess.run(["git", "credential", "fill"], cwd=self.root, text=True,
                                  input=f"url=https://example.org/org/{name}.git\n\n", capture_output=True)
        self.assertIn("password=first", lookup("a").stdout)
        self.assertIn("password=second", lookup("b").stdout)
        self.assertNotEqual(lookup("other").returncode, 0)
        with mock.patch("builtins.input", return_value="a"), mock.patch.object(
                manage.getpass, "getpass", return_value="rotated"):
            manage.update(self.external, "https://example.org/org/a.git", False)
        manage.update(self.external, "https://example.org/org/b.git", True)
        self.assertIn("password=rotated", lookup("a").stdout)
        self.assertNotEqual(lookup("b").returncode, 0)
        os.environ.update(PROJECT_DIR="other", COMPOSE_PROJECT_NAME="new")
        self.assertEqual(deps.git_directory(), self.external)
        deps.generate(data, self.root)
        overlay = (self.root / "compose.tools.yaml").read_text()
        self.assertIn(str(self.external), overlay)
        self.assertIn("GIT_CONFIG_GLOBAL: " + deps.GIT_IMAGE_CONFIG, overlay)
        self.assertIn("target: /root/.config/git\n        read_only: true", overlay)
        self.assertNotIn("rotated", overlay)
        os.environ["AGENT_GIT_CREDENTIALS"] = "false"
        deps.generate(data, self.root)
        self.assertNotIn(str(self.external), (self.root / "compose.tools.yaml").read_text())

    def test_external_boundaries(self):
        outside = self.external.parent
        alias = outside / "alias"
        alias.symlink_to(self.external)
        for path in ("relative", self.root / "private", alias, outside / "$HOME"):
            with self.subTest(path=path), mock.patch.dict(os.environ, GIT_CREDENTIALS_DIR=str(path)):
                with self.assertRaises(ValueError):
                    deps.git_directory()
        os.environ["GIT_CREDENTIALS_DIR"] = str(self.external)
        for source in (outside, self.external, self.external / "child"):
            with mock.patch.dict(os.environ, PROJECT_DIR=str(source)):
                with self.assertRaises(ValueError):
                    deps.prepare_tool_state({})
        with mock.patch.dict(os.environ, CODEX_STATE_MOUNT_SOURCE=str(outside)):
            with self.assertRaises(ValueError):
                deps.generate({"agents": [{"id": "codex", "enabled": True}]}, self.root)
        self.assertFalse(self.external.exists())
        self.external.mkdir(mode=0o700)
        for name in ("config", "credentials"):
            path = self.external / name
            path.touch(mode=0o600 if name == "config" else 0o644)
            if name == "credentials":
                path.chmod(0o644)
            with self.assertRaises(ValueError):
                deps.prepare_tool_state({})
            path.unlink()
        (self.external / "credentials").symlink_to(self.root / "other")
        with self.assertRaises(ValueError):
            deps.prepare_tool_state({})

    def test_validate_checks_existing_permissions_without_creating_store(self):
        os.environ["GIT_CREDENTIALS_DIR"] = str(self.external)
        def validate():
            return subprocess.run([sys.executable, "-B", "scripts/dependencies.py", "validate"],
                                  cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(validate().returncode, 0)
        self.assertFalse(self.external.exists())
        self.external.mkdir(mode=0o700)
        path = self.external / "credentials"
        path.write_text("private-test-value")
        path.chmod(0o644)
        result = validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("chmod 600", result.stderr)
        self.assertNotIn("private-test-value", result.stderr)
        path.chmod(0o600)
        self.assertEqual(validate().returncode, 0)
        (self.external / "unrelated").touch()
        self.assertNotEqual(validate().returncode, 0)

    def test_session_commands_block_stale_mounts(self):
        import shutil
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        (self.root / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts/project-state.py", self.root / "scripts/project-state.py")
        (self.root / "scripts/check-agent-state.sh").write_text("echo stale >&2; exit 1\n")
        for command in ("agent", "remote-start", "remote-pair", "shell"):
            with self.subTest(command=command):
                result = subprocess.run(["make", command], cwd=self.root, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stale", result.stderr)

    def test_running_mount_with_codex_only_profile(self):
        import json
        import shutil
        for path in ("scripts/check-agent-state.sh", "scripts/dependencies.py", "config/agent-runtimes.json",
                     "dependencies/scripts/install-codex.sh", "dependencies/scripts/install-go.sh"):
            (self.root / path).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / path, self.root / path)
        shutil.copyfile(ROOT / "dependencies/examples/go-serena.toml",
                        self.root / "dependencies/dependencies.toml")
        (self.root / "scripts/service-id.sh").write_text("echo agent")
        fake = self.root / "podman"
        fake.write_text('#!/bin/sh\necho "$TEST_MOUNTS"\n')
        fake.chmod(0o700)
        os.environ.pop("AGENT_GIT_CREDENTIALS")
        os.environ.update(PATH=str(self.root) + ":" + os.environ["PATH"],
                          CODEX_STATE_MOUNT_TYPE="bind", CODEX_STATE_MOUNT_SOURCE="volumes/codex/test",
                          CODEX_NAMED_VOLUME="test", GIT_CREDENTIALS_DIR=str(self.external),
                          AGENT_KNOWLEDGE="false")
        self.external.mkdir(mode=0o700)
        os.environ["CODEX_PROJECT_KEY"] = "a" * 24
        mounts = [dict(Destination="/root/.serena", Type="bind", RW=True,
                       Source=str(self.root / "volumes/serena" / ("a" * 24))),
                  dict(Destination="/workspace", Source="projects"),
                  dict(Destination="/root/.codex", Source="volumes/codex/test", Type="bind"),
                  dict(Destination="/root/.config/git", Source=str(self.external), Type="bind", RW=False)]

        def check():
            os.environ["TEST_MOUNTS"] = json.dumps(mounts)
            return subprocess.run(["bash", "scripts/check-agent-state.sh"], cwd=self.root,
                                  text=True, capture_output=True)
        result = check()
        self.assertEqual(result.returncode, 0, result.stderr)
        mounts[-1]["RW"] = True
        self.assertIn("incorrect read-only Git", check().stderr)
        mounts[-1]["RW"] = False
        os.environ["GIT_CREDENTIALS_DIR"] = str(self.external.parent / "other")
        self.assertIn("incorrect read-only Git", check().stderr)
        os.environ["AGENT_GIT_CREDENTIALS"] = "false"
        self.assertIn("disabled Git credentials", check().stderr)

    def test_overlay(self):
        data = {"agents": [{"id": "codex", "enabled": True}]}
        for flag in ("true", "false"):
            os.environ["AGENT_GIT_CREDENTIALS"] = flag
            deps.generate(data, self.root)
            overlay = (self.root / "compose.tools.yaml").read_text()
            self.assertEqual("target: /root/.config/git\n        read_only: true" in overlay, flag == "true")
            self.assertEqual(str(self.folder) in overlay, flag == "true")
            self.assertEqual("GIT_CONFIG_GLOBAL" in overlay, flag == "true")
        os.environ["AGENT_GIT_CREDENTIALS"] = "yes"
        with self.assertRaises(ValueError):
            deps.git_directory()

    def test_paths(self):
        os.environ["PROJECT_DIR"] = "other"
        self.assertNotEqual(deps.git_directory(), self.folder)
        os.environ["PROJECT_DIR"] = "."
        with self.assertRaises(ValueError):
            deps.git_directory()
        os.environ["PROJECT_DIR"] = "projects"
        (self.root / "volumes").symlink_to(self.root)
        with self.assertRaises(ValueError):
            deps.git_directory()

    def test_git(self):
        prefix = "https://example.org/org/"
        def put(repo, token):
            with mock.patch("builtins.input", return_value="user"), mock.patch.object(
                    manage.getpass, "getpass", return_value=token):
                manage.update(self.folder, prefix + repo, False)

        def git(url, action="fill", extra=""):
            return subprocess.run(["git", "credential", action], cwd=self.root, text=True,
                                  input=f"url={url}\n{extra}\n", capture_output=True)

        put("a.git", "first")
        put("b.git", "second")
        self.assertEqual((self.folder / "credentials").stat().st_mode & 0o777, 0o600)
        (self.root / ".config").mkdir()
        (self.root / ".config/git").symlink_to(self.folder)
        config = self.folder / "config"
        os.environ["GIT_CONFIG_GLOBAL"] = str(config)
        self.assertIn("password=first", git(prefix + "a.git").stdout)
        self.assertIn("password=second", git(prefix + "b.git").stdout)
        for url in (prefix + "c.git", prefix + "a", prefix.replace("https:", "http:") + "a.git",
                    "https://example.org", "https://example.org/other/a.git"):
            self.assertNotEqual(git(url).returncode, 0, url)
        git(prefix + "a.git", "reject")
        git(prefix + "a.git", "approve", "username=user\npassword=wrong\n")
        self.assertIn("password=first", git(prefix + "a.git").stdout)
        put("a.git", "rotated")
        manage.update(self.folder, prefix + "b.git", True)
        self.assertIn("password=rotated", git(prefix + "a.git").stdout)
        self.assertNotEqual(git(prefix + "b.git").returncode, 0)

    def test_reject_unsafe_inputs(self):
        for url in ("http://example.org/org/r", "https://example.org", "https://u:x@example.org/org/r"):
            with self.assertRaises(ValueError):
                manage.update(self.folder, url, True)
        deps.prepare_git(self.folder)
        (self.folder / "credentials").symlink_to(self.root / "other")
        with self.assertRaises(ValueError):
            deps.prepare_git(self.folder)
