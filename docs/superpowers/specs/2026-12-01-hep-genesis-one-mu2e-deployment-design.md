# One Mu2e deployment of hep-genesis

2026-12-01. Status: draft for review.

## Why

Mu2e runs hep-genesis two ways that share nothing but the MCP servers:

- **aitools `harness/hep-genesis/`** installs a pinned commit (05909b1) for
  gpvm users and for the mu2eai service on mu2eaigpvm01. It has its own context
  (`site/context.md`, 124 lines), servers, models and automation templates
  (docdb-digest, dqm-alarm, dqm-desk), and no skills.
- **mu2e-dl-02** runs a git checkout of hep-genesis-agent (`leoliu`, pushed
  from a laptop) through that repo's own `scripts/start_mu2e_web.sh`. It reads
  the repo's `scripts/mu2e.context.md` (273 lines, newer), `mu2e.servers.json`,
  `mu2e.models.json`, `mu2e.skills/daq-watchdog-investigation.md` and
  `mu2e.automations/daq-watchdog.json`.

As a result:
- the DAQ investigation skill exists only inside hep-genesis;
- the DQM investigation exists only as prompt text inside an aitools automation;
- the two context files have drifted apart;
- the 19 aitools skills that Claude Code and goose get never reach hep-genesis.

The goal is that every piece of Mu2e content has one home, aitools. hep-genesis
stays domain-neutral. dl-02 becomes an ordinary aitools install.

## Goals

1. aitools holds all Mu2e content for hep-genesis: context, servers, models,
   skills, automations, and the dl-02 DAQ server launcher.
2. hep-genesis sees the same skills as the other harnesses, from
   `aitools/skills/<name>/SKILL.md`, plus two Mu2e investigation skills:
   - `daq-watchdog-investigation` (moved);
   - `dqm-alarm-investigation` (new; covers a new alarm and a follow-up on a
     changed one).
3. dl-02 runs a release built by `harness/hep-genesis/install.sh`, with the
   same pin as everyone else. Its data folder, projects, chats and watches are
   kept as they are.
4. The automations' prompts point to the skills instead of repeating them.
   Then a person in Claude Code and an unattended watch run the same steps.

## Non-goals

- Merging `harness/shared/mu2e.md` (Claude Code and goose context) with the
  hep-genesis context. They serve different users and tools; that can come later.
- Changing how hep-genesis itself loads skills. No hep-genesis code change is
  needed (see Skills).
- The DAQ watchdog daemon being dead on dl-02, and a daemon-alive trigger.
  That is separate work.
- Moving the mu2eai service. It already uses this harness and only picks up
  the new pin when someone reinstalls it.

## Anti-goals: this fails if

- dl-02 loses its projects, chats, watches, `.env`, `servers.json` or model
  settings, or is down for more than a restart.
- A shifter can no longer use the live `daq`/`dcs` tools on dl-02.
- Editing a Mu2e skill in the web UI silently changes a release, and a
  reinstall then loses the edit.
- Someone without a dl-02 login has to do anything for dl-02 to work.

## Constraints

- dl-02:
  - No `/exp`. Everything lives under `/data/archi/hep-genesis/`.
  - Runs as the shared `mu2eshift` account, in tmux. The user restarts it
    themselves; Claude only runs read-only commands there unless asked.
  - Can fetch `git@github.com:Mu2e/hep-genesis-agent.git` over ssh and
    `https://github.com/Mu2e/aitools.git` (both checked 2026-12-01).
  - Has node 22 in `/data/archi/hep-genesis/nvm`.
  - The OTS environment must be sourced for the `daq` tools.
  - `/tmp` is cleaned after 10 days, so the uv cache must not live there.
- The desk and campaign mode need hep-genesis at or after bee46a4. That commit
  is on `origin/leoliu`; the PR into `mu2e` is not open yet.
- Pushing to Mu2e/aitools needs a fork (the user has none yet).
  `wl/dqm-alarm-watchdog` (801afe0, e332b38) is local only.
