# Agent network isolation (rootless Podman)

For general agent setup see [README](../README.md#quick-start).
For the Codex-only Android Remote Control procedure, see
[REMOTE-START.md](REMOTE-START.md). Network isolation applies equally to
Codex-only, OpenCode-only and dual-agent containers. The network
migration below is **conditional**, not part of a fresh installation.

## Separate Compose and network identities

`COMPOSE_PROJECT_NAME` scopes a deployment's Compose containers and
named volumes; enabled Codex/OpenCode/Serena host bind state is also
keyed by this identity and canonical `PROJECT_DIR`.
**`AGENT_NETWORK_NAME` separately names its Podman bridge.**
Leave the latter unset for the previous default
`<COMPOSE_PROJECT_NAME>_isolated-dev`.

Two trusted projects can set **the same network name**:

```dotenv
# Checkout A
COMPOSE_PROJECT_NAME=codex-api
AGENT_NETWORK_NAME=team-development
AGENT_SUBNET=auto

# Checkout B
COMPOSE_PROJECT_NAME=codex-sip
AGENT_NETWORK_NAME=team-development
AGENT_SUBNET=auto
```

Both connect to `team-development`, while the Compose containers and
named volumes remain independent. Each checkout's ignored
`.state/network.json` records that same network name and CIDR.

The startup sequence:

1. `make preflight` and `make network-info` inspect existing networks
   without changing them.
2. `make network-ensure` searches by **AGENT_NETWORK_NAME**.
3. If present, it validates internal-only IPv4 bridge settings, CIDR and
   applicable provenance labels; an explicitly named shared network
   may carry the other project's legacy owner label.
4. If absent, it selects a free `/24` from `10.203.0.0/16` with
   `AGENT_SUBNET=auto` (or validates an explicit unused CIDR), creates
   the network and stores its CIDR locally.
5. `make up` / `make offline` call `make network-ensure`; the internal
   network is declared `external: true`, so Compose `down` preserves it.

```bash
make network-info
make network-ensure
make up
make network-check
podman network inspect team-development
```

**Security consequence:** a shared network is a shared *trust zone*,
not isolation between projects. Member containers can contact listening
services belonging to other projects. Squid's denylist protects
outbound traffic via Squid, not cross-project bridge traffic.
Service-name DNS aliases such as `postgres`, `redis`, and `squid`
may be ambiguous on the shared network. Agent traffic uses a unique
`<COMPOSE_PROJECT_NAME>-egress` alias; example database clients use
`<COMPOSE_PROJECT_NAME>-postgres` and
`<COMPOSE_PROJECT_NAME>-redis`. Trust all network members.

### Switching an existing project to a shared network

After updating `.env` with the new AGENT_NETWORK_NAME:

```bash
make network-info
make network-ensure
make up
make recreate-agent    # apply changed network and proxy environment
make network-check
make remote-start      # restart managed daemon after agent recreation
```

Optional Serena is deployed using the same `make recreate-agent`
as other embedded tools. Old external networks and named volumes are
not deleted when changing the name. `make migrate-network` is only for
migrating the former insecure project-named network, and is **not**
the way to switch to a shared network.

## Topology

```text
Coding agent (Codex and/or OpenCode; internal-only network, AGENT_SUBNET)
     |             |                 |
 /workspace     postgres          redis
     |
     +----> <project>-egress:3128 / Squid (internal + outbound)
                    |
                Internet
```

In the default squid mode only Squid is dual-homed. The host-provisioned network is `internal: true`
with the project's resolved `AGENT_SUBNET`; `compose.web.yaml` adds Squid
and outbound network. The internal network is prepared by a host script
and declared `external: true` in Compose, so the `internal` property
is checked in **Podman inspect**, not inferred from the external Compose stanza. The agent has one isolated network attachment
in squid and offline modes; `HTTP_PROXY` alone is NOT a security boundary.

```bash
make up              # selected mode, squid by default
make offline         # remove Squid; launch enabled internal Agent Tools
make up-example      # selected mode + postgres/redis
make offline-example # offline with postgres/redis and enabled sidecars
make network-check   # runtime checks; does NOT prove total isolation
```

Set `AGENT_NETWORK_MODE=squid` (default) or `direct` in .env. Finish active
turns before `make up`. It reconciles network attachments and refreshes changed
Squid bind mounts. Restart Remote Control after agent replacement.
`make start` resumes existing containers without applying configuration changes.

Direct attaches the agent to both the project and outbound networks, clears
proxy settings and removes Squid. Host, LAN and VPN destinations may be reachable.
Squid lists are ignored. No host firewall rules are installed.

In squid mode, leave both lists empty for config/blocked-cidrs.txt plus legacy
`BLOCK_CIDRS`. Custom lists replace that file's policy. Set only one list.

- `SQUID_BLOCK=192.168.88.0/24,10.9.9.0/24` permits other destinations.
- `SQUID_ALLOW=git.example.com,.example.org,10.9.9.15,fd00::/64` permits only
  those targets. Use network addresses for CIDRs. A leading dot includes
  subdomains. Domain rules match the requested name without reverse DNS.
  They do not authenticate the destination or pin its resolved address.

Manager, localhost, link-local and client subnet guards remain in force.
CONNECT permits arbitrary ports. Rules apply only to proxied requests.
With custom lists, network-check tests the invariant denials. Verify your
own allowed and denied targets separately. The examples below assume defaults.

`AGENT_SUBNET` defaults to `auto`, not a fixed CIDR. A new network gets
an unused `/24`; an existing same-named network keeps its original CIDR.
`scripts/network-preflight.py` checks overlaps and validates reuse.
Never silently attach to an older unrestricted same-name network.

Direct `scripts/compose.sh` calls now resolve `COMPOSE_PROJECT_NAME` and
`AGENT_NETWORK_NAME` from the active checkout's `.env` when not exported,
so they cannot silently fall back to the demo network. Use Make for normal
provisioning. The Squid template uses `pid_filename none` to prevent a
persistent `/run/squid.pid` (PID 1) from blocking `make stop` → `make start`.
An already-created Squid container with a stale bind-mounted config must
be recreated independently after rendering the new configuration.

Change and test configuration:

```bash
# .env examples:
AGENT_SUBNET=auto
BLOCK_CIDRS=192.0.2.10/32,203.0.113.0/24
make preflight
make up
make network-check
```

IPv6 creation on the isolated Podman network is explicitly disabled.
Squid ACL still includes forbidden IPv6 destinations from outbound DNS.
Check whether rootless Netavark, host gateways or DNS helpers offer
reachability outside expected networks: `internal: true` is not a
complete substitute for a hardened host firewall.

## Migration from unrestricted network

The old project used `internal: false`. A stale network created with
that configuration must be stopped/recreated, not reused. The migration
target now explicitly removes **only that same project's old
unrestricted network** after stopping its containers and checking that
nothing remains attached; it does not remove any unrelated network.
Regular Compose `down` will no longer delete the new external network. If preflight
reports the subnet is **available** and no old project network is
present, `migrate-network` is unnecessary: simply `make up`.
A collision involving somebody else's network must be resolved by
choosing a distinct AGENT_SUBNET, **not** running migration.

```bash
# Save active Codex/OpenCode sessions; back up enabled agent/tool state before migrating.
make preflight
# ONLY if it rejects the old network owned by this Compose project
# as internal:false, and only after saving active work:
CONFIRM=YES make migrate-network
make preflight
make network-check
```

`migrate-network` calls Compose `down` without `-v` so it preserves
codex-state, agent-cache, postgres-data, serena-state. If other
projects have attached to the agent network, the network may remain
busy; inspect before taking any manual action. Do not force-remove a
network carrying another project's containers. Makefile startup does
not change image tags; shared images remain reusable.

## Verification on Debian 13

```bash
make up
make ps
make doctor
make network-check
podman network ls
make network-info
podman network inspect "$AGENT_NETWORK_NAME"   # on host; or use make network-info
```

Check that the agent has **one** internal network only, that Squid
has two, that no agent TCP ports are host-published, and the proxy
blocks private destinations. Test from a real LAN listener bound to
your host's nonloopback LAN IP; test VPN gateway, host publicly-routed
IP, metadata and IPv6. Closed listener ports alone cannot prove
packet isolation.

For command line/manual checks within `make shell`:

```bash
# Explicitly bypass environment proxy; must fail
curl --noproxy '*' -v --connect-timeout 3 https://1.1.1.1/
# Must work via Squid:
curl -I --noproxy '' -x "$HTTP_PROXY" https://example.com/
# Must return 403 via Squid; do NOT allow NO_PROXY to bypass proxy:
curl -I --noproxy '' -x "$HTTP_PROXY" http://127.0.0.1/
curl -I --noproxy '' -x "$HTTP_PROXY" http://169.254.169.254/
# Native TCP to allowed peer DB remains possible:
getent hosts postgres redis
```

**Squid ACL testing pitfall:** `NO_PROXY` (and `no_proxy`) includes
`127.0.0.1`. Even with an explicit `-x "$HTTP_PROXY"`, curl may
**bypass the proxy** for that address, then report HTTP `000` because
nothing is listening on the container's loopback. This does not prove
Squid allowed or denied the request. Use `--noproxy ''` to force a proxy
test, and `--noproxy '*'` only when deliberately testing the absence
of a direct route. `make network-check` uses both forms accordingly.

`NO_PROXY` includes local and peer service names so native local
clients connect to peers directly (the Squid ACL only applies to
connections that traverse Squid). Arbitrary peers attached to the
internal network can reach each other; do not attach untrusted projects.
DNS rebinding, domain alias changes, proxy implementation details,
non-HTTP protocols, rootless host gateway routing and compromised
proxy remain residual risks. No host Docker/Podman socket, host
network mode or broad home mount is supplied. For hostile workloads,
augment this with host-enforced firewall testing.
