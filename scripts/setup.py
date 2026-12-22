"""First installation only. Keep the versioned profile clean for upgrades."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib

import dependencies as deps

ROOT = deps.ROOT


def ask(label, default):
    return input(f"{label} [{default}]: ").strip() or default


def yes(label, default=True):
    while True:
        reply = ask(label, "Y/n" if default else "y/N").lower()
        if reply in ("y/n", "n/y"):
            return default
        if reply in ("y", "yes", "да", "n", "no", "нет"):
            return reply in ("y", "yes", "да")


def catalog():
    groups = {}
    for path in (ROOT / "config/toolsets.toml", ROOT / "config/toolsets.local.toml"):
        if path.exists():
            for name, packages in tomllib.loads(path.read_text()).items():
                if not deps.IDENT.fullmatch(name) or name in groups:
                    raise ValueError(f"Invalid or duplicate group: {name}")
                deps.check_step(dict(type="apt", packages=packages), name)
                groups[name] = packages
    return groups


def profile(groups, selected, extra, codex, opencode, serena):
    if not (codex or opencode):
        raise ValueError("Select at least one runtime")
    unknown = selected - groups.keys()
    if unknown:
        raise ValueError("Unknown groups: " + ", ".join(sorted(unknown)))
    packages = set(extra)
    for name in selected:
        packages.update(groups[name])
    if serena:
        packages.update(("python3", "python3-venv", "python3-pip"))
    deps.check_step(dict(type="apt", packages=sorted(packages)), "Extra packages")
    # Reuse the pinned installers and options as structured data. Selecting
    # a group must not depend on table order or comments in an example.
    template = tomllib.loads((ROOT / "dependencies/examples/go-opencode-serena.toml").read_text())
    result = []
    def table(header, fields):
        result.append(header)
        for key, value in fields.items():
            if isinstance(value, dict):
                value_text = "{ " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in value.items()) + " }"
            else:
                value_text = json.dumps(value)
            result.append(f"{key} = {value_text}")
        result.append("")
    table("[base]", template["base"])
    table("[apt]", dict(packages=sorted(packages)))
    if "go" in selected:
        for step in template["install"]:
            table("[[install]]", step)
    for agent in template["agents"]:
        table("[[agents]]", dict(id=agent["id"], enabled={"codex": codex, "opencode": opencode}[agent["id"]]))
        for step in agent["install"]:
            table("[[agents.install]]", step)
        table("[agents.state]", agent["state"])
    if serena:
        tool = next(t for t in template["agent_tools"] if t["id"] == "serena")
        table("[[agent_tools]]", {k: tool[k] for k in ("kind", "id", "enabled", "placement")})
        for step in tool["install"]:
            if "go" in selected or "gopls" not in step.get("run", ""):
                table("[[agent_tools.install]]", step)
        table("[agent_tools.state]", tool["state"])
        servers = {}
        if "clangd" in packages:
            servers["cpp"] = "/usr/bin/clangd"
        if "go" in selected:
            servers["go"] = "/usr/local/bin/gopls"
        if servers:
            table("[agent_tools.lsp]", dict(adapter="serena", servers=servers))
        table("[agent_tools.integration]", tool["integration"])
    if "go" in selected:
        table("[project]", template["project"])
    return "\n".join(result)


def storage_settings(home):
    # The outer Make computed these defaults before the workspace was selected.
    for key in ("AGENT_DATA_DIR", "AGENT_NETWORK_NAME", "PROJECT_IMAGE", "CODEX_STATE_MOUNT_SOURCE", "CODEX_PROJECT_KEY", "AGENT_GIT_CREDENTIALS", "GIT_CREDENTIALS_DIR"):
        os.environ.pop(key, None)
    paths = {}
    for key, default in (("PROJECT_DIR", home / "agent-projects"),
                         ("AGENT_DATA_DIR", "./volumes"),
                         ("GIT_CREDENTIALS_DIR", "./volumes/git")):
        path = ask(key + (" (- to disable)" if key.startswith("GIT") else ""), default)
        # Map local choices to the existing workspace-keyed storage mode.
        if key != "PROJECT_DIR" and (ROOT / Path(path).expanduser()) in (ROOT, ROOT / default):
            if key == "GIT_CREDENTIALS_DIR":
                paths["AGENT_GIT_CREDENTIALS"] = "true"
            continue
        if str(path) == "-" and key.startswith("GIT"):
            continue
        path = str(Path(path).expanduser())
        if not re.fullmatch(r"/[A-Za-z0-9_./+@-]+", path) or str(Path(path).resolve()) != path:
            raise ValueError("Use absolute paths without spaces or links")
        paths[key] = path
    workspace = Path(paths["PROJECT_DIR"])
    if workspace.is_relative_to(ROOT) or ROOT.is_relative_to(workspace):
        raise ValueError("Use a workspace separate from isolated-agent")
    os.environ.update(paths)
    deps.data_root()
    deps.git_directory()
    return paths


def main():
    env_file = ROOT / ".env"
    local = ROOT / "dependencies/local.toml"
    if any(p.exists() or p.is_symlink() for p in (env_file, local)):
        raise ValueError("Existing .env or dependencies/local.toml preserved. Edit them and run make deps-validate.")
    home = Path.home()
    project = ask("Compose name", "dev-agent")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Invalid Compose name")
    while True:
        try:
            paths = storage_settings(home)
            break
        except ValueError as exc:
            print(f"Storage: {exc}")
            print("Retry paths. Press Enter for both storage locations to use ./volumes.")
    codex = yes("Codex")
    opencode = yes("OpenCode", not codex)
    serena = yes("Serena MCP")
    multi = serena and yes("Switch Serena across repositories")
    knowledge = yes("Project knowledge")
    remote = codex and yes("Android Remote Control")
    groups = catalog()
    for name, packages in groups.items():
        print(f"{name:14} {' '.join(packages)}")
    selected = set(ask("Group names, space separated (- for none)", "go python search").split()) - {"-"}
    extra = input("Extra Debian packages (optional, space separated): ").split()
    content = profile(groups, selected, extra, codex, opencode, serena)
    settings = dict(COMPOSE_PROJECT_NAME=project, **paths, AGENT_RUNTIME="codex" if codex else "opencode",
                    AGENT_KNOWLEDGE=str(knowledge).lower(), SERENA_MULTI_PROJECT=str(multi).lower(),
                    AGENT_SUBNET="auto")
    os.environ.update(settings)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "profile.toml"
        path.write_text(content)
        deps.generate(deps.parse(path), Path(tmp))
    text = "".join(f"{key}={value}\n" for key, value in settings.items())
    print(text, "Groups:", ", ".join(sorted(selected)), "Extra packages:", *extra)
    if not yes("Save .env and dependencies/local.toml"):
        return
    Path(paths["PROJECT_DIR"]).mkdir(parents=True, exist_ok=True)
    with local.open("x") as stream:
        stream.write(content)
    with env_file.open("x") as stream:
        stream.write(text)
    provider = ROOT / "config/opencode.jsonc"
    if opencode and not provider.exists():
        print("Configure config/opencode.jsonc from your provider settings before make build and make up.")
        return
    if not yes("Build and start"):
        return
    for target in ["deps-validate", "preflight", "build", "up", "doctor"]:
        subprocess.run(["make", target], check=True)
    if codex and yes("Sign in to Codex"):
        subprocess.run(["make", "login"], check=True)
    if remote:
        subprocess.run(["make", "remote-start"], check=True)
        if yes("Pair this device"):
            subprocess.run(["make", "remote-pair"], check=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, EOFError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"setup: {exc}")