- Ports 7871 and 8765 on dl-02 are never opened.

## Approaches

**Picked: aitools is the home; dl-02 runs the aitools install.**
- hep-genesis keeps no Mu2e files.
- dl-02's `start.sh` sources the release's `env.sh` and starts `hep-genesis-web`.
- One pin and one set of site files for every Mu2e user and machine.

Considered and set aside:
- **Content in aitools, dl-02 keeps its own checkout and scripts.** Less to
  change today, but two deployments stay. dl-02's scripts would have to learn
  to read aitools files, and a change would still need two places checked.
  The user chose a single deployment.
- **hep-genesis keeps the Mu2e files and aitools copies them in.** This
  reverses who owns the content and keeps Mu2e text in a project that should
  stay domain-neutral.

## Design

### Skills

- **Two new skill folders**, in the Agent Skills layout with
  `name:`/`description:` frontmatter:
  - `aitools/skills/daq-watchdog-investigation/SKILL.md`, moved from
    `hep-genesis-agent/scripts/mu2e.skills/`;
  - `aitools/skills/dqm-alarm-investigation/SKILL.md`, written from the
    `dqm-alarm` and `dqm-desk` prompts.

  Both are written for any harness: they name the MCP tools they use and say
  what to do when a tool is missing. Claude Code and goose then get them too,
  through `link-skills.py`.
- **`link-skills.py` gains `--flat`.** For each skill it creates the link
  `DEST/<name>.md` → `<source>/<name>/SKILL.md`, because hep-genesis reads
  `<workspace>/skills/*.md`.
  - The manifest, the exclusions, and the rule that the user's own skills win
    work as before. A real file `DEST/<name>.md` is the user's and is left alone.
  - A skill with files besides SKILL.md (scripts/) still links. hep-genesis
    shows only the text.
- **Skills ship in the release.** `install.sh` copies `aitools/skills/` into
  `<release>/skills/`, made read-only. It also copies `link-skills.py` and
  `skills.conf` so the release can link without an aitools checkout.
  - Links point through `$HEP_GENESIS_ROOT/current/skills/...`, so a new
    release updates them without relinking.
  - Read-only means a web-UI edit of a Mu2e skill fails visibly, instead of
    writing into a release.
- **Linking runs**:
  - on every `setup.sh` and on every `env.sh`, which is cheap: one small
    Python run that does nothing when the links are already right;
  - on every dl-02 start, through its `env.sh`.

  The user's own skills folder (`skills.conf`'s first source) still comes first.
- **The mu2eai service links too.** Its systemd units set their own
  environment and never source `env.sh`, so `install-unit.sh` adds an
  `ExecStartPre` that runs the same linker into the service's workspace.
  Without it, the service would be a second, different setup.
- **`coding-with-metacat` gets fixed.** Its `SKILL.md` is wrapped in a
  ```` ```skill ```` fence, so its frontmatter is not on line 1 and
  hep-genesis's parser drops it. Other harnesses probably drop it too.
- hep-genesis's stock skills (estimate-data-volume, ...) are still seeded by
  hep-genesis itself; none share a name with an aitools skill.
- The web UI only lists and reads skills (web/api.py `listSkills`,
  `readSkill`). Making the release read-only guards against edits from the
  agent or the shell, not from the UI.

### Context

- `site/context.md` becomes the single Mu2e context for hep-genesis.
  - **Base**: `scripts/mu2e.context.md`, the newer one. It has the `[dcs]`,
    `[daq]` and `## Tool note:` sections.
  - **Merge**: anything only in the aitools copy is folded in.
- Sections are already gated by server (`## Title [daq]`). So the `daq`/`dcs`
  text appears only where those servers are connected, which today means
  dl-02. One file serves every machine.

### Servers, models, env template

- `site/servers.json`, `site/models.json` and `site/env.template` stay the
  aitools ones. They are the newer and wider set: getMu2eKey, and ecl/runs/memory
  in the registry.
