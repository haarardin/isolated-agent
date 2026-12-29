ifneq (,$(wildcard ./.env))
include .env
export
endif

COMPOSE_PROJECT_NAME ?= isolated-agent-demo
PROJECT_DIR ?= ./workspace
# Main CLI selection in .env; make agent dispatches via trusted runtime registry.
AGENT_RUNTIME ?= codex
export AGENT_RUNTIME

# GNU Make treats "make agent codex" as TWO goals, not a positional
# argument. Only when agent is the first goal, consume exactly one optional
# runtime goal. Derive accepted names from the same trusted registry used by
# scripts/agent.py (not a hardcoded Codex/OpenCode list). Reject other Make
# targets up front, before any recipe can run in parallel.
AGENT_REQUESTED_RUNTIME :=
ifeq ($(firstword $(MAKECMDGOALS)),agent)
ifneq ($(words $(MAKECMDGOALS)),1)
ifneq ($(words $(MAKECMDGOALS)),2)
$(error Usage: make agent [registered-runtime]; specify at most one runtime)
endif
AGENT_REQUESTED_RUNTIME := $(word 2,$(MAKECMDGOALS))
# Only shell-safe registry IDs are eligible; unknown/malicious goals fail
# during Make parsing, not after executing a container command.
AGENT_REGISTERED_RUNTIMES := $(shell python3 -c 'import json,re; r=json.load(open("config/agent-runtimes.json")); print(" ".join(k for k in r if re.fullmatch(r"[a-z][a-z0-9-]{0,40}", k)))')
ifneq ($(filter $(AGENT_REQUESTED_RUNTIME),$(AGENT_REGISTERED_RUNTIMES)),$(AGENT_REQUESTED_RUNTIME))
$(error Unsupported agent runtime '$(AGENT_REQUESTED_RUNTIME)'; registered: $(AGENT_REGISTERED_RUNTIMES))
endif
# A new runtime registered in JSON needs no special Makefile alias.
# Consume its second Make goal as a no-op, without the default
# "Nothing to be done for <runtime>" output. Codex/OpenCode already have
# explicit direct-launch targets below, so avoid duplicate recipes.
.PHONY: $(AGENT_REQUESTED_RUNTIME)
ifneq ($(filter $(AGENT_REQUESTED_RUNTIME),codex opencode),$(AGENT_REQUESTED_RUNTIME))
$(AGENT_REQUESTED_RUNTIME): ; @:
endif
endif
endif
# A canonical-project-path fingerprint prevents state/history/long-term-memory
# from leaking when PROJECT_DIR changes under the same Compose project name.
CODEX_PROJECT_KEY := $(shell python3 scripts/project-state.py --project-dir "$(PROJECT_DIR)" --compose-project "$(COMPOSE_PROJECT_NAME)" --field key)
# Default: host bind directories under the isolated-agent repository root.
# Each base directory receives a source-project fingerprint subdirectory.
# A bare name (no slash) still selects a legacy Podman named volume.
# Treat the original default in older .env files as relocatable.
CODEX_STATE_VOLUME ?= ./volumes/codex
ifneq ($(strip $(AGENT_DATA_DIR)),)
ifeq ($(CODEX_STATE_VOLUME),./volumes/codex)
override CODEX_STATE_VOLUME := $(AGENT_DATA_DIR)/codex
endif
endif
export AGENT_DATA_DIR GIT_CREDENTIALS_DIR
CODEX_STATE_MOUNT_TYPE := $(shell python3 scripts/project-state.py --project-dir "$(PROJECT_DIR)" --compose-project "$(COMPOSE_PROJECT_NAME)" --kind codex --storage "$(CODEX_STATE_VOLUME)" --field mount-type)
CODEX_STATE_MOUNT_SOURCE := $(shell python3 scripts/project-state.py --project-dir "$(PROJECT_DIR)" --compose-project "$(COMPOSE_PROJECT_NAME)" --kind codex --storage "$(CODEX_STATE_VOLUME)" --field mount-source)
CODEX_NAMED_VOLUME := $(shell python3 scripts/project-state.py --project-dir "$(PROJECT_DIR)" --compose-project "$(COMPOSE_PROJECT_NAME)" --kind codex --storage "$(CODEX_STATE_VOLUME)" --field named-volume)
# Explicit, one-time opt-in only for a pre-existing, unbound volume.
CODEX_BIND_EXISTING_STATE ?= false
# Explicit opt-in required when a selected named volume does not exist.
CODEX_CREATE_NAMED_VOLUME ?= false
export PROJECT_DIR CODEX_PROJECT_KEY CODEX_STATE_VOLUME CODEX_BIND_EXISTING_STATE
export CODEX_STATE_MOUNT_TYPE CODEX_STATE_MOUNT_SOURCE CODEX_NAMED_VOLUME
AGENT_SUBNET ?= auto
# Independent from COMPOSE_PROJECT_NAME; same value intentionally shares a network.
AGENT_NETWORK_NAME ?= $(COMPOSE_PROJECT_NAME)_isolated-dev
AGENT_NETWORK_MODE ?= squid
export AGENT_NETWORK_MODE SQUID_BLOCK SQUID_ALLOW
ifeq ($(AGENT_NETWORK_MODE),direct)
EGRESS_FILE := compose.direct.yaml
else ifeq ($(AGENT_NETWORK_MODE),squid)
EGRESS_FILE := compose.web.yaml
else
$(error AGENT_NETWORK_MODE must be squid or direct)
endif
BLOCK_CIDRS ?=
SQUID_IMAGE ?= docker.io/ubuntu/squid:6.6-24.04_edge
export COMPOSE_PROJECT_NAME AGENT_NETWORK_NAME AGENT_SUBNET BLOCK_CIDRS SQUID_IMAGE
PODMAN ?= podman
# Opt-in: force a fresh Dependencies image install (e.g. latest OpenCode).
DEPS_NO_CACHE ?= false
COMPOSE ?= bash scripts/compose.sh
COMPOSE_WEB ?= $(COMPOSE) -f compose.yaml -f $(EGRESS_FILE) -f .generated/compose.tools.yaml
COMPOSE_EXAMPLE ?= $(COMPOSE) -f compose.yaml -f $(EGRESS_FILE) -f compose.example-services.yaml -f .generated/compose.tools.yaml
COMPOSE_OFFLINE ?= $(COMPOSE) -f compose.yaml -f .generated/compose.tools.yaml
COMPOSE_TOOLS ?= $(COMPOSE_WEB)
COMPOSE_OFFLINE_EXAMPLE ?= $(COMPOSE) -f compose.yaml -f compose.example-services.yaml -f .generated/compose.tools.yaml

