# isolated-agent

Reusable rootless-Podman development sandbox for local AI coding agents such as OpenAI Codex CLI.

The goal is to give an agent enough freedom to edit code, use project services, and run unit/integration tests while exposing only the project workspace and explicitly declared Compose resources.

## Architecture

```text
Host Linux
│
├── rootless Podman + pinned podman-compose wrapper
│
├── project source directory
│      │
│      └──── bind mount ───────────────┐
│                                      │
└── isolated Compose network           │
       │                               │
       ├── agent                       │
       │    ├── Codex / OpenCode CLI (when enabled) │
       │    ├── Optional SDKs         │
       │    ├── project dependencies   │
       │    ├── /workspace  ◄──────────┘
       │    │    ├── AGENTS.md              project instructions
       │    │    ├── .codex/config.toml     project Codex config
       │    │    └── .serena/               project Serena state
       │    ├── /root/.codex  volume        Codex state (if enabled)
       │    ├── /root/.isolated-opencode   OpenCode state (if enabled)
│    ├── /root/.serena volume        Serena global state (optional)
       │    └── /root/.cache  volume        build/tool cache
       │
       ├── postgres      optional
       ├── redis         optional
       └── other project services

Filtered Web mode: agent -> Squid on internal network -> separate outbound network -> public Internet.
Offline mode: internal network only; Squid absent.
```

The agent does **not** receive the host Podman/Docker socket. Service orchestration stays outside the agent sandbox.

## Image layers

The normal build uses **three image layers**:

1. `base` — neutral Debian 13 with common utilities; no coding agent, Node.js, npm, Go SDK or Serena.
2. `dependencies` — only enabled `[[agents]]` (Codex and/or OpenCode), optional SDKs, and `[[agent_tools]]` (MCP/LSP).
3. `project` — runtime defaults, generated MCP configurations and common tools.

The older `images/codex/Containerfile` and `make build-codex` are
retained for legacy/manual workflows, **not** required by `make build`.

Serena is **not** an intrinsic image layer or Compose service. To install it,
enable `[[agent_tools]]` in `dependencies/dependencies.toml`.

## Configurable coding agents

Codex and [OpenCode V2](docs/opencode.md) are **independent, optional**
runtimes, installed through `[[agents]]` entries in
`dependencies/dependencies.toml`. By default Codex is enabled and
OpenCode is disabled to preserve existing setups.

The default entrypoint is `make agent`, which uses
`AGENT_RUNTIME=codex` or `AGENT_RUNTIME=opencode` from `.env`.
To choose a different installed agent **for one invocation**, run
`make agent codex` or `make agent opencode` (without editing `.env`).
The positional runtime takes precedence over `.env` and a Make variable
override. GNU Make treats the runtime name as a second goal; the Makefile
validates it against `config/agent-runtimes.json` and consumes that
goal without launching the agent twice. Future registered runtimes work
with the same `make agent <runtime>` syntax. Only one optional runtime
goal is accepted, and `agent` must be the first goal.

Selection **does not install or enable a runtime**: the chosen agent
must also have `enabled = true` under `[[agents]]`. Changing installed
agents requires image rebuild and container recreation. Unknown/disabled
agents fail before Compose is launched. Switching between agents that
are already installed requires neither a rebuild nor recreation.

OpenCode is installed using the official standalone **shell installer**, which
selects the latest available upstream release at installation time — **no
version pin and no Node.js or npm** solely for OpenCode. Existing Podman
build layers may be reused; see the [runtime guide](docs/opencode.md) for
refreshing an installed version.
Node.js/npm remain optional dependencies for projects or MCP tools.

OpenCode provider/model settings live in the `isolated-agent` checkout,
**not in `PROJECT_DIR`**. Copy
`config/opencode.example.jsonc` to ignored `config/opencode.jsonc`.
The config is mounted read-only; enter your ProxyAPI key using `/connect`
and keep credentials in the per-project state volume.

For full steps use [OpenCode + ProxyAPI smoke test](docs/opencode-smoke-test.md)
and [Go + OpenCode + Serena example](dependencies/examples/go-opencode-serena.toml).

## Persistent Codex and optional Agent Tool state

When Codex is enabled, its home — including authentication, SQLite
memories and session history — is bind-mounted from the gitignored
`./volumes/codex/<project-key>` directory. `make up`, `make offline`
and `make recreate-agent` prepare this state. A per-project identity
marker prevents accidental cross-project state reuse. When Codex is
disabled, its persistent state is not mounted; enabled OpenCode uses its
own `./volumes/opencode/<project-key>` directory.

Additional tools opt into persistence through `[agent_tools.state]`,
which mounts a separate `./volumes/.../<project-key>` directory into
the appropriate container. No tool state directories are provisioned
when tools are disabled or absent.

For example, optional Serena uses
`base = "./volumes/serena"` and `target = "/root/.serena"`
in its TOML configuration. Serena's project memories remain under
`PROJECT_DIR/.serena/memories/` in the workspace bind mount.
Unlike Codex, Serena's old `SERENA_STATE_VOLUME` .env setting is no
longer supported; use the [migration guide](docs/serena.md) for
preserving existing named-volume state.

```dotenv
CODEX_STATE_VOLUME=./volumes/codex
CODEX_FEATURE_MEMORIES=true
```

`make memory-info` displays the resolved Codex state path. A bare
Codex state volume name remains supported for migration if that named
volume exists. Intentional creation of a new Codex named volume
requires `CODEX_CREATE_NAMED_VOLUME=true` for the first startup.
Neither standard container recreation nor Compose down deletes the
default bind state. Back it up separately.

## Universal toolchains and Agent Tools

