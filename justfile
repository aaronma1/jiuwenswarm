# Run this checkout (with built-in Exhibits) as a separate dev instance.
#
#   just dev        stop the dev instance, sync deps, build the frontend, refresh the
#                   data root and model configs, then run in the foreground (Ctrl-C stops)
#   just run        same as dev without the frontend build (reuse the last build)
#   just debug      jiuwenswarm's own debug launcher (builds, starts detached; just stop ends it)
#   just stop       stop the dev instance
#   just build      rebuild the web frontend only
#   just models     copy model configs from the installed app into the dev data root
#   just test       exhibit unit tests (capped at 8 GB)
#   just info       paths and commit
#   just reset      delete the dev data root
#
# Everything the instance writes stays in .cache/ here: the data root (config, sessions,
# exhibits under profile/exhibits) and the agent's task folders (normally ~/Documents/JiuwenSwarm).
# ~/.jiuwenswarm is only read, for its model configs.
#
# Overrides: JIUWENSWARM_LANG (default en), JIUWENSWARM_CONFIG_SOURCE (app data root to copy
# models from, default ~/.jiuwenswarm), EXHIBIT_DEV_DATA (data root), EXHIBIT_SYNC_MODELS
# (model sync script, default the plugin repo's scripts/sync-model-config.py).

set dotenv-load := false

repo := justfile_directory()
cache := repo / ".cache"
data := env_var_or_default("EXHIBIT_DEV_DATA", cache / "data")
tasks := cache / "tasks"
lang := env_var_or_default("JIUWENSWARM_LANG", "en")
model_src := env_var_or_default("JIUWENSWARM_CONFIG_SOURCE", home_directory() / ".jiuwenswarm")
sync_models := env_var_or_default("EXHIBIT_SYNC_MODELS", repo / "../jwswarm-plugin-exhibit/scripts/sync-model-config.py")
frontend := repo / "jiuwenswarm/channels/web/frontend"
cfg := data / "config/config.yaml"
bin := repo / ".venv/bin"

# Every recipe (and the services they start) uses the dev data root and task folder.
export JIUWENSWARM_DATA_DIR := data
export JIUWENSWARM_TASKS_DIR := tasks

default:
    @just --list

# Install Python dependencies into .venv
sync:
    uv sync --quiet --directory "{{repo}}"

# Rebuild the web frontend (npm ci only when node_modules is missing)
build:
    #!/usr/bin/env bash
    set -euo pipefail
    cd "{{frontend}}"
    [ -d node_modules ] || npm ci
    npm run build

# Create or refresh the dev data root (only fills in missing files; keeps the chosen language)
init: sync
    #!/usr/bin/env bash
    set -euo pipefail
    mkdir -p "{{tasks}}"
    prev=""
    if [ -f "{{cfg}}" ]; then
        prev=$(sed -n 's/^preferred_language:[[:space:]]*"\{0,1\}\([A-Za-z]*\)"\{0,1\}$/\1/p' "{{cfg}}" | head -1)
    fi
    # stdin from /dev/null keeps init non-interactive; it rewrites preferred_language, so put it back.
    "{{bin}}/jiuwenswarm-init" </dev/null
    sed -i "s/^preferred_language:.*/preferred_language: ${prev:-{{lang}}}/" "{{cfg}}"

# Copy model keys and the models: block from the installed app into the dev data root
models: init
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -f "{{sync_models}}" ]; then
        echo "note: no model sync script at {{sync_models}}; set keys in {{data}}/config/.env" >&2
        exit 0
    fi
    "{{bin}}/python" "{{sync_models}}" "{{model_src}}" "{{data}}"

# Stop, build the frontend, refresh config, then run in the foreground
dev: stop build models
    @just _start

# Stop, refresh config, then run in the foreground with the existing frontend build
run: stop models
    @just _start

_start:
    #!/usr/bin/env bash
    set -euo pipefail
    sed -i "s/^preferred_language:.*/preferred_language: {{lang}}/" "{{cfg}}"
    echo "data root: {{data}}"
    cd "{{repo}}"
    exec "{{bin}}/jiuwenswarm-start" all

# jiuwenswarm's debug launcher: builds the frontend and starts detached (stop with: just stop)
debug: stop models
    cd "{{repo}}" && "{{bin}}/jiuwenswarm-start" debug

# Stop the dev instance: the debug launcher's, and a foreground one started from this checkout
stop:
    #!/usr/bin/env bash
    set -uo pipefail
    [ -x "{{bin}}/jiuwenswarm-stop" ] || exit 0
    cd "{{repo}}"
    "{{bin}}/jiuwenswarm-stop" >/dev/null 2>&1 || true
    # 'just run' / 'just dev' register as instance "default". Only stop it when its process
    # runs this checkout's .venv, so an installed JiuwenSwarm is never touched.
    pid=$("{{bin}}/jiuwenswarm-start" --list 2>/dev/null | awk '$1 == "default" && $2 == "running" {print $3}')
    if [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "{{repo}}/.venv/"; then
        "{{bin}}/jiuwenswarm-start" --stop default >/dev/null 2>&1 || true
        for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
        if kill -0 "$pid" 2>/dev/null; then echo "instance $pid is still running" >&2; exit 1; fi
        echo "stopped dev instance (pid $pid)"
    fi

# Exhibit unit and frontend tests, memory capped at 8 GB
test:
    #!/usr/bin/env bash
    set -euo pipefail
    cd "{{repo}}"
    systemd-run --user --scope --quiet -p MemoryMax=8G -p MemorySwapMax=0 -- \
        "{{bin}}/python" -m pytest tests/unit_tests/common/exhibit tests/unit_tests/agents/test_exhibit_tool.py \
        tests/unit_tests/agentserver/test_exhibit_format_rail.py tests/unit_tests/agentserver/test_exhibit_block_plumbing.py \
        jiuwenswarm/extensions/exhibit/tests -q --no-cov -n 2
    cd "{{frontend}}" && npm run -s test:exhibit-viewer

# Show where things are
info:
    @echo "checkout:    {{repo}}"
    @git -C "{{repo}}" log -1 --format='commit:      %h %s'
    @echo "data root:   {{data}}"
    @echo "exhibits:    {{data}}/profile/exhibits"
    @echo "task files:  {{tasks}}"
    @echo "models from: {{model_src}}"

# Delete the dev data root and task folders (only under .cache)
reset: stop
    #!/usr/bin/env bash
    set -euo pipefail
    for p in "{{data}}" "{{tasks}}"; do
        case "$p" in
            "{{cache}}"/*) rm -rf "$p"; echo "removed $p" ;;
            *) echo "skipped $p (outside {{cache}})" >&2 ;;
        esac
    done