BASE_IMAGE ?= localhost/isolated-agent-base:dev
CODEX_IMAGE ?= localhost/isolated-agent-codex:dev
DEPENDENCIES_IMAGE ?= localhost/isolated-agent-dependencies:dev
PROJECT_IMAGE ?= localhost/isolated-agent-project-$(CODEX_PROJECT_KEY):dev
# Prevent different projects on one host from sharing a baked MCP config image.
export PROJECT_IMAGE

PROJECT_APT_PACKAGES ?=
CODEX_AGENTS_FILE ?= templates/AGENTS.global.md
CODEX_MODEL ?=
CODEX_MODEL_REASONING_EFFORT ?= high
CODEX_PLAN_REASONING_EFFORT ?= high
CODEX_MODEL_VERBOSITY ?=
CODEX_PERSONALITY ?=
CODEX_REVIEW_MODEL ?=
CODEX_SERVICE_TIER ?=
CODEX_FILE_OPENER ?= none
CODEX_APPROVAL_POLICY ?= never
CODEX_SANDBOX_MODE ?= danger-full-access
CODEX_NETWORK_ACCESS ?= true
CODEX_WEB_SEARCH ?= cached
CODEX_PROJECT_DOC_MAX_BYTES ?= 65536
CODEX_SHELL_IGNORE_DEFAULT_EXCLUDES ?= false
CODEX_FEATURE_MEMORIES ?= true

.PHONY: agent opencode opencode-mcp opencode-serve test-compose-context-static start stop lsp-doctor deps-tool-state deps-validate deps-plan deps-generate deps-build deps-tools-up deps-reconcile deps-lint prepare-state memory-info network-info network-ensure remote-start remote-pair remote-status remote-stop remote-logs remote-doctor network-check network-static prepare-web migrate-network offline offline-example preflight doctor build build-base build-codex build-project ensure-images ensure-base-image ensure-codex-image ensure-project-image test-image-reuse-static test-project-context-static up up-example down down-example stop-agent remove-agent recreate-agent clean reset-example-db login codex shell test race integration logs logs-example ps ps-example reset-state

