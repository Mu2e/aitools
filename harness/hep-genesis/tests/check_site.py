"""The harness's site files, as hep-genesis reads them: the context for a
machine with and without the live DAQ, every automation template, and the
DQM prompts (which point at the dqm-alarm-investigation skill). Run with a
Python that has hep-genesis installed:

    <hep-genesis python> harness/hep-genesis/tests/check_site.py
"""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
os.environ["HEP_CONTEXT_FILE"] = str(HERE / "site" / "context.md")

from hep_genesis.agent import watch, workspace  # noqa: E402
from hep_genesis.agent.campaign import desk  # noqa: E402

problems = []


def check(ok, what):
    if not ok:
        problems.append(what)


full = workspace.deployment_context({"kb", "dqm", "runs", "ecl", "metacat", "daq", "dcs"})
check("Live DAQ" in full and "Slow controls" in full, "context with daq/dcs connected lacks the Live DAQ or Slow controls section")
plain = workspace.deployment_context({"kb", "dqm"})
check("Live DAQ" not in plain and "Slow controls" not in plain, "context without daq/dcs still has their sections")
check("{{" not in full and "{{" not in plain, "context has an unfilled {{...}}")

autos = HERE / "automations"
for path in sorted(autos.glob("*/*.json")):
    if path.name.endswith(".desk.json"):
        continue
    try:
        watch.load_spec(path)
    except BaseException as exc:  # load_spec stops with SystemExit
        problems.append(f"{path.relative_to(HERE)}: {exc}")

for path in sorted(autos.glob("*/*.desk.json")):
    check(path.with_name(path.name.replace(".desk.json", ".json")).is_file(), f"{path.name} has no watch template beside it")
    try:
        desk.check_spec(json.loads(path.read_text()))
    except ValueError as exc:
        problems.append(f"{path.relative_to(HERE)}: {exc}")
spec = json.loads((autos / "dqm-alarm" / "dqm-alarms.desk.json").read_text())

event = {"title": "trk limits", "level": "alarm",
         "detail": {"item": {"aid": 20, "sid": 5}, "changed": {"level": [2, 3]}, "previous": {"level": 2},
                    "episodes": [18, 20], "thread": "dqm-limits-x"}}
for name, prompt in (("dqm-alarms prompt_new", spec["prompt_new"]),
                     ("dqm-alarms prompt_changed", spec["prompt_changed"])):
    check("dqm-alarm-investigation" in prompt, f"{name} does not name the skill dqm-alarm-investigation")
    try:
        watch.fill_prompt(prompt, event, "dqm", time.time())
    except Exception as exc:  # noqa: BLE001
        problems.append(f"{name}: fill_prompt failed: {exc}")

for p in problems:
    print(p)
print(f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
