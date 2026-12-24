#!/usr/bin/env bash
set -Eeuo pipefail
agent="$1"
internal="${AGENT_NETWORK_NAME:-${COMPOSE_PROJECT_NAME}_isolated-dev}"
outbound="${COMPOSE_PROJECT_NAME}_outbound"
nets="$(podman inspect "$agent" --format '{{json .NetworkSettings.Networks}}')"
python3 -c 'import json,sys
if set(json.loads(sys.argv[1])) != set(sys.argv[2:]):
    sys.exit("Unexpected direct networks. Run make up.")' "$nets" "$internal" "$outbound"
[[ "$(podman network inspect -f '{{.Internal}}' "$internal")" == true ]]
[[ "$(podman network inspect -f '{{.Internal}}' "$outbound")" == false ]]
if bash scripts/service-id.sh squid >/dev/null; then
  echo "Unexpected Squid in direct mode" >&2
  exit 1
fi
podman exec "$agent" sh -ec 'if env | grep -Ei "^(https?|ftp|all)_proxy=.+" >/dev/null; then exit 1; fi'
