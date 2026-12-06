#!/bin/bash
# hep-genesis on mu2e-worker-01 (shift account), from nothing: the install
# with the online settings (install.sh --site online), its data folder, and
# two systemd --user services: the automations and the web UI.
#
#   bash install.sh install              build or upgrade; registers the services, starts nothing
#   bash install.sh settings-from-dl-02  copy the model settings and the offline token from the
#                                        deployment on mu2e-dl-02 (.env, models.json, mikey_token)
#   bash install.sh start                enable and (re)start both services
#   bash install.sh status
#
# Everything lives under $HG_BASE (default ~/ots_ops/hep-genesis; /home,
# because /scratch_local is mounted noexec):
#   hg/     the install (releases/, current)      data/   projects, chats, .env, servers.json
#   nvm/    node, for building the web UI
#
# The MCP servers come from two registries (sites/online/site/servers.json):
# the online one on this machine (daq, dcs, slack; token
# ~/.secrets/mikey_key_online) and the offline one on mu2eaigpvm01 (kb, dqm,
# ecl, runs, ...; token ~/.secrets/mikey_key_offline). Nothing here needs
# setup_ots.sh. Coding tasks are off (the units set HEP_CODING=0).
#
# The web UI listens on 127.0.0.1:$WEB_PORT with a token; the link is in
#   journalctl --user -u hep-genesis-web -o cat | grep token
# and it is reached with  ssh -L 8110:localhost:8110 mu2e-worker-01.
#
# hep-genesis-agent is a private repository: `install` must run where git can
# reach it (an ssh agent with your GitHub key), or with HEP_GENESIS_REPO
# naming a local clone.
set -euo pipefail
HG_BASE=${HG_BASE:-$HOME/ots_ops/hep-genesis}
WEB_PORT=${WEB_PORT:-8110}
DL02_DATA=${DL02_DATA:-mu2e-dl-02:/data/archi/hep-genesis/data}
OFFLINE_TOKEN=$HOME/.secrets/mikey_key_offline
ONLINE_TOKEN=$HOME/.secrets/mikey_key_online
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
HARNESS="$(cd "$HERE/../.." && pwd -P)"
DATA=$HG_BASE/data
UNITS="hep-genesis-automations hep-genesis-web"
say() { echo "[worker-01] $*"; }
die() { echo "[worker-01] ERROR: $*" >&2; exit 1; }

this_host() {
  [[ "$(hostname -s)" == mu2e-worker-01 ]] || die "this is $(hostname -s), not mu2e-worker-01"
}

install() {
  this_host
  mkdir -p "$HG_BASE/hg" "$HG_BASE/nvm"
  export NVM_DIR=$HG_BASE/nvm UV_CACHE_DIR=$HG_BASE/hg/uv-cache   # not /tmp: its cleanup breaks cached packages
  export PATH="$HOME/.local/bin:$PATH"                             # uv
  if [[ ! -s $NVM_DIR/nvm.sh ]]; then
    say "installing nvm into $NVM_DIR"
    curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | PROFILE=/dev/null bash >/dev/null
  fi
  set +u; . "$NVM_DIR/nvm.sh" >/dev/null
  nvm use 22 >/dev/null 2>&1 || { say "installing node 22"; nvm install 22 >/dev/null; }
  set -u

  say "installing hep-genesis with the online settings (a few minutes: the web UI is built)"
  bash "$HARNESS/install.sh" "$HG_BASE/hg" --site online
  bash "$HARNESS/tests/check_install.sh" "$HG_BASE/hg"

  ( umask 077; mkdir -p "$DATA" )
  chmod 700 "$DATA"
  if [[ ! -e $DATA/.env ]]; then
    ( umask 077; cp "$HG_BASE/hg/current/site/env.template" "$DATA/.env" )
    say "created $DATA/.env (default model; for the dl-02 settings: bash $0 settings-from-dl-02)"
  fi

  say "registering the services (port $WEB_PORT)"
  "$HG_BASE/hg/current/systemd/install-unit.sh" --data-dir "$DATA" --env-file "$DATA/.env" --web-port "$WEB_PORT"
  # The services run with HOME=<data>/home: the server list's ~/.secrets must
  # be the account's there too.
  ln -sfn "$HOME/.secrets" "$DATA/home/.secrets"
  # ~/.config/systemd/user is on the shared /home: without this the services
  # would start on every machine the account logs in to.
  local unit
  for unit in $UNITS; do
    mkdir -p "$HOME/.config/systemd/user/$unit.service.d"
    printf '[Unit]\nConditionHost=%s\n' "$(hostname -f)" > "$HOME/.config/systemd/user/$unit.service.d/host.conf"
  done
  systemctl --user daemon-reload

  say "the DAQ automation (left alone when it is there already)"
  HEP_PROJECTS_DIR=$DATA/projects "$HG_BASE/hg/current/bin/hep-genesis-add-automation" daq/daq-events.json

  [[ -s $ONLINE_TOKEN ]] || say "NOTE: no $ONLINE_TOKEN: daq, dcs and slack will refuse (see daqpy deploy/worker-01-install.md, step 5)"
  [[ -s $OFFLINE_TOKEN ]] || say "NOTE: no $OFFLINE_TOKEN: the offline servers will refuse (bash $0 settings-from-dl-02)"
  say "done. Start or restart: bash $0 start"
}

settings_from_dl02() {
  this_host
  [[ -d $DATA ]] || die "no $DATA: run install first"
  local stamp name
  stamp=$(date +%Y%m%d-%H%M%S)
  for name in .env models.json; do
    [[ ! -e $DATA/$name ]] || cp -p "$DATA/$name" "$DATA/$name.bak-$stamp"
    scp -q -p "$DL02_DATA/$name" "$DATA/$name"
    chmod 600 "$DATA/$name"
    say "copied $name (the one before: $name.bak-$stamp)"
  done
  if [[ ! -s $OFFLINE_TOKEN ]]; then
    scp -q "$DL02_DATA/mikey_token" "$OFFLINE_TOKEN"
    chmod 600 "$OFFLINE_TOKEN"
    say "copied the offline token to $OFFLINE_TOKEN"
  fi
  if grep -Eq '^[[:space:]]*(export[[:space:]]+)?HEP_CODING=' "$DATA/.env"; then
    say "NOTE: the copied .env sets HEP_CODING: remove that line (the services run without coding tasks)"
  fi
  say "done. Restart: bash $0 start"
}

start() {
  this_host
  # shellcheck disable=SC2086
  systemctl --user enable $UNITS
  # shellcheck disable=SC2086
  systemctl --user restart $UNITS
  status
  say "web UI: ssh -L $WEB_PORT:localhost:$WEB_PORT $(hostname -f), then the link from"
  say "  journalctl --user -u hep-genesis-web -o cat | grep -i token | tail -1"
}

status() {
  # shellcheck disable=SC2086
  systemctl --user --no-pager --lines=0 status $UNITS || true
  cat "$HG_BASE/hg/current/VERSION" 2>/dev/null || true
}

case "${1:-}" in
  install) install ;;
  settings-from-dl-02) settings_from_dl02 ;;
  start) start ;;
  status) status ;;
  *) sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//p}' "$0" >&2; exit 2 ;;
esac
