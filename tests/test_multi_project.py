"""Generated stdio commands and container-side project selection."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


deps = load("dependencies")
agent = load("agent")


class MultiProjectTests(unittest.TestCase):
    @mock.patch.dict(os.environ, {"SERENA_MULTI_PROJECT": "true"})
    def test_clients_agree_and_lsp_keeps_the_real_executable(self):
        for example in ("go-serena", "go-opencode-serena"):
            with self.subTest(example=example), tempfile.TemporaryDirectory() as td:
                data = deps.parse(ROOT / "dependencies/examples" / (example + ".toml"))
                out = Path(td)
                deps.generate(data, out)
                server = tomllib.loads((out / "codex-mcp.toml").read_text())["mcp_servers"]["serena"]
                other = json.loads((out / "opencode-mcp.json").read_text())["mcp"]["servers"]["serena"]
                argv = [server["command"], *server["args"]]
                self.assertEqual(argv, other["command"])
                self.assertEqual(argv[:4], ["/opt/agent-tools/serena/bin/python", "-I",
                                            "/opt/isolated-agent/serena-session.py",
                                            "/opt/agent-tools/serena/bin/serena"])
                self.assertNotIn("--project=/workspace", argv)
                self.assertIn("--transport=stdio", argv)
                probe = json.loads((out / "tool-lsp.json").read_text())[0]
                self.assertTrue(probe["multi_project"])
                self.assertEqual(probe["command"], argv[3])

    def test_disabled_and_conflicting_modes(self):
        data = deps.parse(ROOT / "dependencies/examples/go-serena.toml")
        tool = data["agent_tools"][0]
        with mock.patch.dict(os.environ, {"SERENA_MULTI_PROJECT": "false"}):
            self.assertIn("--project=/workspace", deps.stdio_command(tool))
        with mock.patch.dict(os.environ, {"SERENA_MULTI_PROJECT": "true"}):
            tool["integration"]["args"].append("--project=/workspace/other")
            with self.assertRaises(ValueError):
                deps.stdio_command(tool)
            with self.assertRaises(ValueError):
                deps.generate({})

    def test_agent_dispatch(self):
        with mock.patch.dict(os.environ, {"PROJECT": "api", "AGENT_RUNTIME": "codex"}), \
                mock.patch.object(agent, "enabled_runtime", return_value=True), \
                mock.patch.object(agent.os, "execvp") as execute:
            self.assertEqual(agent.main([]), 0)
            self.assertEqual(execute.call_args.args[1][-4:], ["workspace-project", "run", "api", "codex"])
            execute.reset_mock()
            os.environ["PROJECT"] = "../bad"
            self.assertEqual(agent.main([]), 2)
            execute.assert_not_called()

    def test_container_selector(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            script = (ROOT / "scripts/workspace-project.sh").read_text()
            selector = root / "selector.sh"
            selector.write_text(script.replace("workspace=/workspace", f'workspace="{root}"'))
            def run(*args):
                return subprocess.run(["bash", selector, *args], capture_output=True, text=True)
            subprocess.run(["git", "init", "-q", root / "api"], check=True)
            (root / "alias").symlink_to(root / "api")
            (root / "plain").mkdir()
            (root / "fake/.git").mkdir(parents=True)
            self.assertEqual(run("list").stdout.strip(), str(root / "api"))
            self.assertEqual(run("run", "api", "pwd").stdout.strip(), str(root / "api"))
            for name in ("..", "alias", "plain", "fake", "a/b", "-c", "/tmp"):
                self.assertNotEqual(run("path", name).returncode, 0)
