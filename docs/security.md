# Security considerations: Codex Remote Control

Rootless Podman remains the **primary** sandbox. The agent is container
root mapped to an unprivileged host user. Runtime image root filesystem
is read-only, Linux capabilities are all dropped, and `no-new-privileges`
is enabled. The agent mounts the approved PROJECT_DIR and the
`agent-cache` named volume. **Codex state** (`/root/.codex`) is mounted
only if Codex is enabled, using a project-scoped bind directory by
default or an explicitly selected legacy named volume. **OpenCode state**
(`/root/.isolated-opencode`) is mounted only if OpenCode is enabled,
from its own project-scoped directory. Its provider config is a
separate **read-only** mount from this checkout's ignored
`config/opencode.jsonc`. Optional Serena global state is bind-mounted
from its own project-scoped directory by default.
Agent Tools may declare additional reviewed state mounts.
An image-baked symlink maps
`/root/Documents` to the existing `/workspace` host bind for projectless
Codex Remote Control sessions. No additional host directory is mounted.
No host root, socket, SSH keys, privileged mode, host network or inbound
public control port is exposed.

The existing Codex settings `approval_policy = "never"` and
`sandbox_mode = "danger-full-access"` are deliberately unchanged.
**Remote Control grants the paired device authority to request filesystem
changes and command execution inside the agent**. Do not pair a device
you do not trust; keep only a disposable/appropriate source tree
in PROJECT_DIR. Remote access to the same account is a powerful
capability despite rootless Podman, and can delete workspace files.

New Android Remote threads without an explicitly selected project can
use `/root/Documents/Codex`. The image maps `/root/Documents` to
`/workspace` with a fixed symlink (not a second host bind mount).
These generated folders are therefore accessible inside the same
approved host `PROJECT_DIR`. Because remote users already have code
execution authority within the writable workspace, use a disposable
directory for untrusted experiments. The root remains read-only.

When Codex is enabled, the persisted `/root/.codex` state contains
sensitive auth tokens,
session history, daemon settings and pairing/enrollment state. Its
default host bind directory survives normal `down`/recreation and
`make reset-state`; this command **does** remove applicable labeled
named volumes. Neither storage option replaces encrypted backups. Protect rootless host storage,
backups, environment variables and Git working directories.

`make remote-pair` prints a short-lived credential ONLY to the invoking
terminal. Do not redirect that output to persistent logs or CI.
`remote-start`/`remote-stop` suppress raw Codex output; recorded
`.state/remote-events.log` contains only lifecycle events, protected
by mode 0600 and excluded from Git. `remote-logs` intentionally does not
tail Codex's real logs, which may include code, file paths and tokens.

Network: see [network-isolation.md](network-isolation.md). Direct mode allows host, LAN and VPN access.
The default mode uses Squid with destination ACLs; CIDR blocking via
an application-level proxy is not a formal firewall proof.
Validate host/VPN/IPv6/DNS and custom SQUID_BLOCK or SQUID_ALLOW on Debian.

Remote session state and ordinary ChatGPT chat history are not
necessarily synchronized. Mobile pairing availability is version-
and workspace-dependent; see [remote-control.md](remote-control.md).

Maintain separate Compose project names and persistent volumes.
Prefer independent networks; share a named bridge only between trusted
projects with explicit AGENT_NETWORK_NAME. Never bind other projects'
Codex auth volumes or PostgreSQL data directories into active containers.

## Shared internal networks

A network selected by `AGENT_NETWORK_NAME` can be used by multiple
independent Compose projects. Their Codex credentials, named volumes and
container names remain separate because they use distinct
`COMPOSE_PROJECT_NAME` values. However, all containers on the shared
bridge may contact one another's network services: this is **not**
tenant isolation, and Squid's CIDR restrictions are not a firewall
between these projects. Trust every project joining the network.
Use project-qualified DNS aliases for proxy and database endpoints.

## Codex native memory and state volumes

The full CODEX_HOME, including native memory SQLite files, is bound
to a project-specific host directory under
`isolated-agent/volumes/codex/<project-key>` by default. The
`CODEX_STATE_VOLUME` variable selects its base directory, and the
directory is created before container startup. The project key is
derived from Compose identity plus canonical host PROJECT_DIR. An in-volume identity marker refuses cross-project
reuse even if a caller explicitly chooses the same volume name.
A populated legacy volume without the marker requires deliberate
one-time CODEX_BIND_EXISTING_STATE=true.

Additional tool state is mounted only when declared through
`[agent_tools.state]` in the active manifest. Each enabled coding
runtime declares state separately through `[agents.state]`. Serena (if enabled)
may persist its global state in `./volumes/serena/<project-key>`;
project-specific memories remain in `PROJECT_DIR/.serena/memories/`.
Host bind state directories survive container deletion and are excluded
from Git. Existing Codex named volumes are supported when explicitly
selected and verified; only `CODEX_CREATE_NAMED_VOLUME=true` can opt
into creating a missing Codex named volume. Old named **Serena** volumes
are not automatically reused: migrate their contents manually
before changing the runtime.
This is different from opt-in claiming a populated legacy volume.
Declarative Agent Tool state cannot shadow protected mounts
(`/root/.codex`, `/workspace`, `/root/.cache`, `/tmp`, `/run`)
or another enabled tool's state mount. Disabled managed Sidecars are
reconciled within their Compose project without removing persistent state.
Never share one CODEX_HOME among concurrently running agents
(SQLite and credential isolation). OpenCode's own state can contain
equally sensitive provider tokens and sessions. Back up state only
after the relevant agent processes have stopped.

`make stop` and `make start` are **existing-container lifecycle**
operations: they use the configured Compose project/service labels,
not workspace or agent-state mount verification. `make start` also
checks the saved container IDs/labels. For changed workspaces, agent
selection, mounts or images, use the provisioning path
(`make build` / `make recreate-agent` / `make up`) with its mount
checks instead of relying on `make start`. Do not reuse
`COMPOSE_PROJECT_NAME` across unrelated deployments.
