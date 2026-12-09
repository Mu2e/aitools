#!/usr/bin/env bash
# Check an install made by install.sh: the release carries the Mu2e skills
# (read-only) and the linker, and sourcing its env.sh links them into a
# data folder's workspace, quietly, also when it cannot.
#
#   harness/hep-genesis/tests/check_install.sh DEST       (DEST as given to install.sh)
set -uo pipefail
dest="$(cd "${1:?usage: check_install.sh DEST}" && pwd -P)"
cur="$dest/current"
fails=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; fails=$((fails + 1)); }

skill="$cur/skills/offline-dqm-alarm-investigation/SKILL.md"
[[ -f "$skill" ]] && ok "release has $skill" || bad "no $skill"
[[ -f "$skill" && ! -w "$skill" ]] && ok "skill files are read-only" || bad "skill files are writable (or missing)"
[[ -f "$cur/harness/shared/link-skills.py" && -f "$cur/harness/shared/skills.conf" ]] \
  && ok "release has the linker and skills.conf" || bad "no linker or skills.conf in the release"

data="$(mktemp -d)"
trap 'chmod -R u+w "$data" 2>/dev/null; rm -rf "$data"' EXIT
(
  fails=0
  export HG_DATA_DIR="$data" HEP_GENESIS_ROOT="$dest"
  err="$(source "$cur/env.sh" 2>&1 >/dev/null)"
  ws="$data/workspace/skills"
  [[ -L "$ws/offline-dqm-alarm-investigation.md" ]] && ok "env.sh linked the skills into $ws" || bad "no link $ws/offline-dqm-alarm-investigation.md (stderr: $err)"
  n="$(HEP_WORKSPACE_DIR="$data/workspace" "$cur/venv/bin/python" -c 'from hep_genesis.agent import workspace; print(len(workspace.workspace_skills()))')"
  [[ "$n" -ge 18 ]] && ok "hep-genesis reads $n skills" || bad "hep-genesis reads $n skills, not >= 18"
  err="$(source "$cur/env.sh" 2>&1 >/dev/null)"
  [[ -z "$err" ]] && ok "sourcing again is quiet" || bad "sourcing again printed: $err"
  chmod a-w "$ws"
  err="$(source "$cur/env.sh" 2>&1 >/dev/null; echo "status=$?")"
  if [[ "$err" == *"status=0" && "$(grep -c . <<<"$err")" == 2 && "$err" == *"skills not linked"* ]]; then
    ok "a read-only workspace: one line, status 0"
  else
    bad "a read-only workspace gave: $err"
  fi
  exit "$fails"
) || fails=$((fails + $?))
echo "$fails failure(s)"
exit $((fails > 0))
