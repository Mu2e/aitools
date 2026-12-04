#!/bin/bash
# The hep-genesis web UI on mu2e-dl-02 (shift account, in tmux session
# hep-genesis), from the aitools harness install. Installed as
# /data/archi/hep-genesis/start.sh by cutover.sh; this copy is the record.
#
#   ./start.sh                    start it (arguments go to hep-genesis-web)
#
# Upgrading: update the aitools checkout (/data/archi/hep-genesis/aitools),
# run its harness/hep-genesis/install.sh /data/archi/hep-genesis/hg (with
# NVM_DIR and UV_CACHE_DIR as below), then restart this. Until the pin
# reaches it, give --ref DL02_REF: the pin is what mu2eaigpvm01 runs (3c8c5e5),
# older than the hep-genesis this machine needs (the DAQ watchdog's dedup).
#
# Everything lives under /data/archi/hep-genesis (no /exp on this machine):
#   hg/     the install (releases/, current)      data/   projects, chats, .env, servers.json
#   nvm/    node, for building the web UI         aitools/  the harness, a git checkout
HG_BASE=${HG_BASE:-/data/archi/hep-genesis}
DL02_REF=66103143b2d23b924644e3e944d26529d3263dd6   # hep-genesis leoliu; drop --ref once hep-genesis.pin is this or newer
for arg in "$@"; do
  if [[ $arg == --update ]]; then   # the old start.sh's flag: upgrading is a separate step now
    echo "start.sh no longer updates. To upgrade: git -C $HG_BASE/aitools pull (or push to it), then" >&2
    echo "  NVM_DIR=$HG_BASE/nvm UV_CACHE_DIR=$HG_BASE/hg/uv-cache bash $HG_BASE/aitools/harness/hep-genesis/install.sh $HG_BASE/hg --ref $DL02_REF" >&2
    echo "and run $0 again." >&2
    exit 2
  fi
done
source ~/ots_ops/setup_ots.sh shift >/dev/null     # the OTS environment, for the live daq tools
export PYTHONPATH=                                  # drop spack's Python
export HEP_GENESIS_ROOT=$HG_BASE/hg
export HG_DATA_DIR=$HG_BASE/data
export NVM_DIR=$HG_BASE/nvm
export UV_CACHE_DIR=$HG_BASE/hg/uv-cache           # not /tmp: its 10-day cleanup breaks cached packages
# Coding tasks run inside this image, without the host's home, environment or credentials.
export HEP_CODER_CONTAINER=/cvmfs/singularity.opensciencegrid.org/fermilab/fnal-dev-el9:devel
# The coding agent's download, next to the install rather than in $HOME.
mkdir -p "$HG_BASE/hg/pi" "$HOME/.hep-genesis"
ln -sfn "$HG_BASE/hg/pi" "$HOME/.hep-genesis/pi"
source "$HEP_GENESIS_ROOT/current/env.sh" || exit 1   # PATH, data folders, context, usage log; links the skills
exec hep-genesis-web --port 8770 "$@"