help:
	@printf '%s\n' \
	  'make setup          Choose a stack and configure a new installation' \
	  'make upgrade        Fast-forward and update a running online stack' \
	  'make project-add URL=https://host/owner/repo.git [PROJECT=name] [GENERATE=true]' \
	  'make preflight      Check host requirements' \
	  'make doctor         Check the running agent toolchain/runtime' \
	  'make build          Build Base, enabled agents, Dependencies and Project images' \
	  'make deps-plan     Inspect generated tools and MCP configuration' \
	  'make ensure-images  Reuse Base and Project images; build only missing' \
	  'make test-image-reuse-static Validate image reuse logic without Podman' \
	  'make test-project-context-static Validate /workspace project context rules' \
	  'make up             Start agent with configured egress' \
	  'make start          Restart only previously running project containers, without recreating' \
	  'make stop           Stop all running containers in this Compose project, preserving them' \
	  'make offline        Start agent without Internet' \
	  'make remote-start   Start headless Codex Remote Control' \
	  'make remote-pair    Show temporary Android pairing code' \
	  'make remote-status  Check managed app-server daemon' \
	  'make remote-stop    Stop Remote Control' \
	  'make remote-doctor  Safe daemon/network diagnostics' \
	  'make network-check Test rootless network isolation' \
	  'make network-info  Inspect assigned project network' \
	  'make git-credential-all              Store a shared login for matching GIT_HTTPS_HOST origins' \
	  'make git-credential / git-credential-remove   Manage one HTTPS token on the host' \
	  'make projects                       List Git checkouts inside the agent' \
	  'make agent PROJECT=name             Start in one checkout' \
	  'make lsp-doctor PROJECT=name        Probe one checkout' \
	  'make knowledge-init [PROJECT=name]    Create project notes from Git HEAD' \
	  'make knowledge-generate [PROJECT=name]  Run Codex to document one checkout' \
	  'make knowledge-audit [PROJECT=name]   Check notes against Git HEAD' \
	  'make knowledge-journal [PROJECT=name] List decisions, incidents and tasks' \
	  'make knowledge-record [PROJECT=name]  Append a JSON record from stdin' \
	  'make knowledge-plan [PROJECT=name]    Preview affected topics without Codex' \
	  'make knowledge-update [PROJECT=name]  Review and refresh affected topics' \
	  'make knowledge-search PROJECT=api QUERY=term   Rank project notes' \
	  'make knowledge-context PROJECT=api QUERY=term  Show matching excerpts' \
	  'make knowledge-status [PROJECT=name]  Compare notes with Git HEAD' \
	  'make memory-info   Show project-scoped persistent volumes (no secrets)' \
	  'make network-ensure Create or reuse the internal project network' \
	  'make migrate-network CONFIRM=YES   Migrate old network' \
	  'make up-example     Start agent + PostgreSQL + Redis' \
	  'make ps-example     Show agent + example services' \
	  'make stop-agent     Stop only the agent container' \
	  'make remove-agent   Remove only the agent container' \
	  'make recreate-agent Recreate only the agent container' \
	  'make login          Authenticate Codex using device flow' \
	  'make agent          Open agent selected by AGENT_RUNTIME in .env' \
	  'make agent codex    Override .env and open installed Codex for this invocation' \
	  'make agent opencode Override .env and open installed OpenCode' \
	  'make codex          Legacy: open Codex CLI directly' \
	  'make opencode       Legacy: open OpenCode CLI directly' \
	  'make opencode-mcp   Inspect OpenCode MCP connections' \
	  'make opencode-serve Start OpenCode API on container loopback' \
	  'make shell          Open a shell inside the agent' \
	  'make test           Run the project unit-test command' \
	  'make race           Run Go race tests' \
	  'make integration    Run project integration tests' \
	  'make logs           Follow compose logs' \
	  'make down           Stop the base agent environment' \
	  'make down-example   Stop agent + example services' \
	  'make clean          Force-clean this Compose project, keep volumes' \
	  'make reset-example-db Delete only example PostgreSQL data' \
	  'make reset-state    Force-clean this Compose project and volumes'

