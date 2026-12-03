# dqm-alarm: one ongoing chat per DQM alarm

The watch `dqm-alarms.json` asks the DQM server for the open alarms every
5 minutes (`dqm.list_alarms`) and hands every new alarm episode, and every
change of an episode's level, to a *desk*: one hep-genesis campaign run
(the `desk` workflow) that keeps one chat per alarm, the same algo,
config, subject and sid. Its spec is `dqm-alarms.desk.json`.

The same alarm comes back often: the nightly validation alarms come back
night after night with the same values (the `trk/KKDe/Chi2N` limit in
November: aids 18, 19 and 20, all 2.42 against a band of 2.53-2.69). A
fresh chat per episode would investigate each the same way again.

| the episode is ... | what happens |
|---|---|
| the first of its alarm | a chat `dqm-<algo>-<config>-<subject>-<sid>` investigates it |
| back with the same level and note | nothing is started; the desk counts it |
| back with a different level or note | a follow-up turn in the same chat, which already holds the earlier conclusion |

The chats follow the skill `dqm-alarm-investigation` (aitools `skills/`),
use only the dqm, runs, ecl and kb tools, and answer in four sections
(Summary, Likely cause, Evidence, Confidence). At most 4 chat turns start an
hour. A turn waits while the same chat may still be answering the last one.
Whatever waits goes when the watch next hands over an alarm.

## Setup

    hep-genesis-add-automation dqm-alarm/dqm-alarms.json [project]

creates the project (default `dqm-alarm`) if it is new, the desk, asleep
until an alarm arrives, and the watch that wakes it. Start the watch in the
web UI's Automations. The first check only takes note of the alarms open
then; the desk hears of the ones that appear or change after it.

`--force` replaces an installed `dqm-alarms` with a new desk: the old desk
is no longer woken, and its chats stay in the project. The watch keeps what
it has seen, so alarms it already handed over are not handed over again.

The chats show up in the project's chat list. The desk writes each decision
(new, unchanged, follow-up, held) to `campaigns/<run id>/messages.jsonl`,
and `python -m hep_genesis.agent.campaign list <project dir>` shows its
state.
