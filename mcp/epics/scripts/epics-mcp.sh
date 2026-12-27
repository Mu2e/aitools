#!/usr/bin/env bash
set -euo pipefail

# --- Server-side environment setup -----------------------------------------
# Placeholder for anything epics-mcp needs loaded on the host before it can
# run, same slot the other servers' wrappers reserve. epics-mcp has none: it
# reads the database through Query Engine over plain HTTPS using only the
# Python standard library, so no mu2e/cvmfs offline-software environment is
# needed.
# -----------------------------------------------------------------------------

# Installed by `uv pip install` as a sibling of the `epics-mcp` console script
# (the [tool.setuptools] script-files mechanism), so this resolves regardless
# of which release's venv it's running from.
exec "$(dirname "$0")/epics-mcp" "$@"
