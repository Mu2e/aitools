#!/bin/bash
# Move hep-genesis on mu2e-dl-02 from its own checkout (env/, hep-genesis-agent/)
# to the aitools harness install (hg/). Run as the shift account, on dl-02:
#
#   bash cutover.sh prepare    build and check the new install; the running server is not touched
#   bash cutover.sh switch     back up, point the daq server at the new launcher, install the
#                              new start.sh; then restart the server yourself
#   bash cutover.sh rollback   put the backups of the last switch back; then restart
#
# The data folder (data/: projects, chats, watches, .env, models) stays as it
# is; switch changes only the daq entry's script path in data/servers.json
# and removes the old copy of the daq-watchdog-investigation skill (the
# release's version replaces it). The old install stays, for rollback.
set -euo pipefail
HG_BASE=${HG_BASE:-/data/archi/hep-genesis}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
AIT="$(cd "$HERE/../../../.." && pwd -P)"
OLD_LAUNCHER=$HG_BASE/hep-genesis-agent/scripts/daqpy_mcp_readonly.py
NEW_LAUNCHER=$HG_BASE/hg/current/site/daqpy_mcp_readonly.py
SKILL_COPY=$HG_BASE/data/workspace/skills/daq-watchdog-investigation.md
STAMP=$(date +%Y%m%d-%H%M%S)
say() { echo "[cutover] $*"; }
die() { echo "[cutover] ERROR: $*" >&2; exit 1; }

prepare() {
  say "aitools: $AIT on $(git -C "$AIT" rev-parse --abbrev-ref HEAD) $(git -C "$AIT" rev-parse --short HEAD)"
  [[ -z "$(git -C "$AIT" status --porcelain 2>/dev/null)" ]] || die "$AIT has uncommitted changes"
  if [[ -d $HG_BASE/env/pi ]]; then
    say "copying the coding agent's download env/pi -> hg/pi"
    mkdir -p "$HG_BASE/hg/pi" && cp -a "$HG_BASE/env/pi/." "$HG_BASE/hg/pi/"
  fi
  say "installing (a few minutes: the web UI is built)"
  PATH="$HG_BASE/env/bin:$PATH" NVM_DIR=$HG_BASE/nvm UV_CACHE_DIR=$HG_BASE/hg/uv-cache \
    bash "$AIT/harness/hep-genesis/install.sh" "$HG_BASE/hg"
  say "checking the install"
  bash "$AIT/harness/hep-genesis/tests/check_install.sh" "$HG_BASE/hg"
  if [[ -f $SKILL_COPY && ! -L $SKILL_COPY ]]; then
    say "the old skill copy against the release's (switch removes the copy):"
    diff "$SKILL_COPY" "$HG_BASE/hg/current/skills/daq-watchdog-investigation/SKILL.md" || true
  fi
  say "hep-genesis processes running now:"
  ps -eo pid,etime,args | grep -E "hep_genesis|hep-genesis" | grep -v grep | cut -c1-150 || true
  say "before switch: delete the dqm-desk-test project in the web UI (it stops its watch),"
  say "and kill any chat process above that has hung for days."
}

switch() {
  [[ -x $HG_BASE/hg/current/bin/hep-genesis-web ]] || die "no install at $HG_BASE/hg: run prepare first"
  [[ -f $NEW_LAUNCHER ]] || die "no $NEW_LAUNCHER in the install"
  # Once only: a second switch would back up the switched files, and a
  # rollback would then "restore" those. Upgrades are install.sh and a restart.
  if cmp -s "$HERE/start.sh" "$HG_BASE/start.sh" || grep -qF "$NEW_LAUNCHER" "$HG_BASE/data/servers.json"; then
    die "switched already (start.sh or servers.json is the new one); to upgrade, run install.sh and restart"
  fi
  say "backups: *.bak-cutover-$STAMP"
  echo "$STAMP" > "$HG_BASE/.cutover-stamp"      # what rollback restores
  cp -p "$HG_BASE/start.sh" "$HG_BASE/start.sh.bak-cutover-$STAMP"
  cp -p "$HG_BASE/data/servers.json" "$HG_BASE/data/servers.json.bak-cutover-$STAMP"
  [[ -f $SKILL_COPY && ! -L $SKILL_COPY ]] && cp -p "$SKILL_COPY" "$SKILL_COPY.bak-cutover-$STAMP"
  say "the daq server's script -> $NEW_LAUNCHER"
  python3 - "$HG_BASE/data/servers.json" "$OLD_LAUNCHER" "$NEW_LAUNCHER" <<'PY'
import json, os, sys, tempfile
path, old, new = sys.argv[1:]
doc = json.load(open(path))
daq = [s for s in doc.get("servers", []) if s.get("name") == "daq"]
if len(daq) != 1:
    sys.exit(f"{path}: {len(daq)} servers named daq, not one")
args = daq[0].get("args") or []
if new in args:
    print(f"  already {new}")
    sys.exit(0)
if old not in args:
    sys.exit(f"{path}: the daq server's args do not name {old}: {args}")
args[args.index(old)] = new
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
with os.fdopen(fd, "w") as fh:
    json.dump(doc, fh, indent=2)
    fh.write("\n")
os.chmod(tmp, os.stat(path).st_mode & 0o777)
os.replace(tmp, path)
PY
  if [[ -f $SKILL_COPY && ! -L $SKILL_COPY ]]; then
    say "removing the old skill copy (the release's links in at the next start)"
    rm "$SKILL_COPY"
  fi
  say "installing the new start.sh"
  cp "$HERE/start.sh" "$HG_BASE/start.sh" && chmod 755 "$HG_BASE/start.sh"
  mkdir -p "$HG_BASE/hg/pi" "$HOME/.hep-genesis"
  ln -sfn "$HG_BASE/hg/pi" "$HOME/.hep-genesis/pi"
  say "done. Now restart: in tmux session hep-genesis, Ctrl-C the server and run $HG_BASE/start.sh"
  say "(to undo: bash $0 rollback, then restart)"
}

rollback() {
  local f b stamp
  [[ -f $HG_BASE/.cutover-stamp ]] || die "no $HG_BASE/.cutover-stamp: switch has not run"
  stamp=$(cat "$HG_BASE/.cutover-stamp")
  say "restoring the backups of the switch at $stamp"
  for f in "$HG_BASE/start.sh" "$HG_BASE/data/servers.json" "$SKILL_COPY"; do
    b="$f.bak-cutover-$stamp"
    if [[ -f $b ]]; then
      say "restoring $f from ${b##*/}"
      if [[ -L $f ]]; then rm -f "$f"; fi   # a skill link into the release: never write through it
      cp -p "$b" "$f"
    fi
  done
  ln -sfn "$HG_BASE/env/pi" "$HOME/.hep-genesis/pi"
  say "done. Now restart: in tmux session hep-genesis, Ctrl-C the server and run $HG_BASE/start.sh"
}

case "${1:-}" in
  prepare) prepare ;;
  switch) switch ;;
  rollback) rollback ;;
  *) sed -n '2,/^$/s/^# \{0,1\}//p' "$0" >&2; exit 2 ;;
esac
