# hep-genesis for the online (MC-2) machines

The usual install and the usual service units, with `--site online`. As the
shift account, on the machine that runs it (mu2e-worker-01):

```bash
B=~/agent/hep-genesis          # hg/ the install, nvm/ node (on /home: /scratch_local is noexec)
D=/scratch_local/mu2e/hep-genesis-data   # chats and settings: local disk, not backed up
A=~/agent/aitools/harness/hep-genesis
export NVM_DIR=$B/nvm UV_CACHE_DIR=$B/hg/uv-cache PATH=$HOME/.local/bin:$PATH

# once: node, to build the web UI (nvm's own installer, from github.com/nvm-sh/nvm)
mkdir -p $NVM_DIR
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | PROFILE=/dev/null bash
. $NVM_DIR/nvm.sh && nvm install 22

# install or upgrade (hep-genesis-agent is private: git needs your GitHub key)
bash $A/install.sh $B/hg --site online

# once: the data folder and its settings
mkdir -p $D && chmod 700 $D
cp $B/hg/current/site/env.template $D/.env && chmod 600 $D/.env
#   or the ones of the dl-02 deployment:
#   scp mu2e-dl-02:/data/archi/hep-genesis/data/{.env,models.json} $D/ && chmod 600 $D/.env $D/models.json
#   scp mu2e-dl-02:/data/archi/hep-genesis/data/mikey_token ~/.secrets/mikey_key_offline && chmod 600 ~/.secrets/mikey_key_offline

# once: the lines this deployment adds to $D/.env
#   HEP_WEB_ADMIN_PASSWORD=<at least 8 characters>   settings, servers and automations need it (the UI has no token)
#   HEP_AUTO_REPORT=research                         PDF reports after research runs only
#   LOG_URL=http://mu2eaigpvm01.fnal.gov:8199/usage  usage counts to the shared table (host: this machine)
#   MIKEY_TOKEN=<content of ~/.secrets/mikey_key_offline>   the usage log service asks for it

# the services (again after an upgrade that changed the units)
$B/hg/current/systemd/install-unit.sh --data-dir $D --env-file $D/.env \
    --home $HOME --web-port 8110 --web-no-token --this-host-only \
    --web-host 0.0.0.0 --web-allow 131.225.245.0/24
for one in dqm-alarm/dqm-alarms.json daq/ots-errors.json daq/shift-alarms.json daq-digest/daq-daily.json; do
  HEP_PROJECTS_DIR=$D/projects $B/hg/current/bin/hep-genesis-add-automation $one
done
systemctl --user enable hep-genesis-automations hep-genesis-web
systemctl --user restart hep-genesis-automations hep-genesis-web
```

- `--home $HOME`: `servers.json` reads the two tokens from `~/.secrets/`
  (`mikey_key_online` for daq, dcs, slack; `mikey_key_offline` for the
  offline servers).
- `--this-host-only`: the account's home is shared by the MC-2 machines.
- The web UI is http://mu2e-worker-01.fnal.gov:8110/, without a token, for
  the MC-2 network only (`--web-allow`; the gateways are in it).
  Everyone there can use it and acts as the shift account in it; settings,
  servers and automations need the administrator password.
- A second OTS area: another folder for `B` and another `--web-port`; the
  unit names are fixed, so it needs another account or machine for now.

## The automations

| Automation | When | What it does |
|---|---|---|
| `dqm-alarm/dqm-alarms` | a new or worse DQM alarm | looks into it (as offline) |
| `daq/ots-errors` | a new group of OTS errors (`ots_error_groups`) | finds the cause and posts one agent note for the shifter, linked to the errors |
| `daq/shift-alarms` | a new shift alarm (`shift_alarms`: run error, lost process, no data) | investigates and posts an agent note; 5 minutes later pings the shifter on duty in Slack, unless a state-machine transition appeared after the alarm's last problem or the agent says no one is needed |
| `daq-digest/daq-daily` | every day at 07:45 | a short summary of the last 24 hours of data taking (runs, errors, logbook), posted to #mu2e-shift |

An automation already in the data folder is left alone by
`hep-genesis-add-automation` (`--force` replaces it); its file in
`$D/projects/<project>/watches/` can also be edited in place, or in the web
UI's Automations panel, and is read again without a restart.

- **Digest**: posts through the online `slack` server, which may post to
  #mu2e-shift only. To try a changed prompt without posting, start it by hand
  with the last paragraph of the prompt replaced by "post nothing". A post is
  removed with `slack-mcp --delete <permalink>`.
- **`if_skipped`** in `ots-errors`: when the hourly limit leaves an error
  group without an investigation, hep-genesis itself posts an agent note that
  says so. This needs a hep-genesis that knows `if_skipped`; an older one
  ignores the entry.

- **`shift-alarms`**: the investigation chat has no Slack access; the watch
  itself pings the shifter on duty (`ecl_current_shifter`) through the
  `escalate` block, 5 minutes after the alarm, unless a state-machine
  transition (by anyone) appears in the actions stream after the alarm's last
  problem, or the agent ended with `PAGE: no`. Needs:
  - `daq/shift-alarms.json` in the install loop above (it is there), so
    `hep-genesis-add-automation daq/shift-alarms.json` has run, and the daq
    server's `shift_alarms` tool (daqpy PR) and a hep-genesis that knows
    `escalate`. The daq MCP service's `DAQPY_WATCHDOG_DIR` must not be shared
    with a running watchdog daemon.
  - The `ecl` server comes from the mu2eaigpvm01 registry (production,
    Mu2e/aitools main). Until an ecl-mcp with `ecl_current_shifter` is
    deployed there, the watch does not start (`escalate.who` resolves no
    tool).
  - `slack_notify` reaches the watch only through the `slack-notify` entry of
    `site/servers.json` (disabled for chats, `include_tools` is
    `slack_notify`); the shared `slack` entry does not offer it, so no chat
    can ping anyone. Both entries point to the same online slack server, which
    needs `SLACK_MCP_NOTIFY_CHANNELS=mu2e-shift` and `mu2e-shift` in
    `SLACK_MCP_POST_CHANNELS` too (notify only posts to channels that are
    also post channels), and the Slack app needs the scope
    `users:read.email`.
  - `SLACK_MCP_POST_DRY_RUN=1` (for the first week) is a setting of the whole
    server process: if the digest and the pings share it, the `daq-daily`
    digest is also not posted that week. To keep the digest going, run a
    separate slack server instance for the dry run and point the
    `slack-notify` entry's URL at it.
  - `SLACK_MCP_POST_PER_HOUR` (5 by default) is shared with the digest, and
    thread replies count; consider raising it.
  Open: check during the dry-run week whether automatic transitions appear in
  the actions stream; if they do, narrow the check by user.
