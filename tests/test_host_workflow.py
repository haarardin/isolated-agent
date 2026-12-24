"""No Podman or remote accounts required for host workflow regressions."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
        spec.loader.exec_module(result)
    return result


setup, ops = module("setup"), module("operations")


class HostWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.root), PYTHONDONTWRITEBYTECODE="1")
        self.app = self.root / "agent"
        self.workspace = self.root / "projects"
        self.state = self.root / "state"
        self.git = self.root / "secrets"

    def copy(self, dest):
        for folder in ("scripts", "config", "dependencies"):
            shutil.copytree(ROOT / folder, dest / folder, ignore=shutil.ignore_patterns(
                "__pycache__", "local.toml", "toolsets.local.toml", "*.jsonc", "packages", "files"))
        shutil.copyfile(ROOT / "Makefile", dest / "Makefile")

    def make(self, *args, answers="", ok=True):
        result = subprocess.run(["make", "-s", *args], cwd=self.app, env=self.env,
                                input=answers, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def test_doctor_command_status(self):
        for code in (0, 1):
            result = ops.run(sys.executable, "-c", f"raise SystemExit({code})", required=False)
            self.assertEqual(result.returncode, code)
        self.assertIsNone(ops.probe(sys.executable, "-c", "raise SystemExit(1)"))

    def test_doctor_exited_agent_skips_exec_and_network(self):
        def probe(*args):
            if "scripts/service-id.sh" in args:
                return "abc123"
            if "{{.State.Status}}" in args:
                return "exited"
            if "inspect" in args:
                return "exit=1 oom=false error="
            self.assertNotIn("exec", args)
            self.assertNotIn("scripts/network-check.sh", args)
            return "true"
        with mock.patch.object(ops, "probe", probe), mock.patch.object(ops, "run") as run:
            with self.assertRaisesRegex(ValueError, "exited.*exit=1.*podman logs --tail 80 abc123"):
                ops.doctor()
            run.assert_not_called()

    def test_setup_local_storage(self):
        for mode in ("default", "relative", "absolute"):
            self.app = self.root / mode
            self.copy(self.app)
            base = self.app / "volumes"
            paths = {"default": ["", ""], "relative": ["./volumes", "./volumes/git"],
                     "absolute": [str(base), str(base / "git")]}[mode]
            answers = ["inno-agent", str(self.workspace), *paths, "y", "n", "y", "y",
                       "y", "y", "go", "openssh-client git", "y", "n"]
            self.make("setup", answers="\n".join(answers) + "\n")
            env = (self.app / ".env").read_text()
            self.assertNotIn("AGENT_DATA_DIR=", env)
            self.assertNotIn("GIT_CREDENTIALS_DIR=", env)
            self.assertIn("AGENT_GIT_CREDENTIALS=true", env)
            self.make("deps-validate", "prepare-state", "deps-tool-state", "deps-generate")
            key = next((base / "codex").iterdir()).name
            for kind in ("git", "knowledge", "serena"):
                self.assertTrue((base / kind / key).is_dir())
            self.assertTrue((base / "git" / key / "config").is_file())

    def test_setup_empty_extras_and_storage_retry(self):
        self.copy(self.app)
        groups = "go python node git http docs gstreamer archives media search build debug cpp node rust xml"
        answers = ["inno-agent", str(self.workspace), str(self.workspace), "",
                   str(self.workspace), "", "", "y", "n", "y", "y", "y", "y", groups, "", "y", "n"]
        output = self.make("setup", answers="\n".join(answers) + "\n")
        self.assertIn("Retry paths", output)
        self.assertEqual(output.count("Extra Debian packages"), 1)
        self.make("deps-validate")
        profile = tomllib.loads((self.app / "dependencies/local.toml").read_text())
        self.assertEqual(profile["apt"]["packages"].count("nodejs"), 1)

    def test_setup_workspace_children(self):
        self.copy(self.app)
        ws = self.root / "inno"
        data = ws / "agent-data"
        data.mkdir(parents=True)
        data.chmod(0o755)
        git = ws / "git"
        git.mkdir()
        git.chmod(0o755)
        answers = ["test-agent", str(ws), str(ws / "agent-data"), str(ws / "git"),
                   "y", "n", "y", "y", "y", "y", "go python git gstreamer docs http network build cpp xml", "", "y", "n"]
        self.make("setup", answers="\n".join(answers) + "\n")
        self.make("deps-validate", "prepare-state", "deps-tool-state", "deps-generate")
        self.assertEqual(data.stat().st_mode & 0o777, 0o755)
        key = next((ws / "agent-data/codex").iterdir()).name
        for kind in ("knowledge", "serena"):
            self.assertTrue((ws / "agent-data" / kind / key).is_dir())
        self.assertEqual(git.stat().st_mode & 0o777, 0o755)
        self.assertEqual((git / "credentials").stat().st_mode & 0o777, 0o600)
        notes = data / "knowledge" / key
        notes.chmod(0o755)
        self.make("deps-validate", "deps-tool-state")
        self.assertEqual(notes.stat().st_mode & 0o777, 0o755)
        overlay = (self.app / ".generated/compose.tools.yaml").read_text()
        self.assertIn("target: /root/.config/git\n        read_only: false", overlay)
        self.make("deps-validate", f"GIT_CREDENTIALS_DIR={ws}/agent-data", ok=False)

    def test_setup_external_data_survives_new_checkout(self):
        self.copy(self.app)
        (self.app / "config/toolsets.local.toml").write_text('voip = ["libopus-dev", "libpq-dev"]')
        answers = ["demo", str(self.workspace), str(self.state), str(self.git),
                   "y", "y", "y", "y", "y", "n", "go python voip", "jq libopus-dev", "y", "n"]
        self.make("setup", answers="\n".join(answers) + "\n")
        env = (self.app / ".env").read_text()
        self.make("setup", ok=False)
        self.assertEqual(env, (self.app / ".env").read_text())
        profile = self.app / "dependencies/local.toml"
        data = tomllib.loads(profile.read_text())
        self.assertEqual(data["apt"]["packages"].count("libopus-dev"), 1)
        self.assertIn("jq", data["apt"]["packages"])
        self.assertTrue(all(a["enabled"] for a in data["agents"]))
        old = self.app
        for location in (old, self.root / "fresh"):
            if location != old:
                self.copy(location)
                shutil.copyfile(old / ".env", location / ".env")
                shutil.copyfile(profile, location / "dependencies/local.toml")
            self.app = location
            (location / "config/opencode.jsonc").write_text("{}")
            self.make("prepare-state", "deps-tool-state", "deps-generate")
            key = next((self.state / "codex").iterdir()).name
            for tool in ("codex", "opencode", "serena", "knowledge"):
                self.assertTrue((self.state / tool / key).is_dir())
            overlay = (location / ".generated/compose.tools.yaml").read_text()
            self.assertIn("/root/.codex", overlay)
            self.assertIn(str(self.state / "serena" / key), overlay)
            self.assertIn(str(self.state / "knowledge" / key), overlay)
            self.assertIn(str(self.git), overlay)
            self.assertIn(str(self.state / "codex" / key), self.make("memory-info"))
            note = self.state / "codex" / key / "test-session"
            if location == old:
                note.write_text("persistent")
            else:
                self.assertEqual(note.read_text(), "persistent")
        self.make("prepare-state", f"PROJECT_DIR={self.root}/different")
        self.assertEqual(len(list((self.state / "codex").iterdir())), 2)
        self.make("deps-validate", f"AGENT_DATA_DIR={self.workspace}", ok=False)
        self.make("deps-validate", f"AGENT_DATA_DIR={self.git}", ok=False)
        self.make("deps-validate", f"AGENT_DATA_DIR={self.app}/data", ok=False)
        (self.root / "alias").symlink_to(self.state)
        self.make("deps-validate", f"AGENT_DATA_DIR={self.root}/alias", ok=False)

    def test_setup_first_launch_uses_selected_workspace_identity(self):
        self.copy(self.app)
        makefile = self.app / "Makefile"
        # Keep the real variable definitions and setup recipe, stub out Podman targets.
        prefix = makefile.read_text().split("upgrade:\n")[0]
        makefile.write_text(prefix + """
