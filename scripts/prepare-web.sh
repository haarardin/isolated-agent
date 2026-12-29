#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
if [[ "${AGENT_NETWORK_MODE:-squid}" == direct ]]; then
  echo "WARNING: direct mode permits host and LAN access without Squid." >&2
  exit 0
fi
umask 077
mkdir -p .state
# Validate both files before publishing. Diagnostics must never alter active state.
stage="$(mktemp -d .state/egress.XXXXXXXX)"
trap 'rm -rf "$stage"' EXIT
python3 scripts/render-blocklist.py --base config/blocked-cidrs.txt \
  --output "$stage/blocked-cidrs.txt" --extra "${BLOCK_CIDRS:-}"
python3 - "$stage" <<'PY'
import ipaddress, json, os, pathlib, sys
sys.path.insert(0, "scripts")
from squid_policy import rules
try:
    policy = rules(*(os.getenv(k, "") for k in ("SQUID_BLOCK", "SQUID_ALLOW", "BLOCK_CIDRS")))
except ValueError as exc:
    raise SystemExit(str(exc))
state = json.loads(pathlib.Path(".state/network.json").read_text())
project = os.environ.get("COMPOSE_PROJECT_NAME") or "isolated-agent-demo"
if state["project"] != project or state["name"] != (os.environ.get("AGENT_NETWORK_NAME") or project + "_isolated-dev"):
    raise SystemExit("Network state does not belong to this Compose project")
net = ipaddress.ip_network(state["subnet"], strict=True)
if net.version != 4:
    raise SystemExit("Resolved project network must be IPv4")
out = pathlib.Path(sys.argv[1]) / "squid.conf"
config = pathlib.Path("config/squid.conf").read_text().replace("@AGENT_SUBNET@", str(net))
if policy:
    default = "http_access deny blocked_dst\nhttp_access allow sandbox_clients"
    if config.count(default) != 1:
        raise SystemExit("Unexpected Squid policy template")
    config = config.replace(default, policy)
out.write_text(config)
out.chmod(0o644)
PY
if [[ "${1:-}" == --verify ]]; then
  bash scripts/check-squid-files.sh "${2:?missing Squid container}" "$stage" || {
    echo "ERROR: running Squid differs from requested policy. Run make up." >&2
    exit 1
  }
  exit 0
fi
for file in squid.conf blocked-cidrs.txt; do
  if ! cmp -s "$stage/$file" ".state/$file"; then
    mv -f "$stage/$file" ".state/$file"
  fi
done
echo "Filtered Squid configuration prepared."
