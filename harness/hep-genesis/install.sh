#!/usr/bin/env bash
# Install hep-genesis (Mu2e/hep-genesis-agent, at the commit pinned in
# hep-genesis.pin) under DEST, for users or for the mu2eai service:
#
#   harness/hep-genesis/install.sh DEST [--ref REF] [--site NAME] [--no-ui] [--keep N]
#   harness/hep-genesis/install.sh DEST --src CHECKOUT      (to develop hep-genesis)
#
#   DEST/releases/<release>/  src/      the checkout (no .git), with the built web UI
#                             venv/     Python environment (uv)
#                             bin/      hep-genesis-agent, -web, -service, hep-genesis-watch,
#                                       hep-genesis-add-automation
#                             site/ automations/ systemd/ env.sh     from this folder
#                             skills/   aitools skills/ (read-only files)
#                             harness/shared/   link-skills.py + skills.conf
#                             usage/    the usage logger (log-session.py)
#                             VERSION   hep-genesis commit + aitools commit
#   DEST/current              -> the release just installed
#
# <release> names what the release was built from: the hep-genesis commit,
# the last aitools commit that changed this folder (its files go into the
# release: site/, automations/, systemd/, the logger), and "-noui" without
# the web UI. Asking again for one
# that is there makes it current without building; a change of either
# commit, or of --no-ui, is a new release. With uncommitted changes in this
# folder the name ends in "-local" and it is built again every time.
#   DEST/python/              the Python uv downloaded (shared by the releases)
#   DEST/bin/uv               uv itself (copied from PATH, or downloaded)
#
# Users of a shared install then `source DEST/current/env.sh`; for your own,
# setup.sh calls this for you. The service runs DEST/current/bin
# through the units of systemd/install-unit.sh. Rolling back is repointing
# DEST/current at an older release (and restarting the units).
#
# Needs: git with read access to the repository (it is private), and for
# the web UI node >= 20 with npm (on PATH, or an nvm under $NVM_DIR). --no-ui
# skips the UI: enough for a service that only runs automations.
#
#   --ref REF    install this commit/branch/tag instead of the pinned one
#   --src DIR    a development install: the release "dev" runs your own
#                checkout of hep-genesis-agent at DIR, as it is (a link, not a
#                copy), with the Mu2e settings of this folder. Backend edits
#                count at the next start. The web UI is the one built in the
#                checkout (scripts/build_mu2e_web.sh there); nothing is built
#                here. Run again after a change of the checkout's Python
#                dependencies, or of this folder. Without --src, DEST/current
#                goes back to a pinned release.
#   --site NAME  the settings of another deployment on top of site/ and
#                automations/: the files of sites/NAME/site/ and
#                sites/NAME/automations/ replace or add to them, and
#                sites/NAME/site/context-add.md is added to the end of
#                context.md. The release's name ends in "-NAME". There is
#                one: online (the MC-2 machines: the online MCP registry on
#                mu2e-worker-01 next to the offline one).
#   --keep N     releases to keep (default 2: this one and one to roll back to)
#
# Environment: HEP_GENESIS_REPO overrides the pin's repository URL. The pin
# uses ssh (git@github.com:...); when that fails, the same repository is
# tried over https, which works with `gh auth setup-git`.
# UV_CACHE_DIR defaults to /tmp/$USER/uv-cache.

set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

usage() { sed -n '2,/^$/s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2; exit 2; }

dest="" ref="" ui=1 keep=2 src="" site=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage ;;
    --ref) ref="${2:?--ref needs a value}"; shift 2 ;;
    --src) src="${2:?--src needs a folder}"; shift 2 ;;
    --site) site="${2:?--site needs a name}"; shift 2 ;;
    --keep) keep="${2:?--keep needs a number}"; shift 2 ;;
    --no-ui) ui=0; shift ;;
    -*) echo "unknown option $1" >&2; usage ;;
    *) [[ -z "$dest" ]] || usage; dest="$1"; shift ;;
  esac
done
[[ -n "$dest" ]] || usage
if [[ -n "$site" ]]; then
  [[ "$site" =~ ^[a-z0-9][a-z0-9-]*$ && -d "$here/sites/$site" ]] \
    || { echo "ERROR: no site '$site' (there is: $(ls "$here/sites" 2>/dev/null | tr '\n' ' '))" >&2; exit 2; }
