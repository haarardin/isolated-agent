#!/usr/bin/env bash
set -euo pipefail

: "${CODEX_HOME:=/root/.codex}"

# Only enabled coding runtimes have persistent state mounted. Avoid touching
# Codex's home or claiming a Codex volume in OpenCode-only deployments.
if grep -Fxq codex /opt/isolated-agent/agents-enabled.txt; then
  bash /usr/local/bin/isolated-agent-claim-state "${CODEX_HOME}" "${CODEX_PROJECT_KEY:-}" "${CODEX_BIND_EXISTING_STATE:-false}" codex
  mkdir -p "${CODEX_HOME}" /root/.cache

  # Refresh image-owned global instructions while keeping all user sessions.
  if [[ -f /opt/isolated-agent/AGENTS.md ]]; then
    install -m 0644 /opt/isolated-agent/AGENTS.md "${CODEX_HOME}/AGENTS.md"
  fi

  # A previous copy can leave the CLI executable but miss its helpers.
  runtime="$CODEX_HOME/packages/standalone"
  seed=/opt/isolated-agent/codex-standalone
  if [[ -x "$seed/current/bin/codex" ]] &&
     [[ ! -x "$runtime/current/bin/codex" ||
        ! -x "$runtime/current/bin/codex-code-mode-host" ||
        ! -x "$runtime/current/codex-path/rg" ||
        ! -f "$runtime/current/codex-package.json" ]]; then
    mkdir -p "$runtime"
    # Rootless containers cannot chown bind-mounted files to image UIDs.
    cp -a --no-preserve=ownership "$seed/." "$runtime/"
  fi
fi
mkdir -p /root/.cache

# Apply LSP executable bindings only after persistent state has been claimed
# and mounted. Fail the agent start if a declared dependency is unavailable.
# This never marks /workspace as a trusted Serena project.
bash /usr/local/bin/isolated-agent-tool-lsp-runtime apply

exec "$@"
