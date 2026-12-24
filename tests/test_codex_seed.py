import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class CodexSeed(unittest.TestCase):
    def test_rootless_seed_and_partial_retry(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            seed = work / "codex-standalone"
            release = seed / "releases/test"
            for name in ("bin/codex", "bin/codex-code-mode-host", "codex-path/rg", "codex-package.json"):
                file = release / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("seed")
                file.chmod(0o755)
            (seed / "current").symlink_to("releases/test")
            (work / "agents-enabled.txt").write_text("codex\n")
            script = (root / "images/project/entrypoint.sh").read_text()
            script = script.replace("/opt/isolated-agent", tmp).replace("/root/.cache", tmp)
            for name in ("claim-state", "tool-lsp-runtime"):
                script = script.replace("/usr/local/bin/isolated-agent-" + name, "/dev/null")
            # Model a bind mount refusing ownership preservation.
            script = 'cp() { [[ " $* " == *" --no-preserve=ownership "* ]] || return 1; command cp "$@"; }\n' + script
            home = work / "home"
            def start():
                subprocess.run(["bash", "-c", script, "entrypoint", "true"], check=True,
                               env=dict(os.environ, CODEX_HOME=str(home)))
            start()
            current = home / "packages/standalone/current"
            self.assertTrue(current.is_symlink())
            helper = current / "bin/codex-code-mode-host"
            helper.unlink()
            (home / "auth.json").write_text("keep")
            start()
            self.assertTrue(os.access(helper, os.X_OK))
            self.assertEqual((home / "auth.json").read_text(), "keep")
            helper.write_text("updated")
            start()
            self.assertEqual(helper.read_text(), "updated")
