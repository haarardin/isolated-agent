#!/usr/bin/env bash
set -Eeuo pipefail
# Reject stale containers after PROJECT_DIR, state, or enabled-agent changes.
# This must run before Compose can silently reuse a previous container.
cd "$(dirname "$0")/.."
id="$(bash scripts/service-id.sh agent || true)"
[[ -n "$id" ]] || exit 0
mounts="$(podman inspect "$id" --format '{{json .Mounts}}')"
python3 - "$mounts" "${PROJECT_DIR:-./workspace}" \
 "${CODEX_STATE_MOUNT_TYPE:?}" "${CODEX_STATE_MOUNT_SOURCE:?}" \
 "${CODEX_NAMED_VOLUME:?}" <<'PY'
import json, os, pathlib, sys
sys.path.insert(0, "scripts")
from dependencies import agent_enabled, check_volume_sources, check_git_mount, parse, state_dir, knowledge_directory, enabled
mounts, expected_path, expected_type, expected_source, expected_volume = sys.argv[1:]
info = json.loads(mounts)
if not isinstance(info, list):
    raise SystemExit("ERROR: invalid running agent mounts")
by_dest = {m.get("Destination", ""): m for m in info}

def fail(message):
    raise SystemExit("ERROR: " + message + "; stop active turns, then make recreate-agent")

workspace = by_dest.get("/workspace", {})
if os.path.realpath(workspace.get("Source", "")) != os.path.realpath(expected_path):
    fail("existing agent uses another PROJECT_DIR")

knowledge = by_dest.get("/knowledge")
if os.environ.get("AGENT_KNOWLEDGE") == "true":
    try:
        expected = knowledge_directory()
    except (ValueError, OSError) as exc:
        fail(str(exc))
    if (not knowledge or knowledge.get("Type") != "bind"
            or knowledge.get("RW") is not True
            or os.path.realpath(knowledge.get("Source", "")) != str(expected.resolve())):
        fail("missing or incorrect writable knowledge mount")
elif knowledge is not None:
    fail("disabled knowledge volume is still mounted")

try:
    manifest = parse()
    check_volume_sources(manifest)
    check_git_mount(info)
    for tool in enabled(manifest):
        if tool["placement"] == "embedded" and tool.get("state"):
            target = tool["state"]["target"]
            actual = by_dest.get(target, {})
            expected = state_dir(tool, os.environ["COMPOSE_PROJECT_NAME"])
            if actual.get("Source") != str(expected) or actual.get("RW") is not True:
                fail("incorrect tool state mount: " + target)
except (OSError, ValueError) as exc:
    fail(str(exc))
codex = by_dest.get("/root/.codex")
if agent_enabled(manifest, "codex"):
    if codex is None:
        fail("enabled Codex state is not mounted")
    valid = (
        codex.get("Type", "").lower() == "bind" and
        os.path.realpath(codex.get("Source", "")) == os.path.realpath(expected_source)
    ) if expected_type == "bind" else (
        codex.get("Type", "").lower() == "volume" and
        codex.get("Name", "") == expected_volume
    )
    if not valid:
        fail("existing agent uses another Codex state volume")
elif codex is not None:
    fail("disabled Codex still has a volume mounted")

opencode = by_dest.get("/root/.isolated-opencode")
config = by_dest.get("/opt/isolated-agent/opencode-user.jsonc")
if agent_enabled(manifest, "opencode"):
    if not opencode or not config:
        fail("enabled OpenCode state/config is missing")
    agent = next(a for a in manifest.get("agents", []) if a["id"] == "opencode")
    expected_state = state_dir(agent, os.environ["COMPOSE_PROJECT_NAME"])
    if (os.path.realpath(opencode.get("Source", "")) != os.path.realpath(expected_state)
            or os.path.realpath(config.get("Source", "")) !=
                os.path.realpath("config/opencode.jsonc")
            or config.get("RW", True) is not False):
        fail("existing OpenCode mounts do not match current config")
elif opencode is not None or config is not None:
    fail("disabled OpenCode still has a volume mounted")
PY
