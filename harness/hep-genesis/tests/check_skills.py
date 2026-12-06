"""Every aitools skill is one hep-genesis can read: its frontmatter, as
hep-genesis parses it, names the skill (the folder's name) and describes it.
Run with a Python that has hep-genesis installed:

    <hep-genesis python> harness/hep-genesis/tests/check_skills.py
"""

import sys
from pathlib import Path

from hep_genesis.agent.workspace import _frontmatter

SKILLS = Path(__file__).resolve().parents[3] / "skills"
REQUIRED = ("daq-watchdog-investigation", "dqm-alarm-investigation")

problems = []
for name in REQUIRED:
    if not (SKILLS / name / "SKILL.md").is_file():
        problems.append(f"{name}: missing")
for path in sorted(SKILLS.glob("*/SKILL.md")):
    meta, _ = _frontmatter(path.read_text(encoding="utf-8"))
    folder = path.parent.name
    if meta.get("name") != folder:
        problems.append(f"{folder}: name is {meta.get('name')!r}, not the folder's name")
    if not meta.get("description"):
        problems.append(f"{folder}: no description")
for p in problems:
    print(p)
print(f"{len(list(SKILLS.glob('*/SKILL.md')))} skills, {len(problems)} problem(s)")
sys.exit(1 if problems else 0)