Go is no longer required by the Base image or runtime doctor. SDKs,
Debian packages, local `.deb` / archives, installer scripts and arbitrary
trusted commands are configured in `dependencies/dependencies.toml`.
MCP and CLI tools share one generic `[[agent_tools]]` manifest with
`embedded`, `sidecar`, and `external` placements.

```bash
make deps-validate
make deps-plan       # preview generated image and MCP definitions
make build           # build Base, enabled agents/Dependencies, Project
make up              # agent + filtered Squid + enabled sidecars
make doctor
```

Change to TOML requires an explicit `make build-project` (or `make build`)
before restarting the agent. The Makefile maintains separate
project-scoped Project image tags so MCP endpoint configuration from one
checkout does not contaminate another checkout on the same host.
Legacy named images set explicitly in `.env` remain an operator choice.

Project tasks such as `make test`, `make race`, and `make integration`
now follow `[project]` recipes instead of assuming Go is installed.
See [Dependencies/Agent Tools design, examples and security](docs/dependencies.md).

## Project context root

`/workspace` is the canonical project root inside the agent.

Project-specific context should live with the mounted target project:

```text
/workspace/AGENTS.md
/workspace/.codex/config.toml
/workspace/.serena/
```

Use these paths for repository-specific instructions, Codex overrides and
Serena project state. Codex loads repository `AGENTS.md` files from the
project tree and loads project `.codex/config.toml` for trusted projects.

The `/root` paths serve a different purpose:

```text
/root/.codex   Codex authentication, sessions, history and user/runtime state
/root/.serena  Serena global settings/logs
/root/.cache   Go and tool caches
```

Do not use `/root/.codex/AGENTS.md` or `/root/.serena` as the primary source
of project-specific context. The image may provide a small generic global
policy under `/root/.codex/AGENTS.md`, but repository-specific instructions
belong in `/workspace/AGENTS.md` and take precedence at the project scope.

For local-only project context that should not be committed, prefer the target
repository's `.git/info/exclude`:

```text
AGENTS.md
.codex/
.serena/
```

This keeps the files available to Codex and Serena without changing the shared
repository `.gitignore`.

## Why root inside the container

The host runtime is required to be **rootless Podman**.

The final container itself runs as container root. In rootless Podman that identity is mapped into the host user's user namespace; it is not host root. This removes unnecessary UID/GID plumbing and lets the agent edit the bind-mounted workspace naturally.

We still keep the outer controls:

- rootless Podman;
- read-only container root filesystem at runtime;
- all Linux capabilities dropped;
- `no-new-privileges`;
- no host runtime socket;
- no host `$HOME`, `.ssh`, or arbitrary filesystem mounts.

## Requirements

- Linux
- rootless Podman
- `podman-compose` available as the Compose provider

`podman compose` is itself only a provider wrapper and prefers `docker-compose` when both providers are installed. This project therefore does not rely on provider auto-selection: all project commands go through `scripts/compose.sh`, which invokes `podman-compose` directly. This avoids requiring a Podman API service socket for ordinary local orchestration.
For direct `scripts/compose.sh` invocations the wrapper resolves `COMPOSE_PROJECT_NAME`
and `AGENT_NETWORK_NAME` from this checkout's `.env`, unless explicitly set in
its environment. For full container provisioning use Make, which additionally
computes project-specific paths, volumes and image identities.

## Quick start

For **Android Remote Control**, follow the complete
[Remote Control launch guide](docs/REMOTE-START.md) rather than
only the generic CLI instructions below.

Copy the environment file:

```bash
cp .env.example .env
```

Set `PROJECT_DIR` in `.env` to the source directory the agent may access.

Build the generic agent (Base + enabled agents/Dependencies + Project):

```bash
make deps-validate
make deps-plan
make build
```

On an existing host, `make ensure-project-image` can reuse current tags
and build only missing layers. It does **not** detect changed dependencies
or configuration: use `make build-project` to apply those changes.
`make ensure-images` is an alias for ensuring the Project image
(and its Base prerequisite); it never builds Serena unless
Serena is explicitly enabled as an Agent Tool and the dependencies
are deliberately rebuilt.

Start the agent with **filtered web egress** (internal network + Squid):

```bash
make up
```

Use `make offline` for a network-isolated agent **without Internet**.
Existing contexts with the old `internal: false` Podman network must migrate
explicitly; see [network isolation](docs/network-isolation.md).

If Codex is enabled, authenticate it once:

```bash
make login
```

Start the selected agent (Codex by default):

```bash
make agent                  # follows AGENT_RUNTIME in .env
make agent codex            # one-shot Codex override
make agent opencode         # one-shot OpenCode override
```

To use OpenCode instead, set `enabled = true` in its `[[agents]]` entry,
set `AGENT_RUNTIME=opencode` in `.env`, and create the ignored local
`config/opencode.jsonc`. Run `make build`, then `make recreate-agent`
(and `make up`) on an existing deployment before `make agent`. Do not
register OpenCode under `[[agent_tools]]`; that section is for Serena and
other MCP/supporting tools. `make codex` and `make opencode` remain
available for direct launch only when the respective runtime is enabled.

Open a regular shell:

```bash
make shell
```

Stop the **existing containers without removing or recreating them**:

```bash
make stop
# Later, resume exactly the containers that were running:
make start
```

For first-time creation or after image/Compose changes, use `make up`
(or `make up-example` for PostgreSQL + Redis). Use `make down` only
when you explicitly want the Compose containers removed. Volumes are
preserved by normal `down`, but the container IDs and writable layers
are not.

## Independent network name and shared networks

Two independent Compose projects can intentionally join **one existing
internal Podman network** without sharing their Codex sessions or named volumes:

```dotenv
# Project A
COMPOSE_PROJECT_NAME=codex-api
AGENT_NETWORK_NAME=ai-development
AGENT_SUBNET=auto

# Project B (separate checkout and .env)
COMPOSE_PROJECT_NAME=codex-sip
AGENT_NETWORK_NAME=ai-development
AGENT_SUBNET=auto
```