fi
if [[ -n "$src" ]]; then
  [[ -z "$ref" ]] || { echo "ERROR: --src and --ref do not go together" >&2; exit 2; }
  [[ -f "$src/backend/pyproject.toml" ]] || { echo "ERROR: $src is not a hep-genesis-agent checkout (no backend/pyproject.toml)" >&2; exit 2; }
  src="$(cd "$src" && pwd -P)"
fi

pin() { sed -n "s/^$1=//p" "$here/hep-genesis.pin"; }
repo="${HEP_GENESIS_REPO:-$(pin repo)}"
ref="${ref:-$(pin ref)}"
[[ -n "$repo" && -n "$ref" ]] || { echo "ERROR: no repo/ref (see $here/hep-genesis.pin)" >&2; exit 2; }

command -v git >/dev/null 2>&1 || { echo "ERROR: git not found on PATH" >&2; exit 2; }

umask 022                                       # the install is read by other accounts
mkdir -p "$dest"
dest="$(cd "$dest" && pwd -P)"
export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/$USER/uv-cache}"
export UV_LINK_MODE=copy                        # cache and venv are on different filesystems
export UV_PYTHON_INSTALL_DIR="$dest/python"     # not ~/.local: other users (and the service) must reach it

# uv, kept in DEST/bin rather than ~/.local/bin (the NAS home): the one on
# PATH if there is one, else Astral's installer (as kb-mcp's setup does).
mkdir -p "$dest/bin"
if [[ ! -x "$dest/bin/uv" ]]; then
  if have="$(command -v uv 2>/dev/null)" && cp "$have" "$dest/bin/uv" 2>/dev/null; then
    chmod 755 "$dest/bin/uv"
  else
    echo "Installing uv into $dest/bin"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$dest/bin" INSTALLER_NO_MODIFY_PATH=1 sh >/dev/null
  fi
fi
[[ -x "$dest/bin/uv" ]] || { echo "ERROR: no uv in $dest/bin (install it there, or put uv on PATH)" >&2; exit 2; }
export PATH="$dest/bin:$PATH"

# The aitools commit this folder is at: part of the release's name, and in
# its VERSION. A deployed copy of the harness has no .git: deploy.sh wrote
# the commit to harness/VERSION. Not known, or with uncommitted changes in
# this folder: "local", which is never taken for an earlier build.
aitools="$(git -C "$here" rev-parse --short=10 HEAD 2>/dev/null || true)"
[[ -n "$aitools" ]] || aitools="$(head -c 10 "$here/../VERSION" 2>/dev/null || true)"
# For the name: the last commit that changed what goes into a release, so
# that unrelated aitools commits do not make a new one.
aitools_id="$(git -C "$here" log -1 --format=%h --abbrev=7 -- "$here" "$here/../usage/usage_record.py" 2>/dev/null || true)"
aitools_id="${aitools_id:-${aitools:0:7}}"
if [[ -z "$aitools" ]]; then
  aitools="unknown"; aitools_id="local"
elif [[ -n "$(git -C "$here" status --porcelain -- "$here" 2>/dev/null)" ]]; then
  aitools="$aitools+local"; aitools_id="$aitools_id-local"
fi

tmp="$(mktemp -d "$dest/.install.XXXXXX")"
release="" done_ok=0
cleanup() {
  rm -rf "$tmp"
  # A release that did not finish is removed, so the next try starts clean.
  if [[ "$done_ok" != 1 && -n "$release" && -d "$release" ]]; then
    echo "Removing the unfinished release $release" >&2
    rm -rf "$release"
  fi
}
trap cleanup EXIT

if [[ -n "$src" ]]; then
  echo "[1/5] Development install of $src"
  commit="dev $(git -C "$src" rev-parse --short=10 HEAD 2>/dev/null || echo unknown)"
  [[ -z "$(git -C "$src" status --porcelain 2>/dev/null)" ]] || commit="$commit+local"
  commit="$commit $src"
  short="dev"
  release="$dest/releases/dev"
  mkdir -p "$dest/releases"
  rm -rf "$release"                              # src in it is a link: the checkout is not touched
  mkdir "$release"
  ln -s "$src" "$release/src"
  if [[ -f "$src/desktop/out/web/index.html" ]]; then
    echo "[2/5] The web UI is the one built in the checkout"
  else
    echo "[2/5] No built web UI in the checkout: hep-genesis-web needs  $src/scripts/build_mu2e_web.sh"
  fi
