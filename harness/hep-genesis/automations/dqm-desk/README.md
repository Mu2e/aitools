# dqm-desk: one ongoing chat per DQM alarm

`dqm-alarm` starts a fresh chat for every alarm episode. The nightly
validation alarms come back night after night with the same values (the
`trk/KKDe/Chi2N` limit in November: aids 18, 19 and 20, all 2.42 against a
band of 2.53-2.69), and each episode gets the same full investigation again.

`dqm-desk` keeps one chat per alarm instead: the same algo, config, subject
and sid. It uses hep-genesis campaign mode (the `desk` workflow). The chats follow
the skill `dqm-alarm-investigation` (aitools `skills/`), as `dqm-alarm` does.

| the episode is ... | what happens |
|---|---|
| the first of its alarm | a chat `dqm-<algo>-<config>-<subject>-<sid>` investigates it (the `dqm-alarm` prompt) |
| back with the same level and note | nothing is started; the desk counts it |
| back with a different level or note | a follow-up turn in the same chat, which already holds the earlier conclusion |

At most 4 chat turns start an hour. A turn waits while the same chat may
still be answering the last one. Whatever waits goes when the watch next
hands over an alarm.

## Not the default yet

`dqm-alarm` is what the harness installs. The desk has two gaps for
unattended use (found 2026-12-04, hep-genesis bee46a4):

- A desk step that fails once (a full disk, a kill or reboot mid-step) leaves
  the run `active` with no driver. The watch only starts a driver for a run
  that is `waiting`, so later alarms pile up in the inbox, with no alert,
  until someone runs `python -m hep_genesis.agent.campaign <run dir>`.
- Turns held by the hourly limit or a busy chat wait for the next alarm, not
  for a timer. DQM alarms come as one daily batch: of ten new ones, four are
  looked at and six wait a day.

The desk also has no view in the web UI; `campaign list` is the way to see
its state.

## Setup

In a hep-genesis project (the web UI's or one made with `--project NAME`):

    python -m hep_genesis.agent.campaign new <project dir> dqm-desk.json \
        --workflow desk --watch dqm-desk-watch.json

This creates the desk, asleep until an alarm arrives, and installs the watch
with the action that wakes it. Start the watch from the web UI's Automations,
or with `--watch dqm-desk-watch`. Don't run `dqm-alarm` in the same project
as well: every alarm would be investigated twice.

The chats show up in the project's chat list. The desk writes each decision
(new, unchanged, follow-up, held) to `campaigns/<run id>/messages.jsonl`, and
`python -m hep_genesis.agent.campaign list <project dir>` shows its state.
