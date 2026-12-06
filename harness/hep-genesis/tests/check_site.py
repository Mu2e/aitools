"""The harness's site files, as hep-genesis reads them: the context for a
machine with and without the live DAQ, every automation template, and the
DQM prompts (which point at the dqm-alarm-investigation skill). Run with a
Python that has hep-genesis installed:

    <hep-genesis python> harness/hep-genesis/tests/check_site.py
"""

import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
os.environ["HEP_CONTEXT_FILE"] = str(HERE / "site" / "context.md")

from hep_genesis.agent import watch, workspace  # noqa: E402

problems = []


def check(ok, what):
    if not ok:
        problems.append(what)


full = workspace.deployment_context({"kb", "dqm", "runs", "ecl", "metacat", "daq", "dcs"})
check("Live DAQ" in full and "Slow controls" in full, "context with daq/dcs connected lacks the Live DAQ or Slow controls section")
plain = workspace.deployment_context({"kb", "dqm"})
check("Live DAQ" not in plain and "Slow controls" not in plain, "context without daq/dcs still has their sections")
check("{{" not in full and "{{" not in plain, "context has an unfilled {{...}}")

# Moved from hep-genesis's offline check with scripts/mu2e.context.md.
kb_only = workspace.deployment_context({"kb"})
check("kb_get_image" in kb_only and "list_alarms" not in kb_only and "ecl_search_entries" not in kb_only,
      "context with kb only still has DQM/runs/ECL sections")
# Search ranks by wording, not age: the kb section says how to find and prefer current documents.
check(re.search(r'"range": \{"update_time": \{"gte": "20\d\d-\d\d-01"\}', kb_only) is not None
      and "REVISED_CONTENT" in kb_only, "kb section lacks the recently-revised search filter")
check("update_time" not in workspace.deployment_context({"dqm"}), "document-date rules without kb")
kb_note = workspace.tool_notes({"kb"}).get("kb_search", "")
check(time.strftime("%Y-%m-%d") in kb_note and re.search(r'"update_time": \{"gte": "20\d\d-\d\d-01"\}', kb_note) is not None
      and "{{" not in kb_note and kb_note[:60] not in kb_only and workspace.tool_notes({"dqm"}) == {},
      "kb_search results are not followed by a dated reminder to check document dates")
check(all(t in full for t in ("list_alarms", "get_run", "ecl_search_entries", "discover_datasets"))
      and "[kb]" not in full and "<!--" not in full, "all servers: a section is missing, or tags/comments are left")

autos = HERE / "automations"
# Also the templates and server lists of the other sites (install.sh --site).
for path in sorted(HERE.glob("sites/*/site/servers.json")):
    try:
        doc = json.loads(path.read_text())
        profiles = set(doc.get("auth", {}))
        check(all(r.get("token_auth") in profiles for r in doc["registries"]),
              f"{path.relative_to(HERE)}: a registry names a token profile that is not in auth")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"{path.relative_to(HERE)}: {exc}")
for path in sorted(list(autos.glob("*/*.json")) + list(HERE.glob("sites/*/automations/*/*.json"))):
    try:
        watch.load_spec(path)
    except BaseException as exc:  # load_spec stops with SystemExit
        problems.append(f"{path.relative_to(HERE)}: {exc}")

event = {"title": "trk limits", "level": "alarm", "detail": {"item": {"aid": 20, "sid": 5}}}
alarm = json.loads((autos / "dqm-alarm" / "dqm-alarms.json").read_text())["action"]["prompt"]
for name, prompt in (("dqm-alarms prompt", alarm),):
    check("dqm-alarm-investigation" in prompt, f"{name} does not name the skill dqm-alarm-investigation")
    try:
        watch.fill_prompt(prompt, event, "dqm", time.time())
    except Exception as exc:  # noqa: BLE001
        problems.append(f"{name}: fill_prompt failed: {exc}")

for p in problems:
    print(p)
print(f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
