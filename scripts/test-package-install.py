"""Run with python3 -B scripts/test-package-install.py (no Podman required)."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_invalid_flag(self):
        for value in ("", "yes", "1", "TRUE"):
            with self.assertRaisesRegex(ValueError, "AGENT_ALLOW_PACKAGE_INSTALL"):
                self.render(value)


if __name__ == "__main__":
    unittest.main()
