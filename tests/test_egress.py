"""Host-only checks for the actual Squid renderer and lifecycle scripts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Egress(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scripts").mkdir()
        for name in ("prepare-web.sh", "squid_policy.py", "render-blocklist.py", "reconcile-egress.sh", "check-squid-files.sh"):
            shutil.copy(ROOT / "scripts" / name, self.root / "scripts")
        shutil.copytree(ROOT / "config", self.root / "config")
        (self.root / ".state").mkdir()
        (self.root / ".state/network.json").write_text(json.dumps(
            dict(project="demo", name="private", subnet="10.77.1.0/24")))
        self.env = dict(PATH=f"{self.root}:{os.environ['PATH']}", COMPOSE_PROJECT_NAME="demo",
                        AGENT_NETWORK_NAME="private")

    def render(self, valid=True, **settings):
        result = subprocess.run(["bash", "scripts/prepare-web.sh"], cwd=self.root,
                                env=dict(self.env, **settings), capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, valid, result.stderr)
        if valid:
            return (self.root / ".state/squid.conf").read_text()

    def test_default_and_legacy(self):
        self.assertIn("http_access deny blocked_dst", self.render(BLOCK_CIDRS="8.8.8.8"))
        data = (self.root / ".state/blocked-cidrs.txt").read_text()
        self.assertIn("8.8.8.8/32", data)
        self.assertIn("192.168.0.0/16", data)

    def test_custom_lists_replace_defaults(self):
        for key, action in (("SQUID_ALLOW", "allow"), ("SQUID_BLOCK", "deny")):
            config = self.render(**{key: "192.168.88.0/24,10.9.9.1,fd00::/8,::1,.Example.com,foo.dev"})
            for value in ("dst 192.168.88.0/24", "dst 10.9.9.1/32", "dst fd00::/8",
                          "dst ::1/128", "dstdomain -n .example.com", "dstdomain -n foo.dev"):
                self.assertIn(value, config)
            self.assertNotIn("http_access deny blocked_dst", config)
            self.assertEqual("http_access allow sandbox_clients" in config, action == "deny")
            self.assertLess(config.index("http_access deny !sandbox_clients"),
                            config.index(f"http_access {action} destination_"))
            self.assertIn("http_access deny all", config)

    def test_invalid(self):
        for value in ("invalid", "10.0.0.1/24", "256.0.0.1", "a.com,", "a.com\nhttp_access allow all"):
            self.render(False, SQUID_ALLOW=value)
        self.render(False, SQUID_BLOCK="a.com", SQUID_ALLOW="b.com")
        self.render(False, BLOCK_CIDRS="10.0.0.0/8", SQUID_ALLOW="b.com")

    def test_switch_networks(self):
        self.render()
        (self.root / "scripts/service-id.sh").write_text('echo "$1"\n')
        (self.root / "scripts/remove-service.sh").write_text('echo "$1"\n')
        podman = self.root / "podman"
        podman.write_text('#!/bin/sh\nif [ "$1" = inspect ]; then echo "$NETS"; else exit 1; fi\n')
        podman.chmod(0o755)
        for mode, dual, expected in (("offline", True, ["agent", "squid"]),
                                     ("squid", True, ["agent", "squid"]),
                                     ("direct", False, ["agent", "squid"]),
                                     ("direct", True, ["squid"]),
                                     ("offline", False, ["squid"])):
            nets = {"private": {}}
            if dual:
                nets["demo_outbound"] = {}
            output = subprocess.check_output(["bash", "scripts/reconcile-egress.sh", mode],
                                             cwd=self.root, text=True, env=dict(self.env, NETS=json.dumps(nets)))
            self.assertEqual(output.splitlines(), expected)

    def test_verify_detects_stale_policy_without_replacing_files(self):
        self.render(SQUID_BLOCK="10.9.9.0/24")
        podman = self.root / "podman"
        podman.write_text('#!/bin/sh\ncat ".state/${4##*/}"\n')
        podman.chmod(0o755)
        files = [self.root / ".state" / name for name in ("squid.conf", "blocked-cidrs.txt")]
        before = [(p.stat().st_ino, p.read_bytes()) for p in files]
        for settings, valid in ((dict(SQUID_BLOCK="10.9.9.0/24"), True),
                                (dict(SQUID_ALLOW="10.9.9.0/24"), False),
                                (dict(BLOCK_CIDRS="10.1.1.1"), False)):
            result = subprocess.run(["bash", "scripts/prepare-web.sh", "--verify", "squid"],
                                    cwd=self.root, env=dict(self.env, **settings),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, valid, result.stderr)
        self.render(False, SQUID_ALLOW="foo.test", BLOCK_CIDRS="10.1.1.1")
        self.render(SQUID_BLOCK="10.9.9.0/24")
        self.assertEqual(before, [(p.stat().st_ino, p.read_bytes()) for p in files])

    def test_bad_inspection_does_not_remove_agent(self):
        (self.root / "scripts/service-id.sh").write_text('echo "$1"\n')
        (self.root / "scripts/remove-service.sh").write_text('touch removed\n')
        podman = self.root / "podman"
        podman.write_text('#!/bin/sh\necho null\n')
        podman.chmod(0o755)
        result = subprocess.run(["bash", "scripts/reconcile-egress.sh", "offline"],
                                cwd=self.root, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "removed").exists())
