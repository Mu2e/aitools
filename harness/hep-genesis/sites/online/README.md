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
    --web-host 0.0.0.0 --web-allow 131.225.245.0/24 --web-allow 10.226.9.0/24
HEP_PROJECTS_DIR=$D/projects $B/hg/current/bin/hep-genesis-add-automation dqm-alarm/dqm-alarms.json
systemctl --user enable hep-genesis-automations hep-genesis-web
systemctl --user restart hep-genesis-automations hep-genesis-web
```

- `--home $HOME`: `servers.json` reads the two tokens from `~/.secrets/`
  (`mikey_key_online` for daq, dcs, slack; `mikey_key_offline` for the
  offline servers).
- `--this-host-only`: the account's home is shared by the MC-2 machines.
- The web UI is http://mu2e-worker-01.fnal.gov:8110/, without a token, for
  the two MC-2 networks only (`--web-allow`; the gateways are in the first).
  Everyone there can use it and acts as the shift account in it; settings,
  servers and automations need the administrator password.
- A second OTS area: another folder for `B` and another `--web-port`; the
  unit names are fixed, so it needs another account or machine for now.