`COMPOSE_PROJECT_NAME` scopes containers, sessions, cache and DB
volumes. **`AGENT_NETWORK_NAME` selects the network independently.**
If omitted, the previous default remains:
`<COMPOSE_PROJECT_NAME>_isolated-dev`.

`make network-info` checks the configured network, and
`make network-ensure` creates it if missing or validates and reuses
a same-named internal network. `make up` invokes that automatically.
Compose `down` does not delete the external internal network.

Each project's Squid receives a unique DNS alias such as
`codex-api-egress` or `codex-sip-egress`. A **shared network grants
reachability between its member containers** and is suitable only
for mutually trusted projects.

See [network identity and sharing](docs/network-isolation.md).

## One server agent for multiple trusted repositories

Use one dedicated parent directory with a separate Git checkout in each
subdirectory. Keep the isolated-agent checkout outside that directory.
For example, set these values in the server's `.env`:

```dotenv
PROJECT_DIR=/srv/agent/projects
AGENT_GIT_CREDENTIALS=true
```

Changing the parent path or Compose project name selects a new state key.
Expect a fresh Codex login when changing keys. All children share one
Codex history, memory and trust boundary. **Any process in the agent can
read every mounted token and modify every checkout.** Use narrowly scoped
repository tokens and separate agents for projects with different trust
requirements. The mount only prevents writes through the agent.

From the isolated-agent checkout, run on the host with Git installed:

```bash
make git-credential   # repeat for each private repository
```

Enter the exact clone URL (for example
`https://github.com/haarardin/isolated-agent.git`), Git username and token
at the prompts. The token prompt disables echo. Use matching HTTPS remotes,
including the same path case and `.git` suffix. Git selects credentials
by host and path. SSH keys and host Git configuration stay outside the agent.
Keep the same username when rotating a token. To change accounts, first
run `make git-credential-remove` for the URL. This deletes the local entry
only. Revoke compromised tokens at the provider.

The optional directory `./volumes/git/<project-key>/` contains a Git config
and **plaintext** credentials (directory mode 0700, files 0600). It is
excluded from Git and image build contexts. Only the agent receives it at
`/root/.config/git` read-only. Protect server backups accordingly.
`make memory-info` shows the key. Token changes take effect on the next
Git lookup. After enabling or disabling the mount, finish active tasks and
run `make recreate-agent` then `make up` for an existing deployment.
`make start` reuses the previous mounts. Disabling the feature leaves
the host files intact.

For a new deployment, follow the build and Remote Control steps below.
Use `make shell` to clone into `/workspace` or ask Codex to do it from
Android. Name the directory in each task, for example
`Use /workspace/api and /workspace/web. Check the API change in both.`
Use `git -C /workspace/api status` for a specific checkout. Set commit
author information locally per checkout as needed. Avoid concurrent edits
to the same checkout from the terminal and phone.

### Serena across checkouts

With the embedded Serena 1.7 example enabled, set
`SERENA_MULTI_PROJECT=true` before building the Project image. After
rebuilding and recreating the agent, list checkouts with `make projects`
and launch a client with `make agent PROJECT=api`. From Android, name
the checkout and ask Codex to activate its absolute path through Serena.
The optional knowledge volume is independent of this setting.

