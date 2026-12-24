#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
if [[ "${AGENT_NETWORK_MODE:-squid}" == direct ]]; then
  echo "WARNING: direct mode permits host and LAN access without Squid." >&2
  exit 0
fi
umask 077
mkdir -p .state
python3 scripts/render-blocklist.py --base config/blocked-cidrs.txt \
  --output .state/blocked-cidrs.txt --extra "${BLOCK_CIDRS:-}"
python3 - <<'PY'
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
out = pathlib.Path(".state/squid.conf")
tmp = out.with_suffix(".tmp")
config = pathlib.Path("config/squid.conf").read_text().replace("@AGENT_SUBNET@", str(net))
if policy:
    default = "http_access deny blocked_dst\nhttp_access allow sandbox_clients"
    if config.count(default) != 1:
        raise SystemExit("Unexpected Squid policy template")
    config = config.replace(default, policy)
tmp.write_text(config)
tmp.chmod(0o644)
tmp.replace(out)
print("Filtered Squid configuration prepared.")
PY