else
  echo "[1/5] Fetching $ref from $repo"
  git init -q "$tmp/src"
  git -C "$tmp/src" remote add origin "$repo"
  fetched=0
  if git -C "$tmp/src" fetch -q --depth 1 origin "$ref"; then
    fetched=1
  elif [[ "$repo" == git@github.com:* ]]; then
    # No ssh key on GitHub from this machine: the same repository over https,
    # which works with the gh CLI logged in (`gh auth setup-git`). Never asks
    # for a password: that would hang a sourced setup.sh.
    https="https://github.com/${repo#git@github.com:}"
    echo "      ssh did not work; trying $https"
    git -C "$tmp/src" remote set-url origin "$https"
    GIT_TERMINAL_PROMPT=0 git -C "$tmp/src" fetch -q --depth 1 origin "$ref" && fetched=1
  fi
  if [[ "$fetched" != 1 ]]; then
    echo "ERROR: could not fetch $ref from $repo" >&2
    echo "       The repository is private: git must show GitHub who you are (a member of the Mu2e" >&2
    echo "       organization). Either an ssh key registered on GitHub (test: ssh -T git@github.com)," >&2
    echo "       or the gh CLI:  gh auth login && gh auth setup-git" >&2
    exit 1
  fi
  git -C "$tmp/src" checkout -q --detach FETCH_HEAD
  commit="$(git -C "$tmp/src" rev-parse HEAD)"
  short="${commit:0:10}-${aitools_id}"
  [[ "$ui" == 1 ]] || short="$short-noui"
  [[ -z "$site" ]] || short="$short-$site"
  rm -rf "$tmp/src/.git"

  if [[ -e "$dest/releases/$short" && "$aitools_id" != *local ]]; then
    # Built before from the same two commits: make it the current one (back
    # from a development install, or from a roll-back). Nothing is rebuilt.
    ln -sfn "releases/$short" "$dest/current"
    echo "      $short is installed already: $dest/current -> releases/$short"
    echo "      To build it again, remove $dest/releases/$short first (not while something runs from it)."
    exit 0
  fi
  if [[ -e "$dest/releases/$short" ]]; then
    echo "      this folder has uncommitted changes: building $short again"
    rm -rf "$dest/releases/$short"
  fi
  release="$dest/releases/$short"
  mkdir -p "$dest/releases"
  mv "$tmp/src" "$tmp/release-src"
  mkdir "$release"
  mv "$tmp/release-src" "$release/src"

  if [[ "$ui" == 1 ]]; then
    echo "[2/5] Building the web UI"
    node_major() { node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0; }
    if [[ "$(node_major)" -lt 20 ]]; then          # none, or the system's old one: try nvm
      export NVM_DIR="${NVM_DIR:-/exp/mu2e/app/users/$USER/.nvm}"
      if [[ -s "$NVM_DIR/nvm.sh" ]]; then
        set +u; . "$NVM_DIR/nvm.sh" >/dev/null; nvm use 22 >/dev/null 2>&1 || nvm use node >/dev/null 2>&1 || true; set -u
      fi
    fi
    if [[ "$(node_major)" -lt 20 ]] || ! command -v npm >/dev/null 2>&1; then
      echo "ERROR: the web UI needs node >= 20 with npm (found: $(node --version 2>/dev/null || echo none))." >&2
      echo "       Install one (nvm), set NVM_DIR, or pass --no-ui." >&2
      exit 2
    fi
    echo "      node $(node --version)"
    ( cd "$release/src/desktop"
      ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm ci --no-audit --no-fund >"$tmp/npm.log" 2>&1 \
        && npm run build:web >>"$tmp/npm.log" 2>&1 ) || { tail -40 "$tmp/npm.log" >&2; echo "ERROR: the web UI build failed" >&2; exit 1; }
    rm -rf "$release/src/desktop/node_modules"    # ~1 GB, only needed to build
    [[ -f "$release/src/desktop/out/web/index.html" ]] || { echo "ERROR: no built UI in desktop/out/web" >&2; exit 1; }
  else
    echo "[2/5] Skipping the web UI (--no-ui)"
  fi
