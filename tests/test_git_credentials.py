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
        self.folder = deps.git_directory()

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
