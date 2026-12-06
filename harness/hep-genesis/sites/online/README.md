# hep-genesis for the online (MC-2) machines

The usual install and the usual service units, with `--site online`. As the
shift account, on the machine that runs it (mu2e-worker-01):

```bash
B=~/ots_ops/hep-genesis        # hg/ the install, nvm/ node, data/ chats and settings (/scratch_local is noexec)
A=~/ots_ops/aitools/harness/hep-genesis
export NVM_DIR=$B/nvm UV_CACHE_DIR=$B/hg/uv-cache PATH=$HOME/.local/bin:$PATH

# once: node, to build the web UI (nvm's own installer, from github.com/nvm-sh/nvm)
mkdir -p $NVM_DIR
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | PROFILE=/dev/null bash
. $NVM_DIR/nvm.sh && nvm install 22

# install or upgrade (hep-genesis-agent is private: git needs your GitHub key)
bash $A/install.sh $B/hg --site online

# once: the data folder and its settings
mkdir -p $B/data && chmod 700 $B/data
cp $B/hg/current/site/env.template $B/data/.env && chmod 600 $B/data/.env
#   or the ones of the dl-02 deployment:
#   scp mu2e-dl-02:/data/archi/hep-genesis/data/{.env,models.json} $B/data/ && chmod 600 $B/data/.env $B/data/models.json
#   scp mu2e-dl-02:/data/archi/hep-genesis/data/mikey_token ~/.secrets/mikey_key_offline && chmod 600 ~/.secrets/mikey_key_offline

# the services (again after an upgrade that changed the units)
$B/hg/current/systemd/install-unit.sh --data-dir $B/data --env-file $B/data/.env \
    --home $HOME --web-port 8110 --this-host-only
HEP_PROJECTS_DIR=$B/data/projects $B/hg/current/bin/hep-genesis-add-automation daq/daq-events.json
systemctl --user enable hep-genesis-automations hep-genesis-web
systemctl --user restart hep-genesis-automations hep-genesis-web
```

- `--home $HOME`: `servers.json` reads the two tokens from `~/.secrets/`
  (`mikey_key_online` for daq, dcs, slack; `mikey_key_offline` for the
  offline servers).
- `--this-host-only`: the account's home is shared by the MC-2 machines.
- The web UI is on 127.0.0.1:8110 with a token:
  `journalctl --user -u hep-genesis-web -o cat | grep -i token`, and
  `ssh -L 8110:localhost:8110 mu2e-worker-01`.
- A second OTS area: another folder for `B` and another `--web-port`; the
  unit names are fixed, so it needs another account or machine for now.
