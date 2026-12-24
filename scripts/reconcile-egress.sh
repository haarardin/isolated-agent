#!/usr/bin/env bash
# Run after mount checks. Never reuse a dual-homed agent in offline or Squid mode.
set -Eeuo pipefail
mode="${1:-${AGENT_NETWORK_MODE:-squid}}"
agent="$(bash scripts/service-id.sh agent || true)"
if [[ -n "$agent" ]]; then
  networks="$(podman inspect "$agent" --format '{{json .NetworkSettings.Networks}}')"
  expected=("$AGENT_NETWORK_NAME")
  if [[ "$mode" == direct ]]; then expected+=("${COMPOSE_PROJECT_NAME}_outbound"); fi
  if ! python3 -c 'import json,sys; sys.exit(set(json.loads(sys.argv[1])) != set(sys.argv[2:]))' "$networks" "${expected[@]}"; then
    bash scripts/remove-service.sh agent
  fi
fi
if [[ "$mode" != squid ]]; then
  bash scripts/remove-service.sh squid
elif squid="$(bash scripts/service-id.sh squid)"; then
  # Atomic config replacement leaves old bind mounts pinned to their old inodes.
  if ! podman exec "$squid" cat /etc/squid/squid.conf /etc/squid/blocked-cidrs.txt |
       cmp -s - <(cat .state/squid.conf .state/blocked-cidrs.txt); then
    bash scripts/remove-service.sh squid
  fi
fi
