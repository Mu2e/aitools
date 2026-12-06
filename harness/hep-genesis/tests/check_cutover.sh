#!/usr/bin/env bash
# cutover.sh and start.sh of mu2e-dl-02, on a fake dl-02 tree in a temp dir:
# switch then rollback gives back the same files; a second switch is refused
# and leaves rollback to the originals; rollback without a skill copy still
# finishes; start.sh --update does not start a server.
#
#   harness/hep-genesis/tests/check_cutover.sh
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../hosts/mu2e-dl-02" && pwd -P)"
fails=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; fails=$((fails + 1)); }
root="$(mktemp -d)"
trap 'chmod -R u+w "$root"; rm -rf "$root"' EXIT

fake() {  # a fresh fake dl-02 in $root/$1; with "noskill", no copied skill
  local F="$root/$1"
  mkdir -p "$F/hg/current/bin" "$F/hg/current/site" "$F/hg/current/skills/daq-watchdog-investigation" \
           "$F/data/workspace/skills" "$F/env/pi" "$F/home/.hep-genesis"
  touch "$F/hg/current/site/daqpy_mcp_readonly.py"
  printf '#!/bin/sh\n' > "$F/hg/current/bin/hep-genesis-web"; chmod +x "$F/hg/current/bin/hep-genesis-web"
  echo "old start" > "$F/start.sh"
  echo "release skill" > "$F/hg/current/skills/daq-watchdog-investigation/SKILL.md"
  chmod a-w "$F/hg/current/skills/daq-watchdog-investigation/SKILL.md"
  [[ "${2:-}" == noskill ]] || echo "old skill" > "$F/data/workspace/skills/daq-watchdog-investigation.md"
  ln -s "$F/env/pi" "$F/home/.hep-genesis/pi"
  cat > "$F/data/servers.json" <<J
{"version": 1, "servers": [{"name": "dcs", "transport": "stdio", "command": "/x/dcs"},
 {"name": "daq", "transport": "stdio", "command": "/x/python", "args": ["-I", "$F/hep-genesis-agent/scripts/daqpy_mcp_readonly.py"]}]}
J
  chmod 600 "$F/data/servers.json"
  mkdir -p "$F/orig"
  cp -p "$F/start.sh" "$F/data/servers.json" "$F/orig/"
  [[ "${2:-}" == noskill ]] || cp -p "$F/data/workspace/skills/daq-watchdog-investigation.md" "$F/orig/"
}
cut() { local F="$root/$1"; shift; HG_BASE="$F" HOME="$F/home" bash "$here/cutover.sh" "$@" >"$F/out" 2>&1; }
same_as_orig() {
  local F="$root/$1"
  cmp -s "$F/orig/start.sh" "$F/start.sh" && cmp -s "$F/orig/servers.json" "$F/data/servers.json"
}

fake a
cut a switch && ok "switch" || bad "switch failed: $(cat "$root/a/out")"
grep -q "hg/current/site/daqpy_mcp_readonly.py" "$root/a/data/servers.json" && ok "daq points at the release's launcher" || bad "daq launcher not switched"
ln -sfn "$root/a/hg/current/skills/daq-watchdog-investigation/SKILL.md" "$root/a/data/workspace/skills/daq-watchdog-investigation.md"  # as the restart links it
cut a rollback && ok "rollback" || bad "rollback failed: $(cat "$root/a/out")"
same_as_orig a && cmp -s "$root/a/orig/daq-watchdog-investigation.md" "$root/a/data/workspace/skills/daq-watchdog-investigation.md" \
  && ok "rollback restores the same files" || bad "rollback did not restore the originals"
[[ "$(readlink "$root/a/home/.hep-genesis/pi")" == "$root/a/env/pi" ]] && ok "pi points back at env/pi" || bad "pi not relinked"

fake b
cut b switch
sleep 1
if cut b switch; then bad "a second switch was not refused"; else ok "a second switch is refused"; fi
cut b rollback
same_as_orig b && ok "after two switches, rollback restores the originals" || bad "after two switches, rollback restored the switched files"

fake c noskill
cut c switch
cut c rollback && ok "rollback without a skill copy finishes" || bad "rollback without a skill copy failed: $(cat "$root/c/out")"
same_as_orig c && [[ "$(readlink "$root/c/home/.hep-genesis/pi")" == "$root/c/env/pi" ]] \
  && ok "and restores start.sh, servers.json and pi" || bad "and did not restore everything"

out="$(HG_BASE="$root/a" HOME="$root/a/home" bash "$here/start.sh" --update 2>&1)"; rc=$?
[[ $rc -ne 0 && "$out" == *install.sh* ]] && ok "start.sh --update says how to upgrade and starts nothing" \
  || bad "start.sh --update gave rc=$rc: $out"

echo "$fails failure(s)"
exit $((fails > 0))
