#!/usr/bin/env bash
set -Eeuo pipefail
# No raw Codex output stored in logs. Pair code is printed only to caller.
mode="$1"
case "$mode" in start|pair|status|stop|logs|doctor) ;; *) echo "Usage: remote-control.sh start|pair|status|stop|logs|doctor" >&2; exit 2;; esac
cd "$(dirname "$0")/.."
if [[ -z "$COMPOSE_PROJECT_NAME" ]]; then
  COMPOSE_PROJECT_NAME="$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env 2>/dev/null | tail -1)"
fi
export COMPOSE_PROJECT_NAME
id="$(bash scripts/service-id.sh agent)" || { echo "Agent not found; run make up first" >&2; exit 1; }
[[ "$(podman inspect "$id" --format '{{.State.Running}}')" == true ]] || { echo "Agent stopped" >&2; exit 1; }
umask 077
mkdir -p .state
events=.state/remote-events.log
event() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$1" >> "$events"; chmod 600 "$events"; }
running() {
  podman exec "$id" codex app-server daemon version 2>/dev/null |
    python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("status")=="running" else 1)'
}
secure_network() {
  if [[ "${AGENT_NETWORK_MODE:-squid}" == direct ]]; then
    bash scripts/check-direct.sh "$id"
    return $?
  fi
  local agent_net all squid_id
  all="$(podman inspect "$id" --format '{{json .NetworkSettings.Networks}}')"
  agent_net="$(python3 -c 'import json,sys; n=json.loads(sys.argv[1]); assert len(n)==1,"Codex agent must have one network"; print(next(iter(n)))' "$all")" || return 1
  if [[ "$agent_net" != "${AGENT_NETWORK_NAME:-${COMPOSE_PROJECT_NAME}_isolated-dev}" ]]; then
    echo "ERROR: agent attached to unexpected network $agent_net" >&2
    return 1
  fi
  if [[ "$(podman network inspect --format '{{.Internal}}' "$agent_net")" != true ]]; then
    echo "ERROR: agent network is NOT internal. Migrate old network with CONFIRM=YES make migrate-network." >&2
    return 1
  fi
  squid_id="$(bash scripts/service-id.sh squid || true)"
  if [[ -z "$squid_id" || "$(podman inspect "$squid_id" --format '{{.State.Running}}')" != true ]]; then
    echo "ERROR: filtered Squid is not running; Remote Control requires make up (not offline)." >&2
    return 1
  fi
  all="$(podman inspect "$squid_id" --format '{{json .NetworkSettings.Networks}}')"
  python3 -c 'import json,sys; n=json.loads(sys.argv[1]); assert len(n)==2,"Squid must use isolated and outbound networks"' "$all"
}
# Catch GUI-first default-folder failures before the Android user spends a turn.
documents_ready() {
  if podman exec "$id" sh -ec 'mkdir -p /root/Documents && test -w /root/Documents && test -w /workspace' >/dev/null 2>&1; then
    return 0
  fi
  echo "ERROR: Remote Control cannot write to /root/Documents or /workspace." >&2
  echo "Pull PR #6 and recreate only the agent (make recreate-agent), keeping named volumes." >&2
  return 1
}
case "$mode" in
 start)
   secure_network || exit 1
   documents_ready || exit 1
   if ! podman exec "$id" codex remote-control start --json >/dev/null 2>&1; then
     event start-failed
     echo "Remote start failed. Verify Codex login, version, managed install and proxy." >&2; exit 1
   fi
   if ! running; then
     event daemon-not-running
     echo "Start returned but managed app-server is not running." >&2; exit 1
   fi
   event started
   echo "Codex app-server daemon running. No remote TCP port is published."
   ;;
 pair)
   secure_network || exit 1
   running || { echo "Start Remote Control first: make remote-start" >&2; exit 1; }
   echo "Pairing code appears only here. Do NOT paste it in logs or CI."
   podman exec "$id" codex remote-control pair
   ;;
 status)
   if running; then echo "Managed Codex app-server: running"; else echo "Managed Codex app-server: not running"; exit 1; fi
   ;;
 stop)
   if ! podman exec "$id" codex remote-control stop --json >/dev/null 2>&1; then
     event stop-failed; echo "Remote stop failed." >&2; exit 1
   fi
   event stopped
   echo "Codex app-server stopped; persistent CODEX_HOME retained."
   ;;
 logs)
   if [[ -e "$events" ]]; then tail -n 80 "$events"; else echo "No lifecycle events"; fi
   echo "Raw Codex logs omitted (may contain tokens, code or pairing data)."
   ;;
 doctor)
   echo "Compose project: $COMPOSE_PROJECT_NAME"
   secure_network || exit 1
   documents_ready || exit 1
   echo "Remote Documents work folder: writable (same host project as /workspace)"
   podman exec "$id" sh -c 'codex --version; codex remote-control --help >/dev/null && echo "Remote Control CLI: available"; test -w "$CODEX_HOME" && echo "CODEX_HOME: writable"'
   if running; then echo "Managed daemon: running"; else echo "Managed daemon: stopped"; fi
   if [[ "${AGENT_NETWORK_MODE:-squid}" == direct ]]; then
     podman exec "$id" curl -sS --noproxy '*' --max-time 15 -o /dev/null https://chatgpt.com/
     echo "Direct HTTPS reachable"
     exit 0
   fi
   nets="$(podman inspect "$id" --format '{{json .NetworkSettings.Networks}}')"
   python3 -c 'import json,sys; n=json.loads(sys.argv[1]); assert len(n)==1,"agent must have one network"; print("Agent network: "+next(iter(n)))' "$nets"
   # HTTP status may be 403 for anonymous curl even when TLS/CONNECT works.
   # Inspect CONNECT outcome instead of treating an HTTP 403 as network failure.
   proxy="http://${COMPOSE_PROJECT_NAME}-egress:3128"
   if proxy_connect="$(podman exec "$id" curl -sS --connect-timeout 8 --max-time 15 --noproxy '' -x "$proxy" -o /dev/null -w '%{http_connect}' https://chatgpt.com/ 2>/dev/null)" && [[ "$proxy_connect" == 200 ]]; then
     echo "OpenAI HTTPS tunnel via Squid: reachable (CONNECT 200)"
   else
     echo "OpenAI HTTPS tunnel: failed (CONNECT status or TLS problem); check Squid/DNS/ACL"
     exit 1
   fi
   ;;
esac