.PHONY: projects knowledge-init knowledge-generate knowledge-status knowledge-plan knowledge-update knowledge-audit knowledge-journal knowledge-record
projects:
	@$(COMPOSE) exec -T agent workspace-project list

.PHONY: knowledge-search knowledge-context
ifneq (,$(filter knowledge-search knowledge-context,$(MAKECMDGOALS)))
# Pass the literal query as one argument, including dollar signs.
override export QUERY := $(value QUERY)
endif
knowledge-search knowledge-context:
	@test "$$AGENT_KNOWLEDGE" = true || { echo "Enable AGENT_KNOWLEDGE and rebuild the Project image"; exit 1; }
	@bash scripts/check-agent-state.sh
	@$(COMPOSE) exec -T agent knowledge $(@:knowledge-%=%) "$${PROJECT:-.}" "$$QUERY" --limit "$${LIMIT:-3}" --chars "$${CHARS:-3200}"

knowledge-init knowledge-generate knowledge-status knowledge-plan knowledge-update knowledge-audit knowledge-journal knowledge-record:
	@test "$$AGENT_KNOWLEDGE" = true || { echo "Set AGENT_KNOWLEDGE=true and recreate the agent"; exit 1; }
	@bash scripts/check-agent-state.sh
	@$(COMPOSE) exec -T agent knowledge $(@:knowledge-%=%) "$${PROJECT:-.}"

export GIT_HTTPS_HOST
.PHONY: git-credential git-credential-remove git-credential-all
git-credential git-credential-remove git-credential-all:
	@python3 -B scripts/git-credential.py $@

memory-info:
	@printf 'Agent data:          %s\n' "$${AGENT_DATA_DIR:-./volumes}"
	@printf 'Project path:         %s\n' "$(abspath $(PROJECT_DIR))"
	@printf 'Project key:          %s\n' "$(CODEX_PROJECT_KEY)"
	@printf 'Codex (%s):        %s -> /root/.codex\n' "$(CODEX_STATE_MOUNT_TYPE)" "$(CODEX_STATE_MOUNT_SOURCE)"

preflight:
	@PODMAN="$(PODMAN)" python3 scripts/check-legacy-serena.py --project "$(COMPOSE_PROJECT_NAME)" --project-image "$(PROJECT_IMAGE)" --podman "$(PODMAN)"
	@bash scripts/preflight.sh
	@python3 scripts/network-preflight.py --subnet "$(AGENT_SUBNET)" --project "$(COMPOSE_PROJECT_NAME)" --network-name "$(AGENT_NETWORK_NAME)" --state .state/network.json

network-info:
	@python3 scripts/network-preflight.py --subnet "$(AGENT_SUBNET)" --project "$(COMPOSE_PROJECT_NAME)" --network-name "$(AGENT_NETWORK_NAME)" --state .state/network.json

network-ensure: preflight
	@python3 scripts/network-preflight.py --ensure --subnet "$(AGENT_SUBNET)" --project "$(COMPOSE_PROJECT_NAME)" --network-name "$(AGENT_NETWORK_NAME)" --state .state/network.json

prepare-state:
ifneq ($(strip $(AGENT_DATA_DIR)),)
	@python3 -B scripts/dependencies.py validate
endif
	@active="$$(python3 scripts/dependencies.py agent-enabled --name codex)" || exit 1; if [ "$$active" = "true" ]; then \
	python3 scripts/prepare-state.py --codex-type "$(CODEX_STATE_MOUNT_TYPE)" --codex-source "$(CODEX_STATE_MOUNT_SOURCE)" --codex-named-volume "$(CODEX_NAMED_VOLUME)" --codex-create-named-volume "$(CODEX_CREATE_NAMED_VOLUME)" --podman "$(PODMAN)"; \
	else printf "Codex disabled; skipping Codex state preparation.\\n"; fi

prepare-web: network-ensure prepare-state deps-generate deps-tool-state deps-reconcile
	@bash scripts/prepare-web.sh

deps-validate:
	@python3 scripts/dependencies.py validate

deps-plan:
	@python3 scripts/dependencies.py plan

deps-generate:
	@python3 scripts/dependencies.py generate

deps-tool-state:
	@python3 scripts/dependencies.py tool-state

