# dqm-desk: one ongoing chat per DQM alarm

`dqm-alarm` starts a fresh chat for every alarm episode. The nightly
validation alarms come back night after night with the same values (the
`trk/KKDe/Chi2N` limit in November: aids 18, 19 and 20, all 2.42 against a
band of 2.53-2.69), and each episode gets the same full investigation again.

`dqm-desk` keeps one chat per alarm instead: the same algo, config, subject
and sid. It uses hep-genesis campaign mode (the `desk` workflow), so it needs
a hep-genesis newer than this harness's pin (`hep-genesis.pin`); until the
pin moves, run it from a hep-genesis checkout of the `mu2e` branch.

| the episode is ... | what happens |
|---|---|
| the first of its alarm | a chat `dqm-<algo>-<config>-<subject>-<sid>` investigates it (the `dqm-alarm` prompt) |
| back with the same level and note | nothing is started; the desk counts it |
| back with a different level or note | a follow-up turn in the same chat, which already holds the earlier conclusion |

At most 4 chat turns start an hour, as with `dqm-alarm`. A turn waits while the
same chat may still be answering the last one. Whatever waits goes when the
watch next hands over an alarm.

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