See [switching repositories](docs/serena.md#switch-between-repositories-in-one-container)
for the LSP probe, session lifetime and migration from a custom memory path.

## Optional project knowledge

Set `AGENT_KNOWLEDGE=true` in the host checkout's `.env`. This works
independently of Git credentials and Serena. For an existing installation,
finish active sessions and run the following once to install the new CLI
and apply the mount:

```bash
make build-project
make recreate-agent
make up
```

For a new installation use the usual build and startup steps. With the
agent running, initialize each checkout from the host:

```bash
make knowledge-init PROJECT=api
make knowledge-status PROJECT=api
```

From Android ask Codex to run `knowledge init api` or `knowledge status api`
inside the agent. The same commands work in `make shell`. For a single
Git checkout directly at `/workspace`, omit the project argument in both
interfaces. Otherwise use a direct child directory starting with a letter
or digit and containing only ASCII letters, digits, dots, underscores or
hyphens. The checkout needs at least one commit.

The host directory `./volumes/knowledge/<project-key>/` is mounted read-write
only in the agent at `/knowledge`. Each checkout gets its own directory
(`api/` in this example, `_root/` for a single checkout). All processes
inside this agent can access all notes. Keep secrets out of them. Use
stable checkout names because replacing a directory reuses its notes.

- `INDEX.md` links to the inventory and provides space for topic links.
- `architecture/inventory.md` lists guides, build files, possible entry
  points and test locations inferred from committed paths.
- `manifest.json` holds the snapshot commit and machine-readable inventory.
- `features/`, `integrations/`, `decisions/`, `troubleshooting/` and
  `testing/` are ready for project-specific notes.

Initialization uses Git filenames only, without a model call, source text
or remote URLs. It skips common dependency/build directories and paths with
unsupported characters in the listings. It never rewrites existing notes.
Disabling the mount and recreating the agent retains host data.

### Generate technical documentation on demand

With Codex enabled and signed in, rebuild the Project image and recreate
the agent once as described above. For a fresh checkout with at least one
commit and no tracked modifications, run **one** of these alternatives.

- On the host run `make knowledge-generate PROJECT=api`. It initializes the
  inventory if needed and calls `codex exec` inside the agent. This consumes
  model usage and uses the configured Codex permissions. Only run it for
  trusted repositories.
- In an existing Codex conversation, including Android Remote Control,
  send `$knowledge-init api` as a message. For a repository directly at
  /workspace send `$knowledge-init .` or omit PROJECT from the host command.
  If the mobile client has no skill picker, ask Codex to follow
  `/etc/codex/skills/knowledge-init/SKILL.md` for the named checkout.

The [manual skill](skills/knowledge-init/SKILL.md) traces entry points,
behavior, invariants, dependencies and tests. It uses Serena when available
and targeted Git queries otherwise. It records gaps and links each topic
to committed paths. Large projects get a first pass over core flows, with
up to 32 topics. The agent should avoid secrets. The publisher checks
common credential patterns and file paths, but cannot detect every secret
or verify the model's conclusions. Review generated content before sharing.

For `api`, search `/knowledge/api/generated/INDEX.md` for matching tags.
The sibling manifest records the commit, symbols and source paths per topic.
The publisher validates one batch and installs it together under generated/.
Your original INDEX.md, inventory, and hand-written pages are preserved.
Repeating generation leaves the existing snapshot intact. A failed initial
publication can be retried. Avoid starting simultaneous runs for one checkout.

`make knowledge-status PROJECT=api` reports inventory and documentation
separately. A changed HEAD reports `outdated`. Status ignores uncommitted
edits. Generation rejects tracked changes and only accepts committed source
references.

### Refresh only affected documentation

After the first generation, commit the changes you want documented. Use
the following commands in the isolated-agent checkout on the host.

```bash
make knowledge-plan PROJECT=api
make knowledge-update PROJECT=api
make knowledge-status PROJECT=api
```

The plan is optional and local. Inside the agent use `knowledge plan api`.
For Android, send `$knowledge-update api` to Codex for an explicit update
in the current conversation. For a single repository at /workspace use
`$knowledge-update .` or omit PROJECT from the host commands.

The plan compares the last documentation commit with HEAD. It matches
both paths of Git renames against each topic's sources and reports deleted,
new and unmapped paths. Shared symbols suggest other topics to check.
Staged and unstaged changes appear separately and block publication.
Untracked files are listed but excluded. Missing or unrelated Git history
stops the update. Restore the required history before retrying.

If the commit is already current the host update exits immediately. If the
commits have identical trees it advances the snapshot locally. Otherwise
it starts Codex once using the [update skill](skills/knowledge-update/SKILL.md).
Codex checks callers and dependencies with Serena when available, looking
at the base revision for removed symbols. It submits only replacements,
additions, obsolete IDs and reasons for unchanged affected pages. Review
the result for indirect effects that may have escaped the analysis.

The publisher checks the commit pair, topic schema and all resulting
source paths. An outdated patch or missing source cannot advance the
snapshot. Unchanged articles retain their content and modification times.
The generated index, manifest and updated file inventory move together
using Linux atomic directory exchange. This requires a filesystem supporting
`renameat2(RENAME_EXCHANGE)`. On failure the prior snapshot stays in place.

Keep manual notes outside `generated/`. The initial inventory in the project
root remains a record of initial setup. After a refresh, the current inventory
is under `generated/inventory/` and is used by status. No scheduled refresh
runs. After upgrading from a previous image, rebuild the Project image and
recreate the agent once to install the new commands and skill.

### Audit documentation and keep a project journal

With knowledge enabled, rebuild and recreate the agent once after upgrading
(`make build-project && make recreate-agent`). Initialize the selected
checkout with `make knowledge-init PROJECT=api` if needed.

| Host command | In the agent | Result |
| --- | --- | --- |
| `make knowledge-audit PROJECT=api` | `knowledge audit api` | Local JSON report without a model call |
| `make knowledge-journal PROJECT=api` | `knowledge journal api` | Current records with paths to earlier revisions |
| `make knowledge-record PROJECT=api` | `knowledge record api` | Append one JSON object from standard input |

From the phone, ask Codex to run `$knowledge-audit api retry` for a focused
read-only comparison with code and callers using Serena when available.
The local audit flags changed or missing sources, stale snapshots, invalid
manual links, inconsistent generated pages and possible title overlaps.
Review the JSON findings even on success. Unsafe or incomplete snapshots
can stop the command with an error. A clean structural audit does not prove
that prose agrees with the code.

Use `$knowledge-record api` followed by a request such as "Save task retry
as blocked, waiting for QA" or "Record the accepted retry policy and why".
The agent can also record a failed experiment or a verified fix. For a
single checkout use dot in the chat and JSON, and omit PROJECT on the host.

```bash
make knowledge-record PROJECT=api <<'JSON'
{"project":"api","kind":"task","id":"retry","revision":1,"state":"blocked","title":"Retry handling","tags":["retry","повторы"],"body":"Backoff implemented. Waiting for QA before enabling retries."}
JSON
make knowledge-journal PROJECT=api
make knowledge-context PROJECT=api QUERY=retry
```

| Kind | States | Directory in the project's notes |
| --- | --- | --- |
| decision | accepted, superseded | decisions/ |
| troubleshooting | failed, resolved | troubleshooting/ |
| task | active, blocked, completed | tasks/active/, tasks/blocked/, tasks/completed/ |

Each (kind, id) has its own sequence. Submit the full current description
and the next revision number to change state. Concurrent writes for the same
revision cannot both succeed. Reserve `slug.000001.md` style names in these
folders for the journal. Keep the files in place. Each records UTC time, HEAD
and tracked working tree status. They may describe unfinished work.
The latest revision alone participates in search via its title, state, ID
and tags. Use journal history paths for older entries. Journal writes need
hard-link support. They never update the generated documentation snapshot.
No automatic recording runs. Never include secrets in the body or metadata.

### Look up context for one task

Set `AGENT_KNOWLEDGE=true` before `make build-project`, then recreate the
agent. The Project build installs Python 3 for lookup if missing. The
search runs locally with the standard library and needs no model or network.

```bash
make knowledge-search PROJECT=api QUERY="watchdog timeout"
make knowledge-context PROJECT=api QUERY="HandleFeedTimeout" LIMIT=2 CHARS=2400
```

Inside the agent (including commands requested via Remote Control):

```bash
knowledge search api "таймаут watchdog"
knowledge context api "HandleFeedTimeout" --limit 2 --chars 2400
knowledge context . "startup"   # single checkout at /workspace
```

Search returns ranked paths, titles and brief source or symbol hints.
It uses the generated manifest and Markdown bullets in the project's
handwritten INDEX.md. Add manual pages with a direct link like this:

```markdown
- [Feed timeout](features/feed-timeout.md) — watchdog, таймаут
```

Use a lowercase slug under architecture, features, testing, integrations,
decisions or troubleshooting. Keep manual pages and INDEX.md under 256 KiB.
Only link trusted, non-secret notes. Never store credentials here.

Ranking favors coverage of distinct query terms, exact matches and symbols,
followed by titles, slugs, tags and source paths. Queries are literal keywords
with Unicode case folding and camel-case splitting. Body text is not indexed.
Context reads only the top pages tied for best term coverage and extracts
relevant paragraphs. The default is three results and 3,200 Unicode characters
total, including warnings. Limits are 1–10 results and 256–12,000 characters.
These are character budgets, not token counts.

A different HEAD or tracked edits trigger warnings. A generated snapshot
whose commit is missing from this checkout blocks lookup. Check the
checkout identity or shallow history before using its notes. Search never
refreshes documentation or changes projects. Verify retrieved facts with
Serena and current tests. Custom AGENTS templates should include the
lookup instructions from templates/AGENTS.global.md.

## Start Codex Remote Control from Android

For a complete step-by-step setup, **start here**:
**[REMOTE-START.md — first install, existing agent upgrade, Android pairing,
validation and troubleshooting](docs/REMOTE-START.md)**.

The quick operational sequence, **after the correct images are built and
the agent is initialized**, is:

```bash
make up                # agent + Squid; online filtered-egress mode
make login             # only if not already signed in to Codex
make remote-start      # detached managed Codex daemon
make remote-status
make remote-doctor
make remote-pair       # only when pairing a new Android device
```

**Do not skip the image build and recreation steps in the linked guide**
when updating an older container. Remote Android tasks may initialize
`/root/Documents`, which the updated **project image** maps to
`/workspace` using an image-baked symlink. Applying this requires
`make build-project && make recreate-agent` (or rebuilding and starting
the Serena image). No host port needs to be opened; rootless Podman isolation
and the selected persistent Codex/Serena bind directories (or
explicit legacy named volumes) are retained.

The Android host/pairing flow has been observed on an actual device,
but successful execution of a whole remote turn must still be verified
on the Debian host. The official manual-code flow remains experimental
and may differ across Android versions.

Detailed background:
[Remote Control implementation](docs/remote-control.md) ·
[network isolation](docs/network-isolation.md) ·
[security model](docs/security.md).

## Recommended multi-project workflow

A practical setup is **one clone of `isolated-agent` per target project
context**. Each clone owns its Compose configuration and runtime state, while
the heavy Podman images are shared by the same rootless host user.

Example:

```text
~/agents/project-a/isolated-agent
  .env:
    COMPOSE_PROJECT_NAME=isolated-agent-project-a
    PROJECT_DIR=/home/user/projects/project-a

~/agents/project-b/isolated-agent
  .env:
    COMPOSE_PROJECT_NAME=isolated-agent-project-b
    PROJECT_DIR=/home/user/projects/project-b
```

The reusable host-level images share these default tags:

```text
localhost/isolated-agent-base:dev
localhost/isolated-agent-dependencies:dev
# Legacy/manual only: localhost/isolated-agent-codex:dev
```

The **Project** image is project-scoped by default, keyed by the
canonical `PROJECT_DIR` and `COMPOSE_PROJECT_NAME`:

```text
localhost/isolated-agent-project-<project-key>:dev
```

The Dependencies image tag remains host-global. Running
`make build-project` regenerates its recipe, builds Dependencies,
and builds the project-scoped Project image with current MCP settings.
Explicit image-tag overrides in older `.env` files bypass the
project-scoped defaults and must be reviewed before reuse.

### Bootstrap a new project context

Copy `.env.example` to `.env` and assign a distinct `COMPOSE_PROJECT_NAME`
and an absolute `PROJECT_DIR` for the target source directory:

```bash
make deps-validate
make deps-plan
make build              # on a fresh host: Base, enabled agents/Dependencies, Project
make up
make ps
```

On a host where Base already exists, run `make build-project`
instead of `make build`. `make ensure-project-image` reuses existing
image tags and builds only missing layers; it does not detect changed
dependencies, build arguments or generated MCP configuration.
`make ensure-images` now ensures only Base and Project images,
without an extra dedicated Serena image.

### What is shared and what stays isolated

The Base image tag, and by default the Dependencies image tag,
are reusable. Workspace files, containers, enabled Codex/OpenCode state,
Serena/Agent Tool state,
Project image tags, and runtime lifecycle checkpoints are scoped per project.
Internal networks are separate by default; sharing `AGENT_NETWORK_NAME`
with another *trusted* project grants mutual service reachability.

### Shared tags are host-global

Any explicitly shared `DEPENDENCIES_IMAGE` or `PROJECT_IMAGE`
tag can be overwritten by a build from another checkout.
Already-running containers retain their image ID, but a recreated container
may use the newer image. Prefer project-scoped defaults for project-specific
settings.

### Migration after upgrading existing project contexts

If you already have an `isolated-agent` project context created before the
workspace-context change, two existing local artifacts can preserve the old
behavior even after pulling the updated repository.

First, check the local `.env`. Older contexts may still contain:

```dotenv
CODEX_AGENTS_FILE=templates/AGENTS.project.md
```

That explicit value overrides the new Makefile/default configuration. Remove
the line entirely to use the repository default, or change it to:

```dotenv
CODEX_AGENTS_FILE=templates/AGENTS.global.md
```

Second, existing Podman images are intentionally reused by
`make ensure-images`. An already-built `PROJECT_IMAGE` may still
contain the previous image-global `AGENTS.project.md`.

After updating an existing context, inspect old `.env` image overrides
and legacy state volumes. After saving active Codex work:

```bash
make build-project
make recreate-agent
```

For previous legacy Serena users, follow
[the Serena state migration guide](docs/serena.md) before switching
to the normal Project image with declarative Serena enabled.

### Rebuild rules

Use `make ensure-images` to reuse current Base/Project image tags
without checking whether their build inputs changed.

Use `make build-project` when project settings, SDKs, dependencies or
`[[agent_tools]]` configuration changes. After saving active work,
run `make recreate-agent` to deploy the rebuilt Project image.
Use `make build` to rebuild all three active layers (Base -> Dependencies
-> Project). The old Codex image is not part of this build.

The Project image inherits generated Dependencies and MCP configuration.
A rebuild does not hot-reload active Codex or OpenCode sessions.

## Persistent agent state

When Codex is enabled, `/root/.codex` is the **complete** persistent CODEX_HOME, including
authentication, sessions, history, native memories, and associated SQLite
files. By default its source is a gitignored host directory:
`./volumes/codex/<project-key>` (bind-mounted). When disabled, Codex is
neither installed nor mounted. When OpenCode is enabled, its separate
persistent user/configuration state is at `/root/.isolated-opencode`,
bind-mounted from `./volumes/opencode/<project-key>`. The provider/model
configuration is separately read-only mounted from the gitignored
`config/opencode.jsonc` in this checkout (not from PROJECT_DIR).
Serena global state
defaults to `./volumes/serena/<project-key>` at `/root/.serena`;
Serena project memories remain under `PROJECT_DIR/.serena/memories/`.
The `agent-cache` named volume is mounted at `/root/.cache`.

These are not backups. `make memory-info` displays effective paths.
Legacy Podman named volumes work when explicitly selected in `.env`,
but must exist unless a separate named-volume creation opt-in is enabled.
See [migration and backups](docs/codex-config.md#upgrading-an-existing-codex-volume).

When Codex is enabled, the image-owned generic `AGENTS.md` is synchronized
into `/root/.codex/AGENTS.md` on startup without erasing authentication,
memories or Codex-managed state. Repository instructions belong in
`/workspace/AGENTS.md`.

## Codex configuration

The final project layer generates:

```text
/etc/codex/config.toml
```

from build arguments. This provides image-level defaults without mixing them with the persistent user/session state under `/root/.codex`.

Available values in `.env`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `CODEX_AGENTS_FILE` | `templates/AGENTS.global.md` | Generic global image-provided `AGENTS.md` source |
| `CODEX_MODEL` | empty | Explicit model override; empty uses Codex/account default |
| `CODEX_MODEL_REASONING_EFFORT` | `high` | Default reasoning effort |
| `CODEX_PLAN_REASONING_EFFORT` | `high` | Plan-mode reasoning effort |
| `CODEX_MODEL_VERBOSITY` | empty | Optional model verbosity override |
| `CODEX_PERSONALITY` | empty | Optional communication personality |
| `CODEX_REVIEW_MODEL` | empty | Optional model override for `/review` |
| `CODEX_SERVICE_TIER` | empty | Optional service tier such as `fast` when supported |
| `CODEX_FILE_OPENER` | `none` | Disable desktop-editor URI integration inside the container |
| `CODEX_APPROVAL_POLICY` | `never` | Non-interactive/autonomous approval behavior |
| `CODEX_SANDBOX_MODE` | `danger-full-access` | Disable nested Codex sandbox; rootless Podman is the isolation boundary |
| `CODEX_NETWORK_ACCESS` | `true` | Network access from workspace-write sandbox |
| `CODEX_WEB_SEARCH` | `cached` | Web-search mode; use `live` only when freshness is required |
| `CODEX_PROJECT_DOC_MAX_BYTES` | `65536` | Maximum project-instruction bytes loaded |
| `CODEX_SHELL_IGNORE_DEFAULT_EXCLUDES` | `false` | Keep Codex's default secret-name environment filtering active |
| `CODEX_FEATURE_MEMORIES` | `true` | Enable Codex native memories in new builds; an existing `.env` may override |
| `PROJECT_APT_PACKAGES` | empty | Extra Debian packages for this project layer |

The outer rootless Podman container is the primary isolation boundary. The default intentionally uses `danger-full-access` **inside the container** so Codex does not try to create a nested Bubblewrap/user-namespace sandbox that rootless Podman commonly blocks. This does not grant host full access: Podman still enforces the filesystem mounts, read-only root filesystem, dropped capabilities, `no-new-privileges`, and network boundary.

If you explicitly switch `CODEX_SANDBOX_MODE=workspace-write` on a host/container configuration that supports nested user namespaces, the generated config also adds `/root/.cache` as a Codex writable root. It explicitly keeps shell environment secret filtering enabled and defaults web search to cached mode to reduce unnecessary exposure to live untrusted web content.

Do not put API keys, tokens, passwords, or other credentials into build arguments: build arguments are image-build metadata, not a secrets mechanism. Authentication belongs in the persistent Codex state volume or in runtime secret injection.

### AGENTS.md precedence

`CODEX_AGENTS_FILE` supplies only generic global instructions for the
container environment. The default is `templates/AGENTS.global.md`.

A target repository should keep its project-specific instructions in:

```text
/workspace/AGENTS.md
```

and deeper directories can contain additional `AGENTS.md` or `AGENTS.override.md` files. Codex loads these from global to local scope, so project-local instructions can specialize the generic image policy.

## Project-specific packages

Use `dependencies/dependencies.toml` for language SDKs, system packages,
installation scripts, and Agent Tools. For example, add packages under
`[apt]` and run `make deps-validate && make build-project`, followed by
`make recreate-agent`. The older `PROJECT_APT_PACKAGES` argument remains
available for small Project-layer additions; avoid putting new language
toolchains in the Base image.

## Example integration services

The repository includes optional PostgreSQL 18 + Redis services:

```bash
make up-example
make ps-example
```

Inside the agent they are reachable through Compose DNS:

```text
postgres:5432
redis:6379
```

No database/cache ports are exposed on the host.

The PostgreSQL 18 image stores version-specific data below `/var/lib/postgresql`, so the example mounts the named volume at that directory rather than the pre-18 `/var/lib/postgresql/data` location.

A normal Compose network does not share a loopback namespace, so sibling services are reached by service name rather than `127.0.0.1`.

## Testing workflow

`make test`, `make race`, `make integration`, and `make deps-lint`
run the recipes declared in the active
`dependencies/dependencies.toml` `[project]` table. The default TOML
installs **no Go SDK** and contains no project test recipes: these Make
targets fail with an explanation until configured. For a Go example,
see `dependencies/examples/go-serena.toml`.

## Security model

The default environment:

- requires rootless Podman;
- exposes only `PROJECT_DIR` from the host;
- bind-mounts project-scoped Codex state by default (or an explicitly selected legacy named volume), and uses a named build-cache volume;
- does not mount host `$HOME`;
- does not mount host `.ssh`;
- does not expose Docker/Podman sockets;
- drops all Linux capabilities;
- enables `no-new-privileges`;
- uses a read-only container root filesystem at runtime;
- leaves project services as sibling Compose services.

This is a strong development sandbox, not a formal VM-grade boundary against kernel exploits. For hostile/untrusted code, place the complete environment inside a VM as an additional layer.

## Useful commands

```bash
make preflight
make memory-info
make deps-validate
make deps-plan
make ensure-project-image
make ensure-images
make test-image-reuse-static
make test-project-context-static
make build
make build-project
make up
make up-example
make offline
make stop
make start
make deps-reconcile
make login
make agent
make agent codex
make agent opencode
make shell
make test
make race
make integration
make logs
make logs-example
make ps
make ps-example
make down
make down-example
make clean
make reset-example-db
make reset-state
```

## Project instructions template

Use:

```text
templates/AGENTS.project.md
```

as the starting point for `PROJECT_DIR/AGENTS.md`. The template is not used as
the default global image policy.

Keep stable development rules in `AGENTS.md` rather than relying on remembered chat context alone.

## Current scope

The first version intentionally keeps Podman service lifecycle control outside Codex.

A future optional layer can expose a constrained orchestration API for selected project services without giving the agent unrestricted access to the host container-runtime socket.


## Compose provider

For this repository, prefer the Make targets or the pinned wrapper:

```bash
make ps-example
```

or, when you need a raw Compose command:

```bash
bash scripts/compose.sh \
  -f compose.yaml \
  -f compose.example-services.yaml \
  ps
```

Do not use an unqualified `podman compose ...` command as a project instruction. On hosts that also have Docker Compose installed, Podman may choose `docker-compose` first, which then expects the Podman API socket.


## Recovering a partially removed stack

If a Compose `down` was run with a different set of compose files than the corresponding `up`, some project containers can remain attached to the project network.

Use:

```bash
make clean
```

This does not rely on the Compose model. It finds containers and networks carrying the current project's `io.podman.compose.project` label and removes only those resources.

Persistent volumes are deliberately kept.

To delete this Compose project's **named** volumes (including
cache/database and any legacy Codex named volume):

```bash
make reset-state
```

Both commands scope container and labeled network/volume removal
to `COMPOSE_PROJECT_NAME`. They do **not** remove repository-local
`volumes/codex/<project-key>` and `volumes/serena/<project-key>`
bind directories. Back them up and manage their deletion separately.


### Resetting only the example PostgreSQL data

If the PostgreSQL example volume was initialized with an incompatible image/layout, reset only that database without deleting Codex state:

```bash
make reset-example-db
make up-example
make ps-example
```

This removes the PostgreSQL container and the Compose-labeled `postgres-data` volume for the current `COMPOSE_PROJECT_NAME`. Codex authentication/state and caches are preserved.


## Runtime toolchain check

After starting the agent, run:

```bash
make doctor
```

This verifies the effective runtime environment inside the agent container:

- Go is present in `PATH` only if its SDK was installed;
- every enabled coding runtime is installed, and disabled runtimes are absent;
- `/workspace`, the build cache, and **enabled** runtime state directories
  (`CODEX_HOME` and/or the OpenCode XDG state) are writable;
- the container root filesystem remains read-only.

Scripted test commands intentionally use a non-login shell. A login shell (`bash -l`) can replace the image-provided `PATH` via `/etc/profile` and hide toolchain paths such as `/usr/local/go/bin`.


## Codex sandbox inside Podman

Codex's Linux `workspace-write` mode uses the Linux sandbox backend (currently Bubblewrap by default). A rootless Podman container commonly cannot create the additional user/network namespaces Bubblewrap needs, producing errors such as:

```text
bwrap: setting up uid map: Operation not permitted
```

The default profile therefore uses:

```toml
approval_policy = "never"
sandbox_mode = "danger-full-access"
```

Here, "full access" means full access **to the already-isolated container**, not to the host.

Do not solve nested Bubblewrap failures by adding privileged mode, host runtime sockets, broad capabilities, or host filesystem mounts. Those changes would weaken the actual security boundary.

### Credential caveat

With Codex's inner sandbox disabled, commands run by the agent share the container security domain with Codex itself. Treat the container as a trusted development sandbox, avoid mounting unrelated secrets, keep host credentials out of it, and prefer narrowly scoped credentials when this project moves to remote/self-hosted execution.


## Project-wide lifecycle: `make stop` / `make start`

These two commands operate on **all existing containers belonging to the
current `COMPOSE_PROJECT_NAME`**, identified by Compose's Podman-native or
Docker-compatible project labels. This includes the agent, Squid, optional
PostgreSQL/Redis, and any enabled Agent Tool sidecars that have already been
created. Containers of other Compose projects are never selected, even
when they share `AGENT_NETWORK_NAME`.

```bash
make up-example            # create agent + squid + postgres + redis (once)
make stop                  # stop the currently running containers
make start                 # restart the same containers, no Compose 'up'
make ps-example
make doctor
```

`make stop` saves only containers that were **running (or paused)**
into an atomic `.state/lifecycle-<project-key>.json` checkpoint, then
stops them with a graceful 30-second timeout. Already stopped services
remain stopped; a paused service is restored to paused state. Stopping
twice without an intervening `make start` does not erase the checkpoint.
`make start` uses those exact saved container IDs, starting dependency
services before the agent, and then clears the checkpoint after success.

The operations do not create/remove containers, build images, change
Compose profiles, networks or volumes. They select **Compose-managed
services of the configured COMPOSE_PROJECT_NAME** by project and service
labels. Neither command inspects or validates the agent's workspace,
Codex state or OpenCode state mounts. `make start` still verifies that
every saved container ID exists and retains the same project/service
labels before restarting anything. If an ID was removed/recreated
externally, resolve the stale checkpoint before another lifecycle cycle.
The checkpoint filename remains scoped to the current project key
(which derives from COMPOSE_PROJECT_NAME and PROJECT_DIR), so run
`make start` from the same checkout/settings used for `make stop`.

`make start` is **not a substitute for initial `make up`** and is not
an image-update command. Without a prior `make stop`, it will explain
that there is no saved running set. For image/config changes, use
`make build-project` and `make recreate-agent` as usual.

**Persistence:** bind-mounted Codex/Serena state, workspace files,
PostgreSQL's persistent named volume, and each existing container's
writable layer survive `make stop`/`make start`. Processes are
terminated/restarted, not frozen: interactive Codex sessions end, and
the example Redis uses no snapshot/AOF persistence, so **its in-memory
keys are lost when stopped**. Close/commit active work before stopping.
Do not confuse `make stop` with `make down` (Compose removes service
containers) or `make clean` (removes project containers/networks).

## Agent-only lifecycle

`podman-compose` does not implement Docker Compose's `rm` subcommand. For agent persistence/recreation tests, use the project targets instead:

```bash
make stop-agent
make remove-agent
make ps-example
make up-example
```

Or recreate only the agent in one command:

```bash
make recreate-agent
```

`remove-agent` resolves the container by the current project's Compose labels:

```text
io.podman.compose.project=<COMPOSE_PROJECT_NAME>
io.podman.compose.service=agent
```

so it does not depend on generated container names and does not remove PostgreSQL, Redis, networks, or volumes.


### podman-compose label compatibility

Different podman-compose versions may use either the Podman-native label namespace:

```text
io.podman.compose.project
io.podman.compose.service
```

or the Docker Compose compatibility namespace:

```text
com.docker.compose.project
com.docker.compose.service
```

Lifecycle helper scripts inspect both forms so they work with older and newer podman-compose releases.

## Optional Serena MCP integration

Serena is an **ordinary embedded MCP Agent Tool** configured through
`dependencies/dependencies.toml`. No custom image, Compose profile,
Make commands or mandatory Serena installation remain.

The examples `dependencies/examples/go-serena.toml` (Codex) and
`dependencies/examples/go-opencode-serena.toml` (OpenCode) opt into Python,
Serena, Go/gopls and clangd. Serena itself is defined **once** in
`[[agent_tools]]` and registered with both installed MCP clients.
For stdio transport, each active client starts its own Serena process
from that shared installation. Add the required entries to the active
TOML and use the standard tool lifecycle:

```bash
make deps-validate
make deps-plan
make build-project
make recreate-agent    # when an agent already exists; save work first
make up                # ensure Squid/filtered web egress is started
make doctor
make opencode-mcp     # if OpenCode is enabled; verify MCP registration
make lsp-doctor       # deep LSP check when configured and source exists
```

See [generic MCP/Agent Tools](docs/dependencies.md) and the
[Serena module setup and migration guide](docs/serena.md).
Existing Serena host bind state can be reused when the project identity
is unchanged; old Serena named volumes require manual migration.

## Network security change (migration required)

The former `isolated-dev` network was `internal: false`.
It is now `internal: true` with configurable `AGENT_SUBNET`
(default `auto`, which chooses an available /24 from the configured
network allocation pool). An existing unrestricted network **must not**
be silently reused. Run `make preflight` to
identify it, then explicitly run
`CONFIRM=YES make migrate-network` (after saving work).
That stops project containers using Compose `down` **without `-v`**,
preserving both default project-scoped Codex/Serena host bind directories
and existing PostgreSQL, cache or legacy Codex/Serena named volumes.

`make up` starts Squid separately dual-homed between internal and
outbound networks; Codex itself has no direct Internet route.
`make offline` removes Squid and leaves native intra-project DB access
available. Set additional denied CIDRs in `BLOCK_CIDRS` for host
public IPs, VPN and other sensitive networks.

`make remote-start` requires filtered Internet and the managed Codex
CLI. It must be rerun after agent container recreation; the daemon
is detached **inside** that container, not a host daemon.
See [docs/network-isolation.md](docs/network-isolation.md) for
remaining limitations and the Debian verification steps.