deps-build: deps-generate
	@python3 scripts/dependencies.py build --engine "$(PODMAN)" --base-image "$(BASE_IMAGE)" --deps-image "$(DEPENDENCIES_IMAGE)" $(if $(filter true 1 yes,$(DEPS_NO_CACHE)),--no-cache,)

deps-reconcile: deps-generate
	@services="$$(python3 scripts/dependencies.py sidecar-services)"; \
	 PODMAN="$(PODMAN)" python3 scripts/reconcile-tool-sidecars.py --project "$(COMPOSE_PROJECT_NAME)" --enabled "$$services"

deps-tools-up: deps-generate deps-tool-state deps-reconcile
	@services="$$(python3 scripts/dependencies.py sidecar-services)"; \
	if [ -n "$$services" ]; then \
		$(COMPOSE_TOOLS) up -d $$services; \
	else \
		printf 'Agent Tools: no sidecars enabled; skipping Compose sidecar startup.\n'; \
	fi

export BASE_IMAGE DEPENDENCIES_IMAGE PROJECT_APT_PACKAGES CODEX_AGENTS_FILE
export CODEX_MODEL CODEX_MODEL_REASONING_EFFORT CODEX_PLAN_REASONING_EFFORT
export CODEX_MODEL_VERBOSITY CODEX_PERSONALITY CODEX_REVIEW_MODEL CODEX_SERVICE_TIER
export CODEX_FILE_OPENER CODEX_APPROVAL_POLICY CODEX_SANDBOX_MODE CODEX_NETWORK_ACCESS
export CODEX_WEB_SEARCH CODEX_PROJECT_DOC_MAX_BYTES CODEX_SHELL_IGNORE_DEFAULT_EXCLUDES CODEX_FEATURE_MEMORIES

.PHONY: setup upgrade upgrade-deploy project-add
setup:
	@python3 -B scripts/setup.py

upgrade:
	@python3 -B scripts/operations.py upgrade

upgrade-deploy:
	@python3 -B scripts/operations.py deploy

ifneq (,$(filter project-add,$(MAKECMDGOALS)))
override export URL := $(value URL)
override export PROJECT := $(value PROJECT)
endif
project-add: check-session-state
	@python3 -B scripts/project-add.py

doctor:
	@python3 -B scripts/operations.py doctor

# Deep check: starts Serena's real language servers and queries symbols.
# Run after a project has source files; empty workspace is not a valid LSP probe.
lsp-doctor:
	@bash scripts/compose.sh exec agent bash /usr/local/bin/isolated-agent-tool-lsp-runtime probe "$${PROJECT:-.}"

build: build-base build-project

# Fast bootstrap for additional repository clones on the same rootless-Podman
# host. Podman image storage is shared by tag for the current host user, so
# reuse an existing image instead of invoking a redundant build.
# The legacy Codex image target is retained but is not part of the active build.
#
# This intentionally checks only image existence. If project-level inputs
# change, use make build-project. Project-specific
# context should normally live under PROJECT_DIR (/workspace) instead.
ensure-images: ensure-project-image

ensure-base-image:
	@if $(PODMAN) image exists "$(BASE_IMAGE)"; then \
		printf 'Reusing existing image: %s\n' "$(BASE_IMAGE)"; \
	else \
		printf 'Image missing, building: %s\n' "$(BASE_IMAGE)"; \
		$(MAKE) build-base; \
	fi

ensure-codex-image: ensure-base-image
	@if $(PODMAN) image exists "$(CODEX_IMAGE)"; then \
		printf 'Reusing existing image: %s\n' "$(CODEX_IMAGE)"; \
	else \
		printf 'Image missing, building: %s\n' "$(CODEX_IMAGE)"; \
		$(MAKE) build-codex; \
	fi

ensure-project-image: ensure-base-image
	@if $(PODMAN) image exists "$(PROJECT_IMAGE)"; then \
		printf 'Reusing existing image: %s\n' "$(PROJECT_IMAGE)"; \
	else \
		printf 'Image missing, building: %s\n' "$(PROJECT_IMAGE)"; \
		$(MAKE) build-project; \
	fi

test-image-reuse-static:
	@bash scripts/test-image-reuse-static.sh

test-project-context-static:
	@bash scripts/test-project-context-static.sh

