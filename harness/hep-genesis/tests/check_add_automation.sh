#!/usr/bin/env bash
# hep-genesis-add-automation against a scratch data folder: a plain template
# is copied; a template with a desk spec beside it (<name>.desk.json) creates
# the desk run, asleep, and installs the watch that wakes it.
#
#   harness/hep-genesis/tests/check_add_automation.sh [PYTHON]
# PYTHON has hep-genesis installed (default ~/.virtualenvs/hep-genesis/bin/python).
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
py="${1:-$HOME/.virtualenvs/hep-genesis/bin/python}"
fails=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; fails=$((fails + 1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# A release as the command sees it: bin/, venv/bin/python, automations/.
mkdir -p "$tmp/rel/bin" "$tmp/rel/venv/bin"
cp "$here/bin/hep-genesis-add-automation" "$tmp/rel/bin/"
printf '#!/bin/sh\nexec "%s" "$@"\n' "$py" > "$tmp/rel/venv/bin/python" && chmod +x "$tmp/rel/venv/bin/python"
cp -R "$here/automations" "$tmp/rel/automations"
export HEP_PROJECTS_DIR="$tmp/projects" HEP_STAGING_DIR="$tmp/staging" HEP_WORKSPACE_DIR="$tmp/ws"
add="$tmp/rel/bin/hep-genesis-add-automation"
P="$tmp/projects"

woken() { "$py" -c 'import json,sys; print((json.load(open(sys.argv[1])).get("action") or {}).get("wake",""))' "$1" 2>/dev/null; }

list="$("$add" --list)"
[[ "$list" == *"dqm-alarm/dqm-alarms.json"* && "$list" != *".desk.json"* ]] \
  && ok "--list shows dqm-alarms.json, no desk spec" || bad "--list gave: $list"
[[ ! -d "$here/automations/dqm-desk" ]] && ok "no separate dqm-desk template" || bad "automations/dqm-desk still there"

out="$("$add" docdb-digest/docdb-daily.json 2>&1)"
cmp -s "$P/docdb-digest/watches/docdb-daily.json" "$here/automations/docdb-digest/docdb-daily.json" \
  && ok "a plain template is copied as it is" || bad "plain template not copied: $out"

out="$("$add" dqm-alarm/dqm-alarms.json dqm 2>&1)"; st=$?
w="$P/dqm/watches/dqm-alarms.json"
run="$(woken "$w")"
[[ $st == 0 && -n "$run" ]] && ok "dqm-alarms installed waking run $run" || bad "no wake action (status $st): $out"
state="$("$py" -c '
import json, sys
from hep_genesis.agent.campaign import Record
r = Record.load(sys.argv[1])
spec = json.load(open(sys.argv[2]))
print(r.workflow, r.status, r.data["spec"] == spec)' "$P/dqm/campaigns/$run" "$here/automations/dqm-alarm/dqm-alarms.desk.json" 2>&1)"
[[ "$state" == "desk waiting True" ]] && ok "the desk run is asleep with the template's desk spec" || bad "desk run: $state"
"$py" -c 'import sys; from hep_genesis.agent import watch; from pathlib import Path; watch.load_spec(Path(sys.argv[1]))' "$w" \
  && ok "the installed watch loads" || bad "installed watch does not load"

out="$("$add" dqm-alarm/dqm-alarms.json dqm 2>&1)"
n="$(ls "$P/dqm/campaigns" | wc -l | tr -d ' ')"
[[ "$(woken "$w")" == "$run" && "$n" == 1 && "$out" == *"exists already"* ]] \
  && ok "again without --force: left alone, no second desk" || bad "again: runs=$n out=$out"

mkdir -p "$P/dqm/watches/dqm-alarms" && echo '{"tick": 3}' > "$P/dqm/watches/dqm-alarms/state.json"
out="$("$add" --force dqm-alarm/dqm-alarms.json dqm 2>&1)"; st=$?
new="$(woken "$w")"
[[ $st == 0 && -n "$new" && "$new" != "$run" && "$out" == *"$run"* ]] \
  && ok "--force: a new desk $new, and the old run named" || bad "--force (status $st): $out"
[[ -f "$P/dqm/watches/dqm-alarms/state.json" ]] && ok "--force keeps the watch's state" || bad "--force lost the state folder"

echo "$fails failure(s)"
exit $((fails > 0))