fi

echo "[3/5] Python environment: $release/venv"
uv venv -q "$release/venv" --python 3.12
# Editable, from the release's own checkout: the package finds the built UI
# and its bundled files by their place in the source tree. The checkout is
# never edited after this.
# A development install names the checkout itself, not the link to it.
uv pip install -q --python "$release/venv/bin/python" -e "${src:-$release/src}/backend[all]" \
  --constraint "$here/site/constraints.txt"

# For the usage logger's Postgres output (LOG_PG_DSN); without it the logger
# still writes its jsonl file.
uv pip install -q --python "$release/venv/bin/python" "psycopg[binary]" \
  || echo "      NOTE: psycopg not installed: usage records go to the jsonl file only"

echo "[4/5] Site files and commands"
cp -r "$here/site" "$here/automations" "$here/systemd" "$release/"
if [[ -n "$site" ]]; then
  echo "      with the settings of site $site"
  [[ ! -d "$here/sites/$site/site" ]] || cp -r "$here/sites/$site/site/." "$release/site/"
  [[ ! -d "$here/sites/$site/automations" ]] || cp -r "$here/sites/$site/automations/." "$release/automations/"
  if [[ -f "$release/site/context-add.md" ]]; then
    cat "$release/site/context-add.md" >> "$release/site/context.md"
    rm "$release/site/context-add.md"
  fi
fi
# The Mu2e skills (aitools skills/), and the linker that puts them in a
# workspace (env.sh and the units run it). skills.conf's "../../skills" is
# then the release's own copy.
cp -r "$here/../../skills" "$release/skills"
mkdir -p "$release/harness/shared"
cp "$here/../shared/link-skills.py" "$here/../shared/skills.conf" "$release/harness/shared/"
# The usage logger (hep-genesis runs it after every turn: HEP_TURN_HOOK) with
# the record format it shares with the other harnesses.
mkdir "$release/usage"
cp "$here/log-session.py" "$here/../usage/usage_record.py" "$release/usage/"
cp "$here/env.sh" "$release/env.sh"
mkdir "$release/bin"
for cmd in hep-genesis-agent hep-genesis-web hep-genesis-service; do
  ln -s "../venv/bin/$cmd" "$release/bin/$cmd"
done
cp "$here/bin/hep-genesis-watch" "$here/bin/hep-genesis-add-automation" "$release/bin/"
chmod 755 "$release/bin/hep-genesis-watch" "$release/bin/hep-genesis-add-automation"
# Readable by other accounts whatever the modes in the aitools checkout were.
chmod -R u+rwX,go+rX,go-w "$release/site" "$release/automations" "$release/systemd" "$release/env.sh" "$release/bin" "$release/usage" \
  "$release/skills" "$release/harness"
# Skill files read-only: one edited through a workspace link would change the
# release, and be lost with it. Folders stay writable, so the release can be removed.
find "$release/skills" -type f -exec chmod a-w {} +
printf 'hep-genesis %s\naitools %s\ninstalled %s\n' "$commit" "$aitools" "$(date -u +%Y-%m-%dT%H:%MZ)" > "$release/VERSION"
[[ -z "$site" ]] || echo "site $site" >> "$release/VERSION"
"$release/bin/hep-genesis-agent" --help >/dev/null   # the install imports and runs

echo "[5/5] $dest/current -> releases/$short"
ln -sfn "releases/$short" "$dest/current"
done_ok=1
# Old releases: keep the newest $keep (never the one current points at, never
# a development install; installing that one removes nothing).
[[ -n "$src" ]] || ls -1dt "$dest"/releases/*/ | grep -v '/releases/dev/$' | tail -n "+$((keep + 1))" | while read -r old; do
  old="${old%/}"
  [[ "$old" == "$release" ]] && continue
  echo "      removing old release ${old##*/}"
  rm -rf "$old"
done

echo
echo "Done: $(du -sh "$release" 2>/dev/null | cut -f1) in $release"
echo "Use it:   source $dest/current/env.sh"
echo "Service:  $dest/current/systemd/install-unit.sh --help"
