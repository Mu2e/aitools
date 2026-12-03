# dqm-alarm becomes the desk (short design)

**Intent.** The DQM automation is installed and started like any other
automation (one `hep-genesis-add-automation` line, then Start in the web
UI's Automations), but behaves like the DQM desk: one ongoing chat per
alarm (same algo, config, subject, sid), an unchanged return counted and
not investigated again, a changed return a follow-up turn in that chat.

**Non-goals.** No hep-genesis change (the pin stays bee46a4). The DAQ
watchdog keeps a fresh chat per item. Notifying shifters is out of scope.

**Approaches.**
1. *The install step creates the desk run* (picked by the user). aitools only;
   prompts live in the run, so editing the automation in the web UI does not
   change them; a deleted run needs a reinstall.
2. *hep-genesis creates the run when the watch starts* (an action naming a
   desk spec). One self-contained file, prompts editable in the UI; needs a
   hep-genesis change and another review. Possible later, with the desk PR.

**Design.**
- `automations/dqm-alarm/` holds the watch `dqm-alarms.json` (check and
  trigger, no action) and, beside it, the desk spec `dqm-alarms.desk.json`
  (the former `dqm-desk/dqm-desk.json`). `automations/dqm-desk/` goes; its
  README moves to `dqm-alarm/README.md`.
- `hep-genesis-add-automation T [project]`: when `<T stem>.desk.json` sits
  beside T, it gets or creates the project and runs
  `python -m hep_genesis.agent.campaign new <project dir> <desk spec> --workflow desk --watch T`,
  which creates the desk run asleep and installs T with `{"wake": <run id>}`.
  Without a desk spec it copies T as before.
- An existing automation of that name is left alone. `--force` removes it
  first and makes a new desk; the old desk run is no longer woken (its chats
  stay) and the command says so. The watch's state folder stays, so alarms
  it already saw are not handed over again.
- `--list` does not list `*.desk.json`.

**Calls made by the builder.** The sidecar file (over a `desk` key inside the
watch file: the watch file stays one hep-genesis reads as it is); `--force`
starts a new desk rather than reusing the old run (reusing would keep old
prompts in it).
