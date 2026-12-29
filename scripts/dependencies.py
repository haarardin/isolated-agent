#!/usr/bin/env python3
"""Generate Podman Containerfiles, Compose sidecars and Codex/OpenCode MCP from TOML.

Python >=3.11 stdlib only; install commands execute only inside build containers.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "dependencies/local.toml"
if not CONFIG.exists():
    CONFIG = ROOT / "dependencies/dependencies.toml"
OUT = ROOT / ".generated"
IDENT = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+.:~_-]*$")


def err(msg):
    raise ValueError(msg)


def strings(value, where):
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        err(where + ": expected nonempty string array")
    return value


def file_path(value, folder):
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        err("Unsafe local file: " + repr(value))
    root = (ROOT / "dependencies" / folder).resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.is_symlink():
        err("Local dependency missing or unsafe: " + repr(value))
    return path


def check_archive(path):
    def check(name, ordinary):
        p = PurePosixPath(name)
        if not ordinary or p.is_absolute() or ".." in p.parts or not name:
            err("Unsafe archive entry: " + repr(name))
    if path.name.endswith((".tar", ".tar.gz", ".tar.xz", ".tgz")):
        with tarfile.open(path) as archive:
            for member in archive:
                check(member.name, member.isdir() or member.isfile())
    elif path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                mode = (member.external_attr >> 16) & 0o170000
                check(member.filename, mode in (0, 0o100000, 0o040000))
    else:
        err("Unsupported archive: " + path.name)


def check_step(step, where):
    if not isinstance(step, dict):
        err(where + " must be a table")
    typ = step.get("type")
    allowed = {"type", "id", "verify"}
    if typ not in ("apt", "deb", "script", "command", "archive"):
        err(where + ": invalid install type")
    if "id" in step and (not isinstance(step["id"], str) or not IDENT.fullmatch(step["id"])):
        err(where + ": invalid id")
    strings(step.get("verify", []), where + ".verify")
    allowed.add("files")
    for resource in strings(step.get("files", []), where + ".files"):
        file_path(resource, "files")
    if typ == "apt":
        allowed.add("packages")
        for pkg in strings(step.get("packages"), where + ".packages"):
            if not PACKAGE.fullmatch(pkg):
                err(where + ": invalid apt package " + pkg)
    if typ in ("deb", "script", "archive"):
        allowed.add("file")
        category = "scripts" if typ == "script" else "packages"
        source = file_path(step.get("file"), category)
        if typ == "deb" and source.suffix != ".deb":
            err(where + ": expected deb")
        if typ == "script":
            allowed.add("args")
            strings(step.get("args", []), where + ".args")
        if typ == "archive":
            allowed.add("destination")
            dest = step.get("destination")
            if not isinstance(dest, str) or not dest.startswith("/") or dest == "/" or ".." in PurePosixPath(dest).parts:
                err(where + ": unsafe destination")
            check_archive(source)
    if typ == "command":
        allowed.add("run")
        if not isinstance(step.get("run"), str) or not step["run"].strip():
            err(where + ": missing command")
    if set(step) - allowed:
        err(where + ": unsupported keys " + repr(set(step)-allowed))


GIT_TARGET = "/root/.config/git"
GIT_IMAGE_CONFIG = "/opt/isolated-agent/git-credentials.conf"
PROTECTED_STATE_TARGETS = (GIT_TARGET, GIT_IMAGE_CONFIG, "/knowledge", "/root/.codex", "/workspace", "/root/.cache", "/tmp", "/run")


def mount_overlap(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def validate_state_target(target, owner, seen):
    if target.startswith("//") or target != posixpath.normpath(target) or not target.startswith("/") or target == "/":
        err(owner + ": state target must be a canonical absolute directory")
    for protected in PROTECTED_STATE_TARGETS:
        if mount_overlap(target, protected):
            err(owner + ": state target overlaps protected mount " + protected)
    for previous, previous_owner in seen.items():
        if mount_overlap(target, previous):
            err(owner + ": state target overlaps tool " + previous_owner + " at " + previous)
    seen[target] = owner


def package_install_enabled():
    value = os.environ.get("AGENT_ALLOW_PACKAGE_INSTALL", "false")
    if value not in ("true", "false"):
        err("AGENT_ALLOW_PACKAGE_INSTALL must be true or false")
    return value == "true"


def parse(path=CONFIG):
    package_install_enabled()
    data = tomllib.loads(path.read_text())
    if set(data) - {"base", "apt", "install", "agents", "agent_tools", "project"}:
        err("Unknown top-level sections")
    if data.get("base", {}).get("image", "debian:13-slim") not in ("debian:13-slim", "docker.io/library/debian:13-slim"):
        err("This release supports Debian 13 slim only")
    apt = data.get("apt", {})
    if set(apt) - {"packages"}:
        err("Unknown apt settings")
    check_step({"type": "apt", "packages": apt.get("packages", [])}, "apt")
    installs = data.get("install", [])
    if not isinstance(installs, list):
        err("install must be an array")
    for i, step in enumerate(installs):
        check_step(step, "install[" + str(i) + "]")
    seen = set()
    state_targets = {}
    agents = data.get("agents", [])
    if not isinstance(agents, list):
        err("agents must be an array")
    registered = json.loads((ROOT / "config/agent-runtimes.json").read_text())
    for agent in agents:
        if not isinstance(agent, dict):
            err("agents entries must be tables")
        aid = agent.get("id")
        if not isinstance(aid, str) or not IDENT.fullmatch(aid) or aid in seen:
            err("Invalid/duplicate agent id: " + str(aid))
        if aid not in registered:
            err(aid + ": not registered in config/agent-runtimes.json")
        seen.add(aid)
        if set(agent) - {"id", "enabled", "install", "state"}:
            err(aid + ": unknown agent fields")
        if not isinstance(agent.get("enabled"), bool):
            err(aid + ": enabled must be explicitly true/false")
        steps_list = agent.get("install", [])
        if not isinstance(steps_list, list) or not steps_list:
            err(aid + ": requires installation steps")
        for i, step in enumerate(steps_list):
            check_step(step, aid + ".install[" + str(i) + "]")
        state = agent.get("state")
        if not isinstance(state, dict) or set(state) != {"base", "target"}:
            err(aid + ": requires state.base and state.target")
        base, target = state["base"], state["target"]
        if (not isinstance(base, str) or not
                (base.startswith("./volumes/") or base.startswith("volumes/"))
                or ".." in Path(base).parts):
            err(aid + ": state base must be under repository volumes/")
        if (not isinstance(target, str) or not target.startswith("/")
                or target != posixpath.normpath(target) or target == "/"
                or ".." in PurePosixPath(target).parts):
            err(aid + ": invalid agent state target")
        # Keep existing Codex volume migration semantics. Other agents use
        # generic per-project mounted state and cannot overlap Codex mounts.
        if aid == "codex" and target != "/root/.codex":
            err("codex: state target must be /root/.codex")
        if aid == "opencode" and target != "/root/.isolated-opencode":
            err("opencode: state target must be /root/.isolated-opencode")
        if agent["enabled"]:
            if aid == "codex":
                state_targets[target] = aid
            else:
                validate_state_target(target, aid, state_targets)
    tools = data.get("agent_tools", [])
    if not isinstance(tools, list):
        err("agent_tools must be an array")
    for tool in tools:
        if not isinstance(tool, dict):
            err("agent_tools entries must be tables")
        tid = tool.get("id")
        if not isinstance(tid, str) or not IDENT.fullmatch(tid) or tid in seen:
            err("Invalid/duplicate agent tool id: " + str(tid))
        seen.add(tid)
        if set(tool) - {"id", "enabled", "placement", "kind", "install", "runtime", "integration", "state", "lsp"}:
            err("Unknown agent tool fields")
        if not isinstance(tool.get("enabled", True), bool):
            err("Tool enabled must be bool")
        where, kind = tool.get("placement"), tool.get("kind")
        if where not in ("embedded", "sidecar", "external") or kind not in ("mcp", "cli"):
            err(tid + ": invalid placement/kind")
        toolsteps = tool.get("install", [])
        if not isinstance(toolsteps, list):
            err("Tool install must be an array")
        for i, step in enumerate(toolsteps):
            check_step(step, tid + ".install[" + str(i) + "]")
        run, it = tool.get("runtime", {}), tool.get("integration", {})
        lsp = tool.get("lsp")
        if lsp is not None:
            if not isinstance(lsp, dict) or set(lsp) != {"adapter", "servers"}:
                err(tid + ": lsp requires adapter and servers")
            if lsp["adapter"] != "serena":
                err(tid + ": unsupported LSP consumer adapter (currently: serena)")
            servers = lsp["servers"]
            if not isinstance(servers, dict) or not servers:
                err(tid + ": lsp.servers must be nonempty")
            for language, executable in servers.items():
                if not isinstance(language, str) or not IDENT.fullmatch(language):
                    err(tid + ": invalid LSP language identifier")
                if not isinstance(executable, str) or not executable.startswith("/") or ".." in PurePosixPath(executable).parts or any(ch.isspace() for ch in executable):
                    err(tid + ": LSP executable must be a safe absolute path")
            if kind != "mcp" or where != "embedded" or tool.get("integration", {}).get("transport") != "stdio":
                err(tid + ": Serena LSP binding requires embedded MCP stdio")
            if tool.get("state", {}).get("target") != "/root/.serena":
                err(tid + ": Serena LSP binding requires persistent /root/.serena state")
        state = tool.get("state", {})
        if not isinstance(state, dict) or set(state) - {"base", "target"}:
            err(tid + ": invalid tool state fields")
        if state:
            base = state.get("base", "./volumes/tools/" + tid)
            mount = state.get("target")
            if not isinstance(base, str) or not (base.startswith("./volumes/") or base.startswith("volumes/")) or ".." in Path(base).parts:
                err(tid + ": state base must be under this repository's volumes/")
            if not isinstance(mount, str) or not mount.startswith("/") or mount == "/" or ".." in PurePosixPath(mount).parts:
                err(tid + ": state target must be an absolute container directory")
            if where == "external":
                err(tid + ": external tool cannot mount local state")
            if tool.get("enabled", True):
                validate_state_target(mount, tid, state_targets)
        if not isinstance(run, dict) or not isinstance(it, dict):
            err(tid + ": invalid runtime/integration")
        if where == "external" and (toolsteps or run):
            err("External tools cannot install local binaries")
        if where == "sidecar":
            strings(run.get("command"), tid + ".runtime.command")
            port = run.get("port")
            if type(port) is not int or port < 1 or port > 65535:
                err(tid + ": invalid sidecar port")
            if set(run) - {"command", "port"}:
                err("Unknown sidecar runtime field")
        elif run:
            err("Runtime only for sidecars")
        if kind == "cli":
            if where != "embedded" or it:
                err("CLI tools must be embedded without integration")
        else:
            transport = it.get("transport")
            if transport == "stdio":
                cmd = it.get("command")
                if where != "embedded" or not isinstance(cmd, str) or not cmd.startswith("/"):
                    err("stdio MCP requires embedded executable absolute path")
                strings(it.get("args", []), tid + ".args")
                if set(it) - {"transport", "command", "args"}:
                    err("Invalid stdio integration fields")
            elif transport == "http":
                if where == "embedded":
                    err("HTTP tools must be sidecar or external")
                if where == "external":
                    url = it.get("url")
                    if not isinstance(url, str) or not url.startswith("https://"):
                        err("External MCP must have HTTPS URL")
                    if set(it) - {"transport", "url"}:
                        err("Invalid external integration fields")
                else:
                    endpoint = it.get("path", "/mcp")
                    if not isinstance(endpoint, str) or not endpoint.startswith("/") or ".." in endpoint:
                        err("Invalid sidecar HTTP path")
                    if set(it) - {"transport", "path"}:
                        err("Invalid sidecar integration fields")
            else:
                err("MCP transport must be stdio or http")
    project = data.get("project", {})
    if not isinstance(project, dict) or set(project) - {"test", "race", "integration", "lint"}:
        err("Invalid project tasks")
    if not all(isinstance(c, str) for c in project.values()):
        err("Project tasks must be commands")
    return data


def lsp_configuration_warnings(data):
    """Advise when a locally installed C/C++ LSP is invisible to Serena.

    A missing declarative binding is allowed (some tools use their own
    download flow), but on isolated networks it causes the original
    'cpp: Error extracting archive' problem despite clangd being installed.
    """
    apt_packages = data.get("apt", {}).get("packages", [])
    have_clangd = any(p == "clangd" or p.startswith("clangd-") for p in apt_packages)
    if not have_clangd:
        return []
    warnings = []
    for tool in enabled(data):
        if (tool.get("id") == "serena"
                and tool.get("kind") == "mcp"
                and tool.get("placement") == "embedded"
                and tool.get("lsp") is None):
            warnings.append(
                "Serena is enabled and apt installs clangd, but no "
                "[agent_tools.lsp] is configured. For offline cpp analysis, "
                "add [agent_tools.lsp] with adapter = \"serena\" and "
                "servers = { cpp = \"/usr/bin/clangd\" } before "
                "[agent_tools.integration]. Otherwise Serena may attempt "
                "to download clangd and fail with 'Error extracting archive'."
            )
    return warnings


def run_line(command):
    return "RUN " + json.dumps(["/bin/bash", "-euo", "pipefail", "-c", command])


def steps(lines, items):
    for step in items:
        typ = step["type"]
        lines.append("# " + step.get("id", typ))
        for resource in step.get("files", []):
            source = "dependencies/files/" + resource
            target_resource = "/opt/isolated-install/files/" + resource
            lines.append("COPY " + json.dumps([source, target_resource]))
        if typ in ("deb", "script", "archive"):
            folder = "scripts" if typ == "script" else "packages"
            path = step["file"]
            target = "/opt/isolated-install/" + folder + "/" + path
            lines.append("COPY " + json.dumps(["dependencies/" + folder + "/" + path, target]))
        if typ == "apt":
            pkgs = " ".join(shlex.quote(x) for x in step["packages"])
            command = ("apt-get update && apt-get install -y --no-install-recommends " + pkgs + " && rm -rf /var/lib/apt/lists/*") if pkgs else "true"
        elif typ == "deb":
            command = "apt-get update && apt-get install -y --no-install-recommends " + shlex.quote(target) + " && rm -rf /var/lib/apt/lists/*"
        elif typ == "script":
            command = "bash " + shlex.quote(target) + " " + " ".join(shlex.quote(x) for x in step.get("args", []))
        elif typ == "archive":
            d = shlex.quote(step["destination"])
            command = ("mkdir -p " + d + " && unzip -q " + shlex.quote(target) + " -d " + d) if target.endswith(".zip") else ("mkdir -p " + d + " && tar -xf " + shlex.quote(target) + " -C " + d)
        else:
            command = step["run"]
        lines.append(run_line(command))
        for test in step.get("verify", []):
            lines.append(run_line(test))



def data_root():
    value = os.environ.get("AGENT_DATA_DIR")
    if not value:
        return ROOT / "volumes"
    path = Path(value)
    workspace = (ROOT / os.environ.get("PROJECT_DIR", "./workspace")).resolve()
    if (not path.is_absolute() or path.resolve() != path or not re.fullmatch(r"/[a-zA-Z0-9._/+@-]+", value)):
        err("AGENT_DATA_DIR must be an absolute host path without links or spaces")
    if workspace.is_relative_to(path):
        err("AGENT_DATA_DIR cannot contain or equal PROJECT_DIR")
    for other in (ROOT, external_git_directory()):
        if other and (path.is_relative_to(other) or other.is_relative_to(path)):
            err("AGENT_DATA_DIR must be separate from the checkout and Git credentials")
    if path.exists() and not path.is_dir():
        err("AGENT_DATA_DIR must be a directory")
    return path


def data_path(relative):
    path = data_root() / relative
    if path.resolve() != path:
        err("Refusing symlinked state directory: " + str(path))
    return path


def state_dir(tool, project_name):
    state = tool.get("state", {})
    if not state:
        return None
    key = os.environ.get("CODEX_PROJECT_KEY", "")
    if not re.fullmatch(r"[0-9a-f]{24}", key):
        project_dir = (ROOT / os.environ.get("PROJECT_DIR", "./workspace")).resolve()
        key = hashlib.sha256((project_name + "\0" + str(project_dir)).encode()).hexdigest()[:24]
    base = Path(state.get("base", "./volumes/tools/" + tool["id"])).relative_to("volumes")
    return data_path(base / key)


def opencode_user_config():
    """Local runtime configuration is deliberately outside PROJECT_DIR.

    The file is never baked into an image and never mounted read-write.
    """
    return ROOT / "config" / "opencode.jsonc"


def verify_opencode_user_config():
    path = opencode_user_config()
    if path.is_symlink() or not path.is_file():
        err("OpenCode requires a regular local config file at config/opencode.jsonc; "
            "copy config/opencode.example.jsonc to config/opencode.jsonc "
            "(the destination is gitignored).")
    return path


# credential-store treats an absent path as a wildcard. Check the request
# before forwarding it, even with useHttpPath enabled.
GIT_CONFIG_FILE = ROOT / "config/git-credentials.conf"


def external_git_directory():
    value = os.environ.get("GIT_CREDENTIALS_DIR")
    if not value:
        return None
    path = Path(value)
    if (not path.is_absolute() or path.resolve() != path or str(path) != value.rstrip("/")
            or any(c in value for c in "$:\\") or not value.isprintable()):
        err("GIT_CREDENTIALS_DIR requires an absolute, non-symlink host path without Compose substitutions")
    if path.is_relative_to(ROOT) or ROOT.is_relative_to(path):
        err("GIT_CREDENTIALS_DIR must be outside the isolated-agent build context")
    return path


def workspace_volume(setting, name):
    flag = os.environ.get(setting, "false")
    if flag == "false":
        return None
    if flag != "true":
        err(setting + " must be true or false")
    project = os.environ.get("COMPOSE_PROJECT_NAME", "isolated-agent-demo")
    workspace = (ROOT / os.environ.get("PROJECT_DIR", "./workspace")).resolve()
    key = hashlib.sha256((project + "\0" + str(workspace)).encode()).hexdigest()[:24]
    base = data_path(name) if name == "knowledge" else ROOT / "volumes" / name
    directory = base / key
    if directory.resolve() != directory or workspace.is_relative_to(base) or (base.is_relative_to(workspace) and not (name == "knowledge" and os.environ.get("AGENT_DATA_DIR"))):
        err(setting + " requires a separate, non-symlink directory outside PROJECT_DIR")
    return directory


def git_directory():
    # An explicit opt-out always wins, including in an existing .env.
    if os.environ.get("AGENT_GIT_CREDENTIALS") == "false":
        return None
    external = external_git_directory()
    if external is not None:
        if os.environ.get("AGENT_GIT_CREDENTIALS", "true") != "true":
            err("AGENT_GIT_CREDENTIALS must be true or false")
        return external
    return workspace_volume("AGENT_GIT_CREDENTIALS", "git")


def knowledge_directory():
    return workspace_volume("AGENT_KNOWLEDGE", "knowledge")


def validate_git_store(directory):
    """Inspect an existing store without creating files or reading any tokens."""
    if directory.is_symlink() or not directory.is_dir():
        err("Expected a Git directory without symlinks")
    external = directory == external_git_directory()
    allowed = {"credentials"} if external else {"config", "credentials"}
    for path in directory.iterdir():
        if path.name not in allowed:
            err("Unexpected Git directory entry; keep only " + " and ".join(sorted(allowed)))
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            err("Expected regular Git " + path.name + " file without links")
    config = directory / "config"
    if not external and config.exists() and config.read_bytes() != GIT_CONFIG_FILE.read_bytes():
        err("Unexpected Git helper config in credential directory")


def workspace_child(path):
    workspace = (ROOT / os.environ.get("PROJECT_DIR", "./workspace")).resolve()
    return workspace in path.parents


def check_git_mount(mounts):
    """Check the saved bind before resuming the agent or opening a new session."""
    expected = git_directory()
    matches = [m for m in mounts if m.get("Destination") == GIT_TARGET]
    if expected is None:
        if matches:
            err("disabled Git credentials are still mounted")
        return
    writable = workspace_child(expected)
    if (len(matches) != 1 or matches[0].get("Type") != "bind"
            or matches[0].get("RW") is not writable
            or matches[0].get("Source") != str(expected)):
        err("missing or incorrect " + ("writable" if writable else "read-only") + " Git credential mount")
    validate_git_store(expected)


def prepare_git(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    validate_git_store(directory)
    if directory == external_git_directory():
        credentials = directory / "credentials"
        if not credentials.exists():
            credentials.touch(mode=0o600, exist_ok=False)
        return
    # Keep old containers and existing keyed stores usable without migration.
    git_config = GIT_CONFIG_FILE.read_text()
    config = directory / "config"
    if not config.exists():
        with config.open("x") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(git_config)


def check_volume_sources(data):
    # Explicit children of the workspace share its access. Runtime stores must stay distinct.
    project = os.environ.get("COMPOSE_PROJECT_NAME", "isolated-agent-demo")
    storage = data_root()
    sources = []
    if agent_enabled(data, "codex") and os.environ.get("CODEX_STATE_MOUNT_TYPE", "bind") == "bind":
        codex = ROOT / os.environ.get("CODEX_STATE_MOUNT_SOURCE", str(storage / "codex"))
        if os.environ.get("AGENT_DATA_DIR") and (codex.resolve() != codex or not codex.is_relative_to(storage / "codex")):
            err("Remove conflicting CODEX_STATE_VOLUME or unset AGENT_DATA_DIR")
        sources.append(codex.resolve())
    for item in [*enabled_agents(data), *enabled(data)]:
        if item["id"] == "codex" and item in enabled_agents(data):
            continue
        path = state_dir(item, project)
        if path is not None:
            if os.environ.get("AGENT_DATA_DIR") and any(
                    path.is_relative_to(other) or other.is_relative_to(path) for other in sources):
                err("Overlapping runtime state paths: " + item["id"])
            sources.append(path)
    external = external_git_directory()
    workspace = (ROOT / os.environ.get("PROJECT_DIR", "./workspace")).resolve()
    if external is not None and (workspace.is_relative_to(external) or any(
            external.is_relative_to(source) or source.is_relative_to(external) for source in sources)):
        err("GIT_CREDENTIALS_DIR overlaps workspace or runtime state")
    for name, flag in (("git", "AGENT_GIT_CREDENTIALS"), ("knowledge", "AGENT_KNOWLEDGE")):
        base = (storage / name if name == "knowledge" else ROOT / "volumes" / name).resolve()
        protected = base.exists() or os.environ.get(flag) == "true"
        if workspace.is_relative_to(base) or (protected and workspace in base.parents
                and not (name == "knowledge" and os.environ.get("AGENT_DATA_DIR") and workspace_child(storage))):
            err(f"Workspace overlaps reserved volumes/{name}")
        for source in sources:
            if source.is_relative_to(base) or (protected and base.is_relative_to(source)):
                err(f"Workspace or runtime state overlaps reserved volumes/{name}")


def prepare_tool_state(data):
    check_volume_sources(data)
    if os.environ.get("AGENT_DATA_DIR"):
        data_root().mkdir(mode=0o700, parents=True, exist_ok=True)
    knowledge = knowledge_directory()
    if knowledge:
        knowledge.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = git_directory()
    if directory:
        prepare_git(directory)
    if agent_enabled(data, "opencode"):
        verify_opencode_user_config()
    project_name = os.environ.get("COMPOSE_PROJECT_NAME", "isolated-agent-demo")
    for tool in [*enabled_agents(data), *enabled(data)]:
        # Codex still uses the existing CODEX_STATE_VOLUME host preparation:
        # this supports legacy named volumes without changing history/auth.
        if tool["id"] == "codex" and tool in enabled_agents(data):
            continue
        path = state_dir(tool, project_name)
        if path is None:
            continue
        if not path.is_relative_to(data_root()) or path.is_symlink():
            err("Unsafe tool persistent state path: " + str(path))
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        if not path.is_dir():
            err("Tool state directory not accessible: " + str(path))
        print("Tool state ready:", tool["id"], path)


def enabled_agents(data):
    return [a for a in data.get("agents", []) if a["enabled"]]


def agent_enabled(data, agent_id):
    return any(a["id"] == agent_id and a["enabled"] for a in data.get("agents", []))


def enabled(data):
    # Supporting tools (MCP, sidecars) remain separate from coding runtimes.
    return [t for t in data.get("agent_tools", []) if t.get("enabled", True)]


def stdio_command(tool):
    integration = tool["integration"]
    command = integration["command"]
    args = integration.get("args", [])
    mode = os.environ.get("SERENA_MULTI_PROJECT", "false")
    if tool["id"] != "serena" or mode == "false":
        return [command, *args]
    if mode != "true":
        err("SERENA_MULTI_PROJECT must be true or false")
    if (tool.get("state", {}).get("target") != "/root/.serena"
            or PurePosixPath(command).name != "serena"
            or args[:1] != ["start-mcp-server"]
            or [a for a in args if a.startswith("--transport")] != ["--transport=stdio"]
            or [a for a in args if a.startswith("--context")] != ["--context=codex"]
            # A positional argument is a second (deprecated) project selector.
            or any(not a.startswith("--") or a == "--" for a in args[1:])
            or args.count("--project=/workspace") != 1
            or any(a.startswith("--project") and a != "--project=/workspace" for a in args)):
        err("SERENA_MULTI_PROJECT requires the standard Serena stdio command with --project=/workspace and /root/.serena")
    python = str(PurePosixPath(command).parent / "python")
    return [python, "-I", "/opt/isolated-agent/serena-session.py", command,
            *(a for a in args if a != "--project=/workspace")]


def generate(data, folder=OUT):
    check_volume_sources(data)
    if os.environ.get("SERENA_MULTI_PROJECT", "false") != "false" and not any(
            t["id"] == "serena" and t.get("integration", {}).get("transport") == "stdio"
            for t in enabled(data)):
        err("SERENA_MULTI_PROJECT requires the enabled embedded Serena stdio tool")
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["# Generated file: no manual changes.",
             "ARG BASE_IMAGE=localhost/isolated-agent-base:dev",
             "FROM " + "$" + "{BASE_IMAGE}", "WORKDIR /workspace"]
    steps(lines, [{"type": "apt", "packages": data.get("apt", {}).get("packages", [])}])
    steps(lines, data.get("install", []))
    for agent in enabled_agents(data):
        lines.append("# Enabled coding agent: " + agent["id"])
        steps(lines, agent.get("install", []))
    for tool in enabled(data):
        if tool["placement"] == "embedded":
            lines.append("# Embedded tool: " + tool["id"])
            steps(lines, tool.get("install", []))
    (folder / "Containerfile.dependencies").write_text("\n".join(lines) + "\n")
    project_name = os.environ.get("COMPOSE_PROJECT_NAME", "isolated-agent-demo")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", project_name):
        err("Unsafe Compose project name for MCP DNS")
    sidecars = []
    compose = ["# Generated sidecar overlay", "services:"]
    agent_states = [(t, state_dir(t, project_name)) for t in
                    [*enabled_agents(data), *enabled(data)]
                    if t.get("state") and (t.get("placement", "embedded") == "embedded")
                    and t["id"] != "codex"]
    git_dir = git_directory()
    knowledge = knowledge_directory()
    volumes = agent_enabled(data, "codex") or agent_states or git_dir or knowledge
    packages = package_install_enabled()
    if volumes or packages:
        compose.append("  agent:")
    if packages:
        # Keep cap_drop: ALL in the base. Allow apt's _apt user switch and
        # dpkg ownership, permissions and file capabilities on unpack.
        compose += ["    read_only: false", "    cap_add:",
                    "      - CHOWN", "      - DAC_OVERRIDE", "      - FOWNER",
                    "      - FSETID", "      - SETGID", "      - SETUID", "      - SETFCAP"]
    if volumes:
        compose.append("    volumes:")
        if agent_enabled(data, "codex"):
            compose += ["      - type: ${CODEX_STATE_MOUNT_TYPE:-bind}",
                        "        source: ${CODEX_STATE_MOUNT_SOURCE:-./volumes/codex}",
                        "        target: /root/.codex",
                        "        read_only: false"]
        for t, path in agent_states:
            compose.append("      - " + json.dumps(str(path) + ":" + t["state"]["target"] + ":rw"))
    # The provider config stays in the isolated-agent checkout, not /workspace
    # or the immutable image. A single read-only file is the only extra bind.
    # Do not check the file at generation/build time: the developer creates it
    # before `make up` and prepare_tool_state verifies it is a regular file.
    if agent_enabled(data, "opencode"):
        compose.append("      - " + json.dumps(
            str(opencode_user_config()) + ":/opt/isolated-agent/opencode-user.jsonc:ro"))
    if knowledge:
        compose += ["      - type: bind",
                    "        source: " + json.dumps(str(knowledge)),
                    "        target: /knowledge",
                    "        read_only: false"]
    env = {}
    for key, path in (("AGENT_DATA_REL", data_root()), ("AGENT_GIT_REL", external_git_directory())):
        if path and workspace_child(path):
            env[key] = str(path.relative_to((ROOT / os.environ["PROJECT_DIR"]).resolve()))
    if git_dir:
        git_config = GIT_IMAGE_CONFIG if external_git_directory() else GIT_TARGET + "/config"
        compose += ["      - type: bind",
                    "        source: " + json.dumps(str(git_dir)),
                    "        target: " + GIT_TARGET,
                    "        read_only: " + ("false" if workspace_child(git_dir) else "true")]
        env.update(GIT_CONFIG_GLOBAL=git_config, GIT_TERMINAL_PROMPT="0")
    rewrite = ""
    host = os.environ.get("GIT_HTTPS_HOST", "")
    if host:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
            err("GIT_HTTPS_HOST expects a hostname only")
        prefixes = [f"git@{host}:", f"ssh://git@{host}/", f"ssh://git@{host}:22/"]
        # Codex can filter Git's numbered KEY variables while retaining COUNT.
        rewrite = f'[url "https://{host}/"]\n' + "".join(f"    insteadOf = {prefix}\n" for prefix in prefixes)
    (folder / "git-rewrite.conf").write_text(rewrite)
    if env:
        if not any(line == "  agent:" for line in compose):
            compose.append("  agent:")
        compose.append("    environment:")
        for key, value in env.items():
            compose.append("      " + key + ": " + (value if key == "GIT_CONFIG_GLOBAL" else json.dumps(value)))
    mcp = ["# Generated MCP configuration"]
    opencode_servers = {}
    for tool in enabled(data):
        tid, where, kind = tool["id"], tool["placement"], tool["kind"]
        if where == "sidecar":
            sidecars.append(tid)
            side = ["ARG BASE_IMAGE=localhost/isolated-agent-base:dev", "FROM " + "$" + "{BASE_IMAGE}", "WORKDIR /workspace"]
            steps(side, tool.get("install", []))
            (folder / ("Containerfile.tool-" + tid)).write_text("\n".join(side) + "\n")
            alias = project_name + "-tool-" + tid
            compose += ["  tool-" + tid + ":",
                        "    image: localhost/isolated-agent-tool-" + project_name + "-" + tid + ":dev",
                        "    labels:", '      isolated-agent.managed-tool: "true"',
                        "    read_only: true", "    cap_drop:", "      - ALL",
                        "    security_opt:", "      - no-new-privileges:true",
                        "    volumes:", "      - " + "$" + "{PROJECT_DIR:-./workspace}:/workspace:ro",
                        *([] if not tool.get("state") else ["      - " + json.dumps(str(state_dir(tool, project_name)) + ":" + tool["state"]["target"] + ":rw")]),
                        "    tmpfs:", "      - /tmp:rw,nosuid,nodev,size=128m",
                        "    networks:", "      isolated-dev:", "        aliases:", "          - " + alias,
                        "    command: " + json.dumps(tool["runtime"]["command"])]
        if kind != "mcp":
            continue
        i = tool["integration"]
        mcp += ["", "[mcp_servers." + tid + "]"]
        if i["transport"] == "stdio":
            argv = stdio_command(tool)
            mcp += ["command = " + json.dumps(argv[0]), "args = " + json.dumps(argv[1:])]
            opencode_servers[tid] = {"type": "local", "command": argv}
        else:
            url = i["url"] if where == "external" else ("http://" + project_name + "-tool-" + tid + ":" + str(tool["runtime"]["port"]) + i.get("path", "/mcp"))
            mcp += ["url = " + json.dumps(url)]
            opencode_servers[tid] = {"type": "remote", "url": url}
    # An empty services mapping needs {}, but an agent-only overlay already
    # contains a valid mapping. Appending {} to its final volume line breaks
    # YAML parsing (notably for embedded Serena with persistent state).
    if len(compose) == 2:
        compose[1] = "services: {}"
    (folder / "compose.tools.yaml").write_text("\n".join(compose) + "\n")
    (folder / "codex-mcp.toml").write_text("\n".join(mcp) + "\n")
    # V2 expects mcp.servers, not the V1 flat mcp.<name> layout.
    opencode = {"$schema": "https://opencode.ai/config.json", "mcp": {"servers": opencode_servers}}
    (folder / "opencode-mcp.json").write_text(json.dumps(opencode, indent=2, sort_keys=True) + "\n")
    (folder / "agents-enabled.txt").write_text(
        "".join(agent["id"] + "\n" for agent in enabled_agents(data)))
    # Consumer adapters are explicit. An empty file is a no-op at runtime.
    lsp_bindings = []
    for tool in enabled(data):
        binding = tool.get("lsp")
        if not binding:
            continue
        tool_bin = PurePosixPath(tool["integration"]["command"])
        lsp_bindings.append({
            "tool": tool["id"],
            "adapter": binding["adapter"],
            "multi_project": tool["id"] == "serena" and os.environ.get("SERENA_MULTI_PROJECT") == "true",
            "state": tool["state"]["target"],
            "python": str(tool_bin.parent / "python"),
            "command": tool["integration"]["command"],
            "servers": binding["servers"],
        })
    (folder / "tool-lsp.json").write_text(json.dumps(lsp_bindings, indent=2, sort_keys=True) + "\n")
    (folder / "project-commands.json").write_text(json.dumps(data.get("project", {}), indent=2) + "\n")
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode())
    for step in data.get("install", []) + [s for t in [*enabled_agents(data), *enabled(data)] for s in t.get("install", [])]:
        if step["type"] in ("script", "deb", "archive"):
            digest.update(file_path(step["file"], "scripts" if step["type"] == "script" else "packages").read_bytes())
        for resource in step.get("files", []):
            digest.update(file_path(resource, "files").read_bytes())
    summary = {"fingerprint": digest.hexdigest()[:16], "sidecars": sidecars}
    (folder / "manifest.json").write_text(json.dumps(summary) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("validate", "plan", "generate", "build", "project-command", "sidecar-services", "tool-state", "agent-enabled", "require-agent"))
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--engine", default="podman")
    parser.add_argument("--base-image", default="localhost/isolated-agent-base:dev")
    parser.add_argument("--codex-image", default="localhost/isolated-agent-codex:dev")
    parser.add_argument("--deps-image", default="localhost/isolated-agent-dependencies:dev")
    parser.add_argument("--no-cache", action="store_true", help="Rebuild image layers without Podman cache")
    parser.add_argument("--name", default="")
    args = parser.parse_args()
    try:
        data = parse(args.config)
        if args.action in ("agent-enabled", "require-agent"):
            if args.action == "agent-enabled" and args.name in ("codex", "opencode"):
                print("true" if agent_enabled(data, args.name) else "false")
                return 0
            if not args.name or args.name not in {a["id"] for a in data.get("agents", [])}:
                err("Unknown agent: " + args.name)
            yes = agent_enabled(data, args.name)
            if args.action == "agent-enabled":
                print("true" if yes else "false")
                return 0
            if not yes:
                err("Agent " + args.name + " is disabled; enable it in [[agents]] and rebuild")
            return 0
        if args.action == "validate":
            check_volume_sources(data)
            store = git_directory()
            if store is not None and store.exists():
                validate_git_store(store)
            print("Dependencies config valid")
            for warning in lsp_configuration_warnings(data):
                print("WARNING:", warning, file=sys.stderr)
            return 0
        if args.action == "tool-state":
            prepare_tool_state(data)
            return 0
        if args.action == "sidecar-services":
            print(" ".join("tool-" + x["id"] for x in enabled(data) if x["placement"] == "sidecar"))
            return 0
        if args.action == "project-command":
            value = data.get("project", {}).get(args.name, "")
            if not value:
                err("No project command " + args.name + " configured")
            print(value)
            return 0
        summary = generate(data)
        print("Dependencies:", summary)
        if args.action == "plan":
            for warning in lsp_configuration_warnings(data):
                print("WARNING:", warning, file=sys.stderr)
        if args.action != "build":
            return 0
        build_cmd = [args.engine, "build"]
        if args.no_cache:
            build_cmd.append("--no-cache")
        build_cmd += ["-f", str(OUT / "Containerfile.dependencies"),
                      "--build-arg", "BASE_IMAGE=" + args.base_image,
                      "-t", args.deps_image, "."]
        subprocess.run(build_cmd, cwd=ROOT, check=True)
        for name in summary["sidecars"]:
            subprocess.run([args.engine, "build", "-f", str(OUT / ("Containerfile.tool-" + name)),
                            "--build-arg", "BASE_IMAGE=" + args.base_image,
                            "-t", "localhost/isolated-agent-tool-" + os.environ.get("COMPOSE_PROJECT_NAME", "isolated-agent-demo") + "-" + name + ":dev", "."],
                           cwd=ROOT, check=True)
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError, tomllib.TOMLDecodeError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
