"""Run with python3 -B scripts/test-package-install.py (no Podman required)."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import dependencies as deps


class PackageInstallTest(unittest.TestCase):
    def render(self, flag=None):
        env = {} if flag is None else {"AGENT_ALLOW_PACKAGE_INSTALL": flag}
        with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as tmp:
            data = deps.parse(deps.ROOT / "dependencies/dependencies.toml")
            folder = Path(tmp)
            deps.generate(data, folder)
            return {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}

    def test_runtime_overlay_only(self):
        default = self.render()
        self.assertEqual(default, self.render("false"))
        active = self.render("true")
        overlay = "compose.tools.yaml"
        normal = default.pop(overlay).decode()
        writable = active.pop(overlay).decode()
        self.assertEqual(active, default)
        self.assertNotIn("    cap_add:", normal)
        self.assertEqual(writable, normal.replace("  agent:\n", """  agent:
    read_only: false
    cap_add:
      - CHOWN
      - DAC_OVERRIDE
      - FOWNER
      - FSETID
      - SETGID
      - SETUID
      - SETFCAP
""", 1))

    def test_checkpoint_preflight(self):
        module = runpy.run_path(str(deps.ROOT / "scripts/project-lifecycle.py"))
        item = {"Id": "a" * 64, "Config": {"Labels": {
            "io.podman.compose.project": "test", "io.podman.compose.service": "agent"}}}
        lifecycle = Mock(project="test")
        lifecycle.load.return_value = [{"id": "a" * 64, "service": "agent"}]
        lifecycle.inspect.return_value = item
        for flag, readonly in [("true", True), ("false", False), ("false", None),
                               ("false", "false"), ("invalid", None)]:
            item["HostConfig"] = {"ReadonlyRootfs": readonly}
            with patch.dict(os.environ, {"AGENT_ALLOW_PACKAGE_INSTALL": flag}):
                with self.assertRaisesRegex(RuntimeError, "Root filesystem|ReadonlyRootfs|AGENT_ALLOW"):
                    module["Lifecycle"].start(lifecycle)
            lifecycle.call.assert_not_called()
        lifecycle.load.return_value[0]["status"] = "running"
        item["State"] = {"Status": "exited"}
        for flag, readonly in [("true", False), ("false", True)]:
            lifecycle.reset_mock()
            item["HostConfig"] = {"ReadonlyRootfs": readonly}
            with patch.dict(os.environ, {"AGENT_ALLOW_PACKAGE_INSTALL": flag}, clear=True):
                module["Lifecycle"].start(lifecycle)
            lifecycle.call.assert_called_once_with("start", "a" * 64)
            lifecycle.file.unlink.assert_called_once()

    def test_doctor_effective_capabilities(self):
        script = (deps.ROOT / "scripts/doctor.sh").read_text()
        probe = script[script.index("caps=$("):script.index("mode=read-only")]
        with tempfile.TemporaryDirectory() as tmp:
            for flag, mask, ok in [("false", 0, True), ("true", 0x800000db, True),
                                   ("true", 0xdb, False), ("false", 1, False),
                                   ("true", 0x800000ff, False)]:
                Path(tmp, "status").write_text(f"CapEff:\t{mask:016x}\n")
                result = subprocess.run(["sh", "-ec", probe.replace("/proc/self/status", "status"),
                                         "sh", flag], cwd=tmp, capture_output=True)
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_invalid_flag(self):
        for value in ("", "yes", "1", "TRUE"):
            with self.assertRaisesRegex(ValueError, "AGENT_ALLOW_PACKAGE_INSTALL"):
                self.render(value)


if __name__ == "__main__":
    unittest.main()