- dl-02's own `data/servers.json` is kept as it is. It is per-machine data, like
  any user's, with the local `daq` and `dcs` entries.
- **The DAQ launcher moves.** `scripts/daqpy_mcp_readonly.py` moves from
  hep-genesis to `aitools/harness/hep-genesis/site/daqpy_mcp_readonly.py` and
  ships in the release.
  - dl-02's `servers.json` `daq` entry then points at
    `/data/archi/hep-genesis/hg/current/site/daqpy_mcp_readonly.py`.
  - That is a one-line edit, with a backup first.

### Automations

- `automations/daq/daq-watchdog.json` moves from hep-genesis
  `scripts/mu2e.automations/`. The folder name is the project, as
  `hep-genesis-add-automation` expects: dl-02's project is `daq`.
- The `dqm-alarm` and `dqm-desk` prompts shrink. The steps move into
  `dqm-alarm-investigation`, and each prompt says which case it is: new, or
  changed since the last turn. Each prompt passes the alarm and the
  changed/previous values, then says "load the skill and follow it".
  - Checked: watch and desk chats do have `load_skill`. `--no-memory` only
    sets `HEP_MEMORY=0`, and the extras that bind `load_skill` stay on unless
    `--no-extras` is passed (agent/__main__.py, quick.py, workspace.py:239).
- The dl-02 projects' already-installed watch files stay. Updating one means
  `hep-genesis-add-automation --force`, a deliberate step.

### dl-02

**Layout** under `/data/archi/hep-genesis/`:

| path | what |
|---|---|
| `aitools/` | new: a git checkout of aitools, which the laptop pushes to as remote `dl02-aitools`, with updateInstead, as hep-genesis is today. It can switch to pulling `Mu2e/aitools` main once the branch is merged. |
| `hg/` | new: `HEP_GENESIS_ROOT`, holding `releases/`, `current`, `python/` and `bin/uv`. |
| `data/` | unchanged: `HG_DATA_DIR`. |
| `nvm/` | unchanged. |
| `env/` and `hep-genesis-agent/` | the old install. Kept until the new one has run for a while, then removed. |

**Install** (as mu2eshift; it touches nothing the running server uses):

    NVM_DIR=/data/archi/hep-genesis/nvm UV_CACHE_DIR=/data/archi/hep-genesis/hg/uv-cache \
      bash /data/archi/hep-genesis/aitools/harness/hep-genesis/install.sh /data/archi/hep-genesis/hg

**`start.sh`** (the old one backed up as `start.sh.bak-<date>`):

    source ~/ots_ops/setup_ots.sh shift >/dev/null
    export PYTHONPATH=
    export HEP_GENESIS_ROOT=/data/archi/hep-genesis/hg
    export HG_DATA_DIR=/data/archi/hep-genesis/data
    export UV_CACHE_DIR=/data/archi/hep-genesis/hg/uv-cache
    export HEP_CODER_CONTAINER=/cvmfs/singularity.opensciencegrid.org/fermilab/fnal-dev-el9:devel
    # the coding agent's download: ~/.hep-genesis/pi points into env/ today
    ln -sfn /data/archi/hep-genesis/hg/pi ~/.hep-genesis/pi
    source "$HEP_GENESIS_ROOT/current/env.sh"      # links the skills too
    exec hep-genesis-web --port 8770 "$@"

A copy of it is kept in aitools as `harness/hep-genesis/hosts/mu2e-dl-02/start.sh`,
so the machine's setup is in version control.

Checked on dl-02 (2026-12-01):
- `data/.env` sets none of `HEP_CONTEXT_FILE`, `HEP_MODEL_PRESETS_FILE`,
  `HEP_TURN_HOOK`, `LOG_URL` or `HEP_CODING`, so `env.sh`'s values hold.
- dl-02 reaches the usage log service (`mu2eaigpvm01:8199` answers 200).
- Running now:
  - the web server;
  - the `dqm-desk-test` watch, which the server auto-started;
  - a chat process in project `general` and its MCP server, both started
    28 days ago and apparently hung.

