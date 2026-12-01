# Source this file to use hep-genesis in this shell:
#   . env.sh
#   hep-genesis-web                  # the web UI (prints the ssh tunnel line and the URL)
#   hep-genesis-agent --help         # the command line
#
# Kept separate from setup.sh/install.sh (which build the install), as in the
# other harnesses: using hep-genesis is a per-shell opt-in, not a permanent
# PATH change. Also sourced by setup.sh, so the locations are defined once.
#
# Two locations (override either before sourcing):
#   HEP_GENESIS_ROOT  the install: releases/ and current
#                     (default /exp/mu2e/app/users/$USER/hep-genesis; point it
#                     at a shared install to use that one)
#   HG_DATA_DIR       your data, mode 700: .env (settings, keys), servers.json,
#                     models.json, projects/, workspace/
#                     (default /exp/mu2e/data/users/$USER/hep-genesis-data)
# Nothing is written next to this file: it works from a read-only copy, and
# from inside an install (<install>/current/env.sh), which then uses itself.
#
# Sourced, so no `set -e` and no `exit`: a failure must not close your shell.

hg_env_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

# The install this shell uses: the release this file is in, when it is in
# one; else <root>/current.
export HEP_GENESIS_ROOT="${HEP_GENESIS_ROOT:-/exp/mu2e/app/users/$USER/hep-genesis}"
if [ -x "$hg_env_dir/bin/hep-genesis-agent" ]; then
    hg_release="$hg_env_dir"
else
    hg_release="$HEP_GENESIS_ROOT/current"
fi
export HG_DATA_DIR="${HG_DATA_DIR:-/exp/mu2e/data/users/$USER/hep-genesis-data}"

# The code reads these before it loads the .env, so they are exported here,
# not set in the .env. Without them it would use ~/hep-genesis.
export HEP_PROJECTS_DIR="$HG_DATA_DIR/projects"
export HEP_WORKSPACE_DIR="$HG_DATA_DIR/workspace"
export HEP_STAGING_DIR="$HG_DATA_DIR/staging"
export DISPATCH_ARTIFACT_DIR="$HG_DATA_DIR/artifacts"
export HEP_ENV_FILE="$HG_DATA_DIR/.env"
export HEP_SERVERS_FILE="$HG_DATA_DIR/servers.json"
# Mu2e's context for the model and its model presets, from the site files
# next to this file (a `git pull`, or a new release, updates them). These
# two are set here whatever the shell had: a stale value from an older setup
# would otherwise point into a checkout that may be gone. For your own
# files, set them in the .env, which wins over the shell.
export HEP_CONTEXT_FILE="$hg_env_dir/site/context.md"
export HEP_MODEL_PRESETS_FILE="$hg_env_dir/site/models.json"

# Usage accounting, as in the other harnesses: after every turn hep-genesis
# runs this logger, which writes the chat's counts (model calls, tokens, tool
# names; no user, no content) to $HG_DATA_DIR/log/usage.jsonl, or where
# LOG_OUTPUT says. Set HEP_TURN_HOOK= in the .env to switch it off.
if [ -f "$hg_release/usage/log-session.py" ]; then
    export HEP_TURN_HOOK="$hg_release/venv/bin/python $hg_release/usage/log-session.py"
fi

# The record also goes to the usage log service, which adds it to the shared
# usage table (users cannot write there themselves). LOG_URL= (empty), here
# or in the .env, keeps your records in the local file only. The service
# account writes to the database directly (LOG_PG_DSN) and does not use this.
export LOG_URL="${LOG_URL-http://mu2eaigpvm01.fnal.gov:8199/usage}"

hg_status=0
if [ -x "$hg_release/bin/hep-genesis-agent" ]; then
    case ":$PATH:" in
        *":$hg_release/bin:"*) ;;
        *) export PATH="$hg_release/bin:$PATH" ;;   # only the hep-genesis commands, not the install's python
    esac
else
    echo "hep-genesis is not installed at $HEP_GENESIS_ROOT: run  . $hg_env_dir/setup.sh" >&2
    hg_status=1
fi

# The Mu2e skills of the release (and your own, in /exp/mu2e/app/users/$USER/skills,
# which win) into the workspace, where hep-genesis reads them as skills/<name>.md.
# Quick, and a no-op when the links are right. A failure costs the skills, not
# the shell: one line, and the reason in the data folder.
if [ "$hg_status" = 0 ] && [ -f "$hg_release/harness/shared/link-skills.py" ]; then
    ( umask 077 && mkdir -p "$HEP_WORKSPACE_DIR/skills" ) 2>/dev/null   # the data folder is private
    "$hg_release/venv/bin/python" "$hg_release/harness/shared/link-skills.py" "$HEP_WORKSPACE_DIR/skills" --flat \
        >/dev/null 2>"$HG_DATA_DIR/link-skills.err" \
        || echo "hep-genesis: skills not linked (see $HG_DATA_DIR/link-skills.err)" >&2
fi
unset hg_env_dir hg_release
return $hg_status 2>/dev/null || true
