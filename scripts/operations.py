"""Host-only diagnostics and fast-forward upgrades for the online Compose stack."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import dependencies as deps

ROOT = deps.ROOT
ENV = os.environ


def run(*args, capture=False, required=True, timeout=None):
    result = subprocess.run(args, cwd=ROOT, text=True, capture_output=capture,
                            check=required, timeout=timeout)
    if capture:
        return result.stdout.strip() if result.returncode == 0 else None
    return result


def probe(*args):
    try:
        timeout = 105 if args == ("bash", "scripts/network-check.sh") else 45
        return run(*args, capture=True, required=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def fingerprints():
    """Only build inputs, never read workspace files, auth state or .env contents."""
    base = hashlib.sha256((ROOT / "images/base/Containerfile").read_bytes()).hexdigest()
    data = deps.parse()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        spec = deps.generate(data, folder)
        generated = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    digest = hashlib.sha256(spec["fingerprint"].encode())
    for name in sorted(generated):
        if name != "compose.tools.yaml":
            digest.update(generated[name])
    image = ROOT / "images/project/Containerfile"
    for var in re.findall(r"^ARG (\w+)", image.read_text(), re.M):
        digest.update((var + "=" + ENV.get(var, "") + "\0").encode())
    digest.update(image.read_bytes())
    for source in re.findall(r"^COPY (?:--\S+ )?(\S+)", image.read_text(), re.M):
        if source.startswith(".generated/"):
            continue
        if source == "${CODEX_AGENTS_FILE}":
            source = ENV.get("CODEX_AGENTS_FILE", "templates/AGENTS.global.md")
        path = (ROOT / source).resolve()
        if not path.is_relative_to(ROOT) or path == ROOT:
            raise ValueError("Invalid Project COPY source")
        for file in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if file.is_file():
                digest.update(str(file.relative_to(ROOT)).encode())
                digest.update(file.read_bytes())
    runtime = hashlib.sha256(generated["compose.tools.yaml"])
    for name in ("compose.yaml", "compose.web.yaml", "compose.direct.yaml", "config/squid.conf",
                 "config/blocked-cidrs.txt", "scripts/squid_policy.py"):
        runtime.update((ROOT / name).read_bytes())
    for key in ("AGENT_NETWORK_MODE", "SQUID_ALLOW", "SQUID_BLOCK",
                "AGENT_NETWORK_NAME", "AGENT_SUBNET", "BLOCK_CIDRS", "SQUID_IMAGE", "PROJECT_IMAGE",
                "CODEX_STATE_MOUNT_SOURCE", "CODEX_NAMED_VOLUME"):
        runtime.update((key + "=" + ENV.get(key, "") + "\0").encode())
    return dict(base=base, project=digest.hexdigest(), runtime=runtime.hexdigest())


def stamp_path():
    key = ENV["CODEX_PROJECT_KEY"]
    if not re.fullmatch("[0-9a-f]{24}", key):
        raise ValueError("Invalid workspace key")
    return ROOT / ".state" / f"deployment-{key}.json"


def stamp(stage):
    path = stamp_path()
    path.parent.mkdir(mode=0o700, exist_ok=True)
    state = json.loads(path.read_text()) if path.exists() else {}
    current = ({"base": hashlib.sha256((ROOT / "images/base/Containerfile").read_bytes()).hexdigest()}
               if stage == "base" else fingerprints())
    if stage == "built":
        state.update(project=current["project"])
        state.setdefault("base", current["base"])
    elif stage == "base":
        state["base"] = current["base"]
        state.pop("project", None)
    else:
        state["runtime"] = current["runtime"]
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(state, tmp)
    os.replace(tmp.name, path)


def changes(agent):
    path = stamp_path()
    state = json.loads(path.read_text()) if path.exists() else {}
    current = fingerprints()
    build = None
    if state.get("base") != current["base"] or probe("podman", "image", "exists", ENV["BASE_IMAGE"]) is None:
        build = "build"
    elif state.get("project") != current["project"]:
        build = "build-project"
    image = probe("podman", "image", "inspect", "--format", "{{.Id}}", ENV["PROJECT_IMAGE"])
    if not image and not build:
        build = "build-project"
    deployed = probe("podman", "inspect", "--format", "{{.Image}}", agent) if agent else None
    recreate = (not deployed or deployed != image or state.get("runtime") != current["runtime"]
                or probe("bash", "scripts/check-agent-state.sh") is None)
    return build, recreate


def doctor():
    failures = []
    def check(label, ok):
        print(f"  {label:28} {'OK' if ok else 'FAIL'}", flush=True)
        if not ok:
            failures.append(label)
    print("SYSTEM")
    check("Rootless Podman", probe("podman", "info", "--format", "{{.Host.Security.Rootless}}") == "true")
    check("Compose", probe("bash", "scripts/compose.sh", "version") is not None)
    agent = probe("bash", "scripts/service-id.sh", "agent")
    if not agent:
        raise ValueError("No matching agent. Run make up first.")
    status = probe("podman", "inspect", "--format", "{{.State.Status}}", agent)
    if status != "running":
        details = probe("podman", "inspect", "--format",
                        "exit={{.State.ExitCode}} oom={{.State.OOMKilled}} error={{.State.Error}}", agent)
        raise ValueError(f"Agent {agent} is {status or 'unavailable'} ({details or 'no state details'}). "
                         f"Inspect startup logs with: podman logs --tail 80 {agent}")
    network = probe("bash", "scripts/network-check.sh")
    check("Network configuration", network is not None)
    print("  Network mode:", "unverified" if network is None else
          "offline" if "Offline checks passed" in network else ENV.get("AGENT_NETWORK_MODE", "squid"))
    print("AGENTS / MCP", flush=True)
    check("Runtime and LSP bindings", run("bash", "scripts/doctor.sh", required=False).returncode == 0)
    data = deps.parse()
    if deps.agent_enabled(data, "codex"):
        print("  Remote Control:", "running" if probe("bash", "scripts/remote-control.sh", "status") else "inactive or unavailable")
    serena = next((t for t in deps.enabled(data) if t["id"] == "serena" and t["placement"] == "embedded"), None)
    if serena:
        check("Serena executable", probe("podman", "exec", agent, "test", "-x",
              serena["integration"]["command"]) is not None)
        print("  Multi-project (configured):", ENV.get("SERENA_MULTI_PROJECT", "false"))
    print("  gopls:", probe("podman", "exec", agent, "gopls", "version") or "not detected")
    print("STORAGE", flush=True)
    valid = run("bash", "scripts/check-agent-state.sh", required=False).returncode == 0
    check("Workspace and state mounts", valid)
    if valid:
        git = deps.git_directory()
        print("  Git:", "disabled" if not git else "writable in workspace" if deps.workspace_child(git) else "read-only")
        print("  Knowledge:", "writable mount" if deps.knowledge_directory() else "disabled")
        if deps.agent_enabled(data, "codex"):
            check("Codex workspace key", probe("podman", "exec", agent, "cat",
                  "/root/.codex/.isolated-agent-project-key") == ENV["CODEX_PROJECT_KEY"])
    print("PROJECTS")
    projects = probe("podman", "exec", agent, "workspace-project", "list")
    if projects is None:
        check("Workspace listing", False)
    elif not projects:
        print("  /workspace (no child checkouts)")
    for path in (projects or "").splitlines():
        if not re.fullmatch(r"/workspace/[a-zA-Z0-9][a-zA-Z0-9._-]*(/[a-zA-Z0-9][a-zA-Z0-9._-]*)*", path):
            raise ValueError("Invalid workspace listing")
        print(" ", path)
        if valid and ENV.get("CHECK_GIT") == "true":
            check("origin read access", probe("podman", "exec", "-e", "GIT_TERMINAL_PROMPT=0", agent,
                  "git", "-C", path, "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                  "ls-remote", "origin", "HEAD") is not None)
    print("CONFIGURATION")
    build, recreate = changes(agent)
    print("  Pending rebuild:", build or "no")
    print("  Pending recreation:", "yes" if recreate or build else "no")
    if failures:
        raise ValueError("Failed checks: " + ", ".join(failures))


def upgrade():
    if run("git", "status", "--porcelain", capture=True):
        raise ValueError("Review local changes first. Keep personal profiles in dependencies/local.toml.")
    run("git", "pull", "--ff-only")
    # Start a new Make process so updated recipes and scripts are used.
    run("make", "upgrade-deploy")


def deploy():
    agent = probe("bash", "scripts/service-id.sh", "agent")
    squid = probe("bash", "scripts/service-id.sh", "squid")
    required = (agent, squid)
    if ENV.get("AGENT_NETWORK_MODE") == "direct" and agent:
        if probe("bash", "scripts/check-direct.sh", agent) is None:
            raise ValueError("Direct mode is not active. Run make up first.")
        required = (agent,)
    if not all(cid and probe("podman", "inspect", "--format", "{{.State.Running}}", cid) == "true"
               for cid in required):
        raise ValueError("Upgrade requires a running online stack. Offline and stopped stacks are left unchanged.")
    remote = bool(probe("bash", "scripts/remote-control.sh", "status"))
    run("make", "deps-validate")
    run("make", "preflight")
    build, recreate = changes(agent)
    if build:
        run("make", build)
    if build or recreate:
        run("make", "recreate-agent")
        run("make", "up")
        if remote and deps.agent_enabled(deps.parse(), "codex"):
            run("make", "remote-start")
    run("make", "doctor")


if __name__ == "__main__":
    try:
        action = sys.argv[1]
        if action in ("base", "built", "deployed"):
            stamp(action)
        else:
            {"doctor": doctor, "upgrade": upgrade, "deploy": deploy}[action]()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"{action}: {exc}")