**Rollout:**
0. Before the cutover:
   - delete the `dqm-desk-test` project, which stops its watch;
   - have the user kill the hung chat;
   - copy `env/pi` to `hg/pi`.

   Watches and chats run as their own processes. At the restart, the web
   server starts the project watches again from the new release.
1. Install the release.
2. Check it imports and that `hep-genesis-agent` runs a one-off question with
   dl-02's data.
3. Point the `daq` entry at the moved launcher.
4. Remove the old copy `data/workspace/skills/daq-watchdog-investigation.md`.
   It is a real file and would otherwise win over the link. Diff it against
   the moved skill first.
5. The user swaps `start.sh` and restarts.

**Rollback**: put back `start.sh.bak-<date>` and restore `servers.json` from its
backup. The old `env/` and checkout are untouched.

**Upgrades** afterwards:
1. Push aitools to dl-02 (or `git pull`).
2. Run `install.sh` again. It builds a new release and keeps one to roll back to.
3. The user restarts.

For hep-genesis development on dl-02 there is `install.sh --src <checkout>`, a
`dev` release that runs a checkout as it is.

### hep-genesis repo

A PR on hep-genesis-agent (after the desk PR):
- Removes `scripts/mu2e.context.md`, `mu2e.servers.json`, `mu2e.models.json`,
  `mu2e.env.template`, `mu2e.skills/`, `mu2e.automations/` and
  `daqpy_mcp_readonly.py`.
- Shortens `start_mu2e_web.sh` and `setup_mu2e_uv.sh` to a pointer to
  `aitools/harness/hep-genesis` (setup.sh for users, `install.sh --src` for
  development).
- Keeps `build_mu2e_web.sh`, which `install.sh --src` relies on.

This PR lands only after dl-02 runs from the aitools install, because dl-02's
current checkout still reads those files.

### The pin

On the aitools work branch, `hep-genesis.pin` moves to bee46a4, the desk on
`origin/leoliu`, so dl-02's release has campaign mode and the desk.
- That branch cannot reach Mu2e/aitools main before the hep-genesis desk PR is
  merged: aitools has no fork or PR yet, and the desk PR is not open.
- So the order is:
  1. dl-02 runs the branch pinned to bee46a4;
  2. the hep-genesis PR is merged;
  3. the pin moves to the `mu2e` merge commit;
  4. the aitools PR goes up.

  gpvm users and the mu2eai service never see a pin to an unmerged commit.
- Until then `leoliu` is not rebased or force-pushed, or the pinned commit
  could no longer be fetched.

The `dqm-desk` README's "until the pin moves" note goes.

## Decided by Claude (say if any is wrong)

- **Coding tasks on dl-02 stay as they are today**: on, inside the EL9
  container (`HEP_CODER_CONTAINER` in `start.sh`). The aitools systemd units
  switch coding off for shared web UIs. dl-02 is shared by shifters too, but
  the goal here is moving content, not changing what dl-02 can do.
- **dl-02 starts logging usage.** `env.sh` sets the usage logger and `LOG_URL`,
  so dl-02 chats get counted in the shared usage table like everyone else's:
  counts only, no content. This is a new behaviour that comes with the shared
  install.
- **All non-excluded aitools skills reach hep-genesis**, not a hand-picked
  subset. Each adds one line to the prompt. `--only` exists if that turns out
  noisy.
- **aitools reaches dl-02 by push**, like hep-genesis today, until the branch is
  merged into Mu2e/aitools.
- **The work branch is `wl/one-mu2e-deployment`, cut from
  `wl/dqm-alarm-watchdog`.** The DQM skill is built from that branch's
  `dqm-desk` prompts. Both branches go up together once there is a fork.

## Left to the builder

- `link-skills.py --flat` details (the manifest key and the link target path).
- How `install.sh` lays out `skills/` and the linker in the release.
- The context merge, section by section.
- The wording of `dqm-alarm-investigation`.
- The exact dl-02 command sequence, as a script the user runs.
