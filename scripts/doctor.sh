#!/usr/bin/env bash
set -Eeuo pipefail

compose=(bash scripts/compose.sh)
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
"${compose[@]}" ps >/dev/null 2>&1 || fail "Compose environment is not available"

"${compose[@]}" exec agent sh -c '
set -eu

enabled=/opt/isolated-agent/agents-enabled.txt
test -f "$enabled" || { echo "ERROR: missing enabled-agent manifest" >&2; exit 1; }

printf "PATH:            %s\n" "$PATH"
if grep -Fxq codex "$enabled"; then
    command -v codex >/dev/null 2>&1 || {
        echo "ERROR: enabled Codex binary missing" >&2; exit 1;
    }
    printf "Codex:           "
    codex --version
    cli_executable="$(readlink -f "$(command -v codex)")"
    package_root="$(dirname "$(dirname "$cli_executable")")"
    test -f "$package_root/codex-package.json" &&
      test -x "$package_root/bin/codex-code-mode-host" || {
        echo "ERROR: incomplete Codex managed runtime package" >&2; exit 1;
      }
    test -w /root/.codex || { echo "ERROR: Codex state not writable" >&2; exit 1; }
else
    if command -v codex >/dev/null 2>&1; then
        echo "ERROR: disabled Codex binary is installed" >&2; exit 1;
    fi
    printf "Codex:           disabled\n"
fi

if grep -Fxq opencode "$enabled"; then
    command -v opencode >/dev/null 2>&1 || {
        echo "ERROR: enabled OpenCode binary missing" >&2; exit 1;
    }
    # The native binary initializes logs even for --version. On the read-only
    # root filesystem it must run through the OpenCode wrapper, which exports
    # persistent XDG_* paths into the writable, project-scoped state volume.
    test -w /root/.isolated-opencode &&
      test -r /opt/isolated-agent/opencode-user.jsonc || {
        echo "ERROR: OpenCode state/config mount is unavailable" >&2; exit 1;
      }
    test -x /usr/local/bin/isolated-agent-opencode || {
        echo "ERROR: OpenCode XDG wrapper is missing" >&2; exit 1;
    }
    printf "OpenCode:        "
    /usr/local/bin/isolated-agent-opencode --version
else
    if command -v opencode >/dev/null 2>&1; then
        echo "ERROR: disabled OpenCode binary is installed" >&2; exit 1;
    fi
    printf "OpenCode:        disabled\n"
fi

if command -v go >/dev/null 2>&1; then
    printf "Go:              "
    go version
else
    printf "Go:              not installed (optional)\n"
fi

test "$(pwd -P)" = /workspace || {
    echo "ERROR: expected working directory /workspace" >&2; exit 1;
}
test -w /workspace || { echo "ERROR: workspace not writable" >&2; exit 1; }
test -w /root/.cache || { echo "ERROR: build cache not writable" >&2; exit 1; }

# Check the actual exec process. A writable root alone does not let
# apt switch to _apt or dpkg restore package ownership and metadata.
caps=$(sed -n "s/^CapEff:[[:space:]]*//p" /proc/self/status)
case "$caps" in
    ""|*[!0-9a-fA-F]*) echo "ERROR: Cannot read effective capabilities" >&2; exit 1 ;;
esac
# Linux capability bits: CHOWN, DAC_OVERRIDE, FOWNER, FSETID, SETGID, SETUID, SETFCAP.
expected=0
if [ "$1" = true ]; then expected=$((0x800000db)); fi
if [ "$((0x$caps))" -ne "$expected" ]; then
    echo "ERROR: Unexpected agent CapEff=$caps for AGENT_ALLOW_PACKAGE_INSTALL=$1. Run make recreate-agent." >&2
    exit 1
fi

mode=read-only
if probe=$(mktemp /.isolated-agent-doctor.XXXXXXXX 2>/dev/null); then
    rm -f "$probe"
    mode=writable
fi
case "$1:$mode" in
    true:writable|false:read-only) ;;
    *) echo "ERROR: root filesystem is $mode with AGENT_ALLOW_PACKAGE_INSTALL=$1. Run make recreate-agent." >&2; exit 1 ;;
esac

printf "Project root:     /workspace\n"
printf "Workspace:        writable\n"
printf "Root filesystem:  %s\n" "$mode"

if [ -f /workspace/AGENTS.md ]; then
    printf "Project AGENTS:   present\n"
else
    printf "Project AGENTS:   not present (optional)\n"
fi
if [ -d /workspace/.serena ]; then
    printf "Serena project:  initialized\n"
else
    printf "Serena project:  not initialized\n"
fi

bash /usr/local/bin/isolated-agent-tool-lsp-runtime check
printf "Runtime doctor:   OK\n"
' sh "${AGENT_ALLOW_PACKAGE_INSTALL-false}"