test-compose-context-static:
	@bash scripts/test-compose-context-static.sh

build-base:
	$(PODMAN) build \
		-f images/base/Containerfile \
		-t $(BASE_IMAGE) \
		.
	@python3 -B scripts/operations.py base

build-codex:
	$(PODMAN) build \
		-f images/codex/Containerfile \
		--build-arg BASE_IMAGE="$(BASE_IMAGE)" \
		-t $(CODEX_IMAGE) \
		.

build-project: deps-build
	$(PODMAN) build \
		-f images/project/Containerfile \
		--build-arg DEPENDENCIES_IMAGE="$(DEPENDENCIES_IMAGE)" \
		--build-arg AGENT_KNOWLEDGE="$(AGENT_KNOWLEDGE)" \
		--build-arg PROJECT_APT_PACKAGES="$(PROJECT_APT_PACKAGES)" \
		--build-arg CODEX_AGENTS_FILE="$(CODEX_AGENTS_FILE)" \
		--build-arg CODEX_MODEL="$(CODEX_MODEL)" \
		--build-arg CODEX_MODEL_REASONING_EFFORT="$(CODEX_MODEL_REASONING_EFFORT)" \
		--build-arg CODEX_PLAN_REASONING_EFFORT="$(CODEX_PLAN_REASONING_EFFORT)" \
		--build-arg CODEX_MODEL_VERBOSITY="$(CODEX_MODEL_VERBOSITY)" \
		--build-arg CODEX_PERSONALITY="$(CODEX_PERSONALITY)" \
		--build-arg CODEX_REVIEW_MODEL="$(CODEX_REVIEW_MODEL)" \
		--build-arg CODEX_SERVICE_TIER="$(CODEX_SERVICE_TIER)" \
		--build-arg CODEX_FILE_OPENER="$(CODEX_FILE_OPENER)" \
		--build-arg CODEX_APPROVAL_POLICY="$(CODEX_APPROVAL_POLICY)" \
		--build-arg CODEX_SANDBOX_MODE="$(CODEX_SANDBOX_MODE)" \
		--build-arg CODEX_NETWORK_ACCESS="$(CODEX_NETWORK_ACCESS)" \
		--build-arg CODEX_WEB_SEARCH="$(CODEX_WEB_SEARCH)" \
		--build-arg CODEX_PROJECT_DOC_MAX_BYTES="$(CODEX_PROJECT_DOC_MAX_BYTES)" \
		--build-arg CODEX_SHELL_IGNORE_DEFAULT_EXCLUDES="$(CODEX_SHELL_IGNORE_DEFAULT_EXCLUDES)" \
		--build-arg CODEX_FEATURE_MEMORIES="$(CODEX_FEATURE_MEMORIES)" \
		-t $(PROJECT_IMAGE) \
		.
	@python3 -B scripts/operations.py built

# Unlike 'up', these targets do not invoke Compose or change images,
# service profiles, networks, containers or persistent state. The checkpoint
# lives in .state/ and remembers only services running before 'make stop'.
start:
	@PODMAN="$(PODMAN)" python3 scripts/project-lifecycle.py start

stop:
	@PODMAN="$(PODMAN)" python3 scripts/project-lifecycle.py stop

up: prepare-web
	@bash scripts/check-agent-state.sh
	@bash scripts/reconcile-egress.sh
	$(COMPOSE_WEB) up -d
	@python3 -B scripts/operations.py deployed

up-example: prepare-web
	@bash scripts/check-agent-state.sh
	@bash scripts/reconcile-egress.sh
	$(COMPOSE_EXAMPLE) up -d
	@python3 -B scripts/operations.py deployed

offline: network-ensure prepare-state deps-generate deps-tool-state deps-reconcile
	@bash scripts/check-agent-state.sh
	@bash scripts/reconcile-egress.sh offline
	@$(MAKE) deps-tools-up COMPOSE_TOOLS="$(COMPOSE_OFFLINE)"
	$(COMPOSE_OFFLINE) up -d agent

offline-example: network-ensure prepare-state deps-generate deps-tool-state deps-reconcile
	@bash scripts/check-agent-state.sh
	@bash scripts/reconcile-egress.sh offline
	$(COMPOSE_OFFLINE_EXAMPLE) up -d