deps-validate preflight build up doctor: ; @echo "identity $(AGENT_NETWORK_NAME) $(PROJECT_IMAGE) $(CODEX_STATE_MOUNT_SOURCE)" >> identities
""")
        answers = ["my-agent", str(self.workspace), str(self.state), "-", "y", "n", "y",
                   "y", "y", "n", "go", "", "y", "y", "n"]
        self.make("setup", answers="\n".join(answers) + "\n")
        log = self.app / "identities"
        first = log.read_text().splitlines()
        self.make("up")
        expected = log.read_text().splitlines()[-1]
        self.assertIn("my-agent_isolated-dev", expected)
        self.assertIn(str(self.state / "codex"), expected)
        self.assertEqual(first, [expected] * 5)

    def test_catalog_and_custom_validation(self):
        groups = setup.catalog()
        self.assertGreaterEqual(len(groups), 30)
        for stack, codex, opencode, serena in ((set(groups), True, True, True),
                                               (set(), False, True, False), ({"python"}, True, False, True)):
            path = self.root / "profile.toml"
            path.write_text(setup.profile(groups, stack, [], codex, opencode, serena))
            data = setup.deps.parse(path)
            self.assertEqual(setup.deps.agent_enabled(data, "codex"), codex)
            self.assertEqual(bool(setup.deps.enabled(data)), serena)
            self.assertEqual("install-go.sh" in path.read_text(), "go" in stack)
        for selection, extra in (({"unknown"}, []), (set(), ["bad;id"])):
            with self.assertRaises(ValueError):
                setup.profile(groups, selection, extra, True, False, True)

    def test_add_and_context_in_real_git_checkout(self):
        # Map the known test URL to a local fixture. No network or provider secrets.
        self.workspace.mkdir()
        repo = self.root / "source"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.org", *args],
                           env=self.env, cwd=repo, check=True, capture_output=True)
        git("init")
        (repo / "AGENTS.md").write_text("API instructions")
        (repo / "main.go").write_text("package main")
        git("add", ".")
        git("commit", "-m", "initial")
        storage = self.root / "notes"
        storage.mkdir()
        for src, name in (("workspace-project.sh", "workspace-project"), ("knowledge.sh", "knowledge")):
            content = (ROOT / "scripts" / src).read_text().replace("workspace=/workspace", f"workspace={self.workspace}")
            content = content.replace("storage=/knowledge", f"storage={storage}")
            content = content.replace("-c protocol.https.allow=always", "-c protocol.https.allow=always -c protocol.file.allow=always")
            path = self.root / name
            path.write_text(content)
            path.chmod(0o700)
        url = "https://example.org/team/api.git"
        self.env.update(PATH=str(self.root) + ":" + self.env["PATH"], GIT_CONFIG_COUNT="1",
                        GIT_CONFIG_KEY_0=f"url.{repo.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=url)
        def run(*args, ok=True):
            result = subprocess.run(["workspace-project", *args], env=self.env, capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, ok, result.stderr)
            return result.stdout
        self.assertIn("gopls", run("add", url, "api", "true"))
        self.assertTrue((storage / "api/manifest.json").is_file())
        self.assertEqual(run("run", "api", "pwd").strip(), str(self.workspace / "api"))
        self.assertEqual(run("run", "api", "cat", "AGENTS.md"), "API instructions")
        run("add", url, "api", "true", ok=False)
        run("add", url, "../escape", ok=False)
        run("add", "https://u:token@example.org/x/y", "bad", ok=False)
        (repo / ".serena").symlink_to("/tmp")
        git("add", ".serena")
        git("commit", "-m", "symlink")
        run("add", url, "other", ok=False)
        self.assertEqual(list(self.workspace.iterdir()), [self.workspace / "api"])

    def test_upgrade_build_failure_never_stops_existing_agent(self):
        calls = []
        def run(*args, **kw):
            calls.append(args)
            if args == ("make", "build-project"):
                raise subprocess.CalledProcessError(1, args)
        with mock.patch.object(ops, "run", run), mock.patch.object(ops, "probe", return_value="true"), \
                mock.patch.object(ops, "changes", return_value=("build-project", True)):
            with self.assertRaises(subprocess.CalledProcessError):
                ops.deploy()
        self.assertNotIn(("make", "recreate-agent"), calls)
        self.assertNotIn(("make", "up"), calls)

    def test_upgrade_remote_restore_and_noop(self):
        for build, remote in (("build", True), ("build-project", False), (None, True)):
            def probe(*args):
                if "status" in args:
                    return "running" if remote else None
                return "true"
            with mock.patch.object(ops, "run") as run, mock.patch.object(ops, "probe", probe), \
                    mock.patch.object(ops, "changes", return_value=(build, False)), \
                    mock.patch.object(ops.deps, "parse", return_value={"agents":[{"id":"codex","enabled":True}]}):
                ops.deploy()
                self.assertEqual(mock.call("make", "remote-start") in run.call_args_list, bool(build and remote))
                self.assertEqual(mock.call("make", "recreate-agent") in run.call_args_list, bool(build))
                self.assertEqual(run.call_args_list[-1], mock.call("make", "doctor"))

    def test_upgrade_refuses_dirty_checkout(self):
        with mock.patch.object(ops, "run", return_value=" M local") as run:
            with self.assertRaises(ValueError):
                ops.upgrade()
            self.assertEqual(run.call_count, 1)

    def test_build_and_deployment_changes_are_distinct(self):
        stamp = self.root / "current.json"
        def inspect(*args):
            return "abc"
        with mock.patch.object(ops, "stamp_path", return_value=stamp), \
                mock.patch.object(ops, "probe", inspect), \
                mock.patch.dict(os.environ, {"BASE_IMAGE": "base", "PROJECT_IMAGE": "project",
                                             "PROJECT_DIR": str(self.workspace), "AGENT_DATA_DIR": str(self.state),
                                             "CODEX_STATE_MOUNT_SOURCE": str(self.state / "codex" / ("a"*24))}):
            self.assertEqual(ops.changes("agent")[0], "build")
            ops.stamp("base")
            ops.stamp("built")
            ops.stamp("deployed")
            self.assertEqual(ops.changes("agent"), (None, False))
            with mock.patch.dict(os.environ, GIT_CREDENTIALS_DIR=str(self.git)):
                self.assertEqual(ops.changes("agent"), (None, True))
            with mock.patch.dict(os.environ, CODEX_MODEL="new-runtime"):
                self.assertEqual(ops.changes("agent")[0], "build-project")

    def test_make_add_dispatch(self):
        self.copy(self.app)
        (self.app / "scripts/check-agent-state.sh").write_text("exit 0")
        (self.app / "scripts/compose.sh").write_text('printf "%s\\n" "$@"')
        result = self.make("project-add", "URL=https://example.org/org/backend.git", "GENERATE=false")
        self.assertIn("exec\n-T\nagent\nworkspace-project\nadd\nhttps://example.org/org/backend.git\nbackend", result)
        self.make("project-add", "URL=https://name:secret@example.org/org/api", ok=False)
        self.make("project-add", "URL=https://example.org/x/y", "PROJECT=../x", ok=False)

    def test_nested_git_and_https(self):
        self.workspace.mkdir()
        script = (ROOT / "scripts/workspace-project.sh").read_text().replace(
            "workspace=/workspace", f"workspace={self.workspace}")
        host = "git.example.org"
        with mock.patch.dict(os.environ, GIT_HTTPS_HOST=host):
            with tempfile.TemporaryDirectory() as tmp:
                ops.deps.generate(ops.deps.parse(), Path(tmp))
                overlay = (Path(tmp) / "compose.tools.yaml").read_text()
                rewrite = self.root / "git-rewrite.conf"
                shutil.copyfile(Path(tmp) / rewrite.name, rewrite)
        for key in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"):
            self.assertNotIn(key, overlay)
        self.env["GIT_CONFIG_SYSTEM"] = str(self.root / "gitconfig")
        subprocess.run(["git", "config", "--system", "--add", "include.path", str(rewrite)],
                       env=self.env, check=True)
        def run(*args, ok=True):
            proc = subprocess.run(["bash", "-c", script, "workspace-project", *args],
                                  env=self.env, text=True, capture_output=True)
            self.assertEqual(proc.returncode == 0, ok, proc.stderr)
            return proc.stdout.splitlines()
        paths = ["sipdeps/base-images", "sipprojects/base-images", "sipprojects/server"]
        for name in paths + ["git/private", "agent-data/private", "vendor/ignored"]:
            repo = self.workspace / name
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            url = ("ssh://git@git.example.org/" if name.startswith("sipdeps") else "git@git.example.org:") + name + ".git"
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", url], check=True)
        (self.workspace / "alias").symlink_to(self.workspace / "sipprojects")
        self.assertEqual(run("list"), [str(self.workspace / n) for n in paths])
        self.assertEqual(run("origins"), [f"https://{host}/{n}.git" for n in paths])
        self.assertEqual(run("run", paths[2], "pwd"), [str(self.workspace / paths[2])])
        for bad in ("alias/server", "../server", "sipprojects/../sipprojects/server"):
            run("path", bad, ok=False)
        self.assertIn("git@git.example.org:", (self.workspace / paths[2] / ".git/config").read_text())
        cred = module("git-credential")
        self.assertEqual(cred.matching_urls(host, "https://other.example/team/api.git\n" + "\n".join(run("origins"))),
                         run("origins"))

    def test_bulk_credentials_one_prompt(self):
        cred = module("git-credential")
        urls = [f"https://git.example.org/team/repo{i}.git" for i in range(20)]
        result = subprocess.CompletedProcess([], 0, "\n".join(urls + [urls[0], "https://other.example/org/x"]))
        original = subprocess.run
        def run(args, **kw):
            return result if args[0] == "bash" else original(args, **kw)
        with mock.patch.dict(os.environ, GIT_HTTPS_HOST="git.example.org", GIT_CREDENTIALS_DIR=str(self.git)), \
                mock.patch.object(cred.subprocess, "run", run), mock.patch("builtins.input", return_value="y"), \
                mock.patch("builtins.print"), mock.patch.object(cred, "ask_pair", return_value=("alice", "dummy")) as ask:
            cred.bulk(self.git)
            ask.assert_called_once()
        entries = (self.git / "credentials").read_text().splitlines()
        self.assertCountEqual(entries, [url.replace("https://", "https://alice:dummy@") for url in urls])