down: deps-generate
	$(COMPOSE_WEB) down

down-example: deps-generate
	$(COMPOSE_EXAMPLE) down

migrate-network:
	@test "$(CONFIRM)" = "YES" || { echo "Set CONFIRM=YES; stop active Codex sessions first"; exit 1; }
	@PODMAN="$(PODMAN)" python3 scripts/check-legacy-serena.py --project "$(COMPOSE_PROJECT_NAME)" --project-image "$(PROJECT_IMAGE)" --podman "$(PODMAN)"
	@bash scripts/migrate-network.sh
	@$(MAKE) up

stop-agent: deps-generate
	$(COMPOSE_EXAMPLE) stop agent

remove-agent:
	@bash scripts/remove-service.sh agent

recreate-agent: prepare-web
	@bash scripts/reconcile-egress.sh
	@$(MAKE) deps-tools-up
	@bash scripts/remove-service.sh agent
	$(COMPOSE_EXAMPLE) up -d agent $(if $(filter squid,$(AGENT_NETWORK_MODE)),squid)
	@python3 -B scripts/operations.py deployed

clean:
	@bash scripts/cleanup.sh

reset-example-db:
	@bash scripts/reset-example-db.sh

network-check:
	@bash scripts/network-check.sh

# Do not open a new session on a container still exposing a previous store.
# Keep stop, removal and diagnostics available for recovery.
.PHONY: check-session-state
check-session-state:
	@bash scripts/check-agent-state.sh

agent shell login codex opencode opencode-mcp opencode-serve remote-start remote-pair: check-session-state

remote-start:
	@bash scripts/remote-control.sh start

remote-pair:
	@bash scripts/remote-control.sh pair

remote-status:
	@bash scripts/remote-control.sh status

remote-stop:
	@bash scripts/remote-control.sh stop

remote-logs:
	@bash scripts/remote-control.sh logs

remote-doctor:
	@bash scripts/remote-control.sh doctor

network-static:
	@python3 -m unittest discover -s tests -p 'test_*.py' -v
	@bash scripts/test-security-static.sh

login:
	@python3 scripts/dependencies.py require-agent --name codex
	$(COMPOSE) exec agent codex login --device-auth

# The default entrypoint dispatches to a trusted registered CLI without
# interpreting the environment-selected runtime as a shell command.
agent:
	@$(if $(AGENT_REQUESTED_RUNTIME),AGENT_RUNTIME=$(AGENT_REQUESTED_RUNTIME) ,)python3 scripts/agent.py

# Direct "make codex" / "make opencode" remain backwards compatible.
# When the same name is the second goal of "make agent <runtime>", do not
# launch a second session from the legacy direct target.
codex:
ifeq ($(AGENT_REQUESTED_RUNTIME),codex)
	@:
else
	@python3 scripts/dependencies.py require-agent --name codex
	$(COMPOSE) exec agent codex
endif

# The OpenCode V2 CLI is installed only when enabled under [[agents]].
# Do not publish the agent API as a host port.
opencode:
ifeq ($(AGENT_REQUESTED_RUNTIME),opencode)
	@:
else
	@python3 scripts/dependencies.py require-agent --name opencode
	$(COMPOSE) exec agent /usr/local/bin/isolated-agent-opencode
endif

opencode-mcp:
	@python3 scripts/dependencies.py require-agent --name opencode
	$(COMPOSE) exec agent /usr/local/bin/isolated-agent-opencode mcp list

opencode-serve:
	@python3 scripts/dependencies.py require-agent --name opencode
	$(COMPOSE) exec agent /usr/local/bin/isolated-agent-opencode serve --hostname 127.0.0.1 --port 4096

shell:
	$(COMPOSE) exec agent bash

test:
	@bash scripts/run-project-command.sh test

race:
	@bash scripts/run-project-command.sh race

integration:
	@bash scripts/run-project-command.sh integration

deps-lint:
	@bash scripts/run-project-command.sh lint

logs: deps-generate
	$(COMPOSE) logs -f

logs-example: deps-generate
	$(COMPOSE_EXAMPLE) logs -f

ps: deps-generate
	$(COMPOSE_WEB) ps

ps-example: deps-generate
	$(COMPOSE_EXAMPLE) ps

reset-state:
	@bash scripts/cleanup.sh --volumes
