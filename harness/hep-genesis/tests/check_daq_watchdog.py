"""The daq server's read-only watchdog tools (site/daqpy_mcp_readonly.py),
the skill that uses them (skills/daq-watchdog-investigation), and the
automation that starts investigations (automations/daq/daq-watchdog.json).
Moved here from hep-genesis-agent's backend/tests/daq_watchdog_check.py.

The tools are plain functions in the wrapper that read the files daqpy's
watchdogd writes (DAQPY_WATCHDOG_DIR); they need no daqpy, so this loads the
wrapper by path with hep-genesis's interpreter and points it at a fixture
tree shaped like mu2e-dl-02's ``~/.daqpy/watchdog``.

    <hep-genesis python> harness/hep-genesis/tests/check_daq_watchdog.py

Needs hep-genesis 6610314 (branch leoliu) or later, newer than the pin
(3c8c5e5, what mu2eaigpvm01 runs): on the pinned commit it fails.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # harness/hep-genesis
WRAPPER = HERE / "site" / "daqpy_mcp_readonly.py"
SKILL = HERE.parents[1] / "skills" / "daq-watchdog-investigation" / "SKILL.md"
AUTOMATION = HERE / "automations" / "daq" / "daq-watchdog.json"
# Tools of the dcs server (daqpy-dcs) the skill may name, besides the daq wrapper's.
DCS_TOOLS = {"dcs_graphite_find", "dcs_graphite_get"}
FAILURES: list[str] = []


def check(name: str, cond, detail: str = "") -> None:
    if cond:
        print(f"  ok: {name}")
    else:
        FAILURES.append(name)
        print(f"FAIL: {name} — {detail}")


def load_wrapper():
    spec = importlib.util.spec_from_file_location("daqpy_mcp_readonly", WRAPPER)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["daqpy_mcp_readonly"] = mod
    spec.loader.exec_module(mod)
    return mod


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(ts))


# Ids as daqpy 6a31d10 makes them (seen on mu2e-dl-02): incidents
# inc-YYYYmmddTHHMMSSZ-xxxxxx, groups grp-YYYYmmddTHHMMSSZ-xxxxxx.
GA = "grp-20261027T023640Z-7696ce"
GB = "grp-20261027T030000Z-0b0b0b"
GC = "grp-20261027T040000Z-0c0c0c"
A_IDS = ["inc-20261027T023641Z-a00001", "inc-20261027T023645Z-a00002"]
B_ID = "inc-20261027T030001Z-b00001"
RESOLVED_ID = "inc-20261027T023650Z-a00003"
EP_OPEN = "ep-20261027T002928Z-a8aedc"
EP_CLOSED = "ep-20261026T002928Z-c1c1c1"
EP_NEW = "ep-20261027T050000Z-0e0e0e"
DAQPY_ONLY = {"report_md": "## Summary\ndaqpy says X", "summary": "daqpy says X",
              "chat_id": "20261027T023707Z-841a3928", "investigations": 1}


def incident(iid: str, gid: str, sub: str, app: str, base: str, gateway: bool, status: str = "reported",
             text: str = "Failure performing transition from Configured to Running") -> dict:
    t0 = 1793068605.0
    return {"id": iid, "group_id": gid, "fingerprint": "6831154d14b04d84", "subsystem": sub, "context": app,
            "app": app, "base": base, "error_text": text, "url": "ots:10.226.9.18:3094", "is_gateway": gateway,
            "first_seen": t0, "last_seen": t0 + 60, "resolved_at": None, "status": status, "run_number": 125513,
            "fsm_state": "Failed", "missing_polls": 0, "first_seen_iso": iso(t0), "last_seen_iso": iso(t0 + 60),
            "resolved_at_iso": None, **DAQPY_ONLY}


def episode(eid: str, status: str) -> dict:
    t0 = 1793060968.4
    return {"id": eid, "monitor": "crv_cosmics", "kind": "tripped", "title": "CRV cosmics run", "subsystem": "crv",
            "opened_at": t0, "run_number": 125510, "run_type": "CosmicsCRV", "fsm_state": "Running",
            "note": "violated for 120s", "alert_text": "[crv_cosmics] CRV cosmics run: TRIPPED on run 125510",
            "failing": [{"key": "graphite:mc2.DL0CRV.Input_Fragment_Rate", "label": "logger input rate",
                         "status": "marginal", "value": 49.27}],
            "conditions": [{"key": "fsm.crv.state", "status": "ok", "value": "Running"}],
            "history": [{"ts": t0 - 60 * k, "values": {"fsm.crv.state": "Running"}} for k in range(30)],
            "status": status, "active": status != "closed", "opened_at_iso": iso(t0), "events": [], **DAQPY_ONLY}


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def build_tree(root: Path, ts: float | None = None) -> None:
    write(root / "state.json", {
        "ts": ts or time.time(), "pid": 1590995, "interval": 5.0, "agent": True, "health": "ok", "last_error": None,
        "last_ok_poll_ts": ts or time.time(), "fsm_state": "Failed", "run_number": 125514,
        "run_number_raw": "Next Run Number: 125514", "open_incident_ids": A_IDS + [B_ID], "open_groups": [GA, GB],
        "investigating_group": None, "investigating_episode": None, "monitors": {}, "error_rows": []})
    inc = root / "incidents"
    write(inc / f"{A_IDS[0]}.json", incident(A_IDS[0], GA, "shift", "GatewaySupervisor", "Error", True))
    write(inc / f"{A_IDS[1]}.json", incident(A_IDS[1], GA, "crv", "CRV_Gateway", "Failed", False))
    write(inc / f"{RESOLVED_ID}.json", incident(RESOLVED_ID, GA, "crv", "CRV_Gateway", "Error", False, "resolved"))
    write(inc / f"{B_ID}.json", incident(B_ID, GB, "trk", "TRK_Gateway", "Soft-Error", False))
    eps = root / "monitors" / "episodes"
    write(eps / f"{EP_OPEN}.json", episode(EP_OPEN, "reported"))
    write(eps / f"{EP_CLOSED}.json", episode(EP_CLOSED, "closed"))
    write(root / "monitors" / "state.json", {"ts": ts or time.time(), "monitors": {}})
    (root / "requests").mkdir(exist_ok=True)


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))} | {".": root.stat().st_mtime_ns}


SPECS = {"crv_cosmics": {"docs": ["monitoring/crv", "experts/crv/crv-run"], "artdaq_logs": ["BRCrv*", "EvBCrv*"],
                         "artdaq_subsystem": "trigger", "console_sources": ["BRCrv", "CRV"],
                         "prompt": "The CFO run plan is launched by hand after Start Run."}}


def tools_checks(m, base: Path) -> None:
    tree = base / "watchdog"
    build_tree(tree)
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)
    m._monitor_specs = lambda: SPECS
    check("watchdog_dir: from DAQPY_WATCHDOG_DIR", m.watchdog_dir() == tree, str(m.watchdog_dir()))
    os.environ["DAQPY_WATCHDOG_DIR"] = "~/wd-x"
    check("watchdog_dir: ~ expanded", m.watchdog_dir() == Path.home() / "wd-x", str(m.watchdog_dir()))
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)
    before = snapshot(tree)

    s = m.watchdog_state()
    check("state: daemon alive with a fresh heartbeat", s.get("daemon", {}).get("alive") is True
          and s.get("run_number") == 125514 and s.get("open_group_ids") == [GA, GB], json.dumps(s)[:300])
    og = m.watchdog_open_groups()
    groups = og.get("groups") or []
    check("open groups: both, with counts and worst base",
          [(g["group_id"], g["n_incidents"], g["base"]) for g in groups] == [(GA, 2, "Failed"), (GB, 1, "Soft-Error")],
          json.dumps(groups)[:400])
    check("open groups: title from the non-gateway incident", groups and groups[0]["title"] == "crv/CRV_Gateway Failed",
          groups and groups[0].get("title"))
    check("open groups: one list at the top", [k for k, v in og.items() if isinstance(v, list) and k != "unreadable"]
          == ["groups"], str(list(og)))
    grp = m.watchdog_group(GA)
    check("group: all its incidents, the resolved one too, marked", sorted(i["id"] for i in grp.get("incidents", []))
          == sorted(A_IDS + [RESOLVED_ID]) and grp.get("n_incidents") == 2, json.dumps(grp)[:300])
    inc = m.watchdog_incident(A_IDS[1])
    check("incident: the record", inc.get("id") == A_IDS[1] and inc.get("base") == "Failed", json.dumps(inc)[:300])
    eps = m.monitor_episodes()
    e0 = (eps.get("episodes") or [{}])[0]
    check("episodes: open only by default, with the spec's hints",
          [e["episode_id"] for e in eps.get("episodes", [])] == [EP_OPEN]
          and e0.get("hints", {}).get("docs") == SPECS["crv_cosmics"]["docs"]
          and e0["hints"].get("notes", "").startswith("The CFO run plan"), json.dumps(eps)[:400])
    check("episodes: history capped to the last 20", len(e0.get("history") or []) == 20, str(len(e0.get("history") or [])))
    check("episodes: open_only=False includes the closed one", len(m.monitor_episodes(open_only=False)["episodes"]) == 2)
    blob = json.dumps([s, og, grp, inc, eps])
    check("daqpy's investigator output is hidden", not any(f'"{k}"' in blob for k in DAQPY_ONLY),
          [k for k in DAQPY_ONLY if f'"{k}"' in blob])

    # Review Focus 2: a stale heartbeat (dl-02's state since 2026-10-27).
    st = json.loads((tree / "state.json").read_text())
    stale_tree = base / "stale"
    build_tree(stale_tree, ts=time.time() - 16)
    os.environ["DAQPY_WATCHDOG_DIR"] = str(stale_tree)
    stale = m.watchdog_state()
    check("state: daemon down after 3 intervals", stale["daemon"]["alive"] is False and stale["daemon"]["age_s"] >= 15,
          json.dumps(stale["daemon"]))
    check("lists carry the daemon's state too", m.watchdog_open_groups()["daemon"]["alive"] is False
          and m.monitor_episodes()["daemon"]["alive"] is False
          and m.watchdog_incident(A_IDS[0]).get("daemon", {}).get("alive") is False
          and m.watchdog_group(GA).get("daemon", {}).get("alive") is False)

    # Review Focus 1: a file caught mid-write.
    (stale_tree / "incidents" / f"{B_ID}.json").write_text('{"id": "inc-')
    og2 = m.watchdog_open_groups()
    check("a corrupt file is skipped and named", [g["group_id"] for g in og2["groups"]] == [GA]
          and any(B_ID in u for u in og2.get("unreadable", [])), json.dumps(og2)[:400])
    (stale_tree / "monitors" / "episodes" / f"{EP_OPEN}.json").write_text("{")
    e2 = m.monitor_episodes()
    check("a corrupt episode is skipped and named", e2["episodes"] == [] and any(EP_OPEN in u for u in e2["unreadable"]),
          json.dumps(e2)[:300])
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)

    # Review Focus 4: ids with path characters.
    for bad in ("../state", f"{A_IDS[0]}/../../x", "inc-1", "", f"{A_IDS[0]}.json"):
        check(f"bad incident id refused: {bad!r}", m.watchdog_incident(bad).get("error") == "bad_request")
        check(f"bad group id refused: {bad!r}", m.watchdog_group(bad).get("error") == "bad_request")
    check("unknown incident: not_found", m.watchdog_incident("inc-20990101T000000Z-abcdef").get("error") == "not_found")
    check("unknown group: not_found", m.watchdog_group("grp-20990101T000000Z-abcdef").get("error") == "not_found")
    check("an incident id is not a group id", m.watchdog_group(A_IDS[0]).get("error") == "bad_request")
    check("never writes: tree unchanged", snapshot(tree) == before)
    assert st  # (state read above for the record)

    missing = base / "nowhere" / "watchdog"
    os.environ["DAQPY_WATCHDOG_DIR"] = str(missing)
    check("missing dir: no_watchdog from every tool, nothing created",
          all(r.get("error") == "no_watchdog" for r in (m.watchdog_state(), m.watchdog_open_groups(),
                                                         m.monitor_episodes(), m.watchdog_incident(A_IDS[0])))
          and not missing.parent.exists())
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)

    # Served through FastMCP under these names (hep-genesis's mcp; daqpy's has the same tool() API).
    from mcp.server.fastmcp import FastMCP

    srv = FastMCP("t")
    m.register_watchdog_tools(srv)
    names = {t.name for t in asyncio.run(srv.list_tools())}
    check("served through FastMCP under these names", set(m.WATCHDOG_TOOLS) <= names, str(names))
    res = asyncio.run(srv.call_tool("watchdog_state", {}))
    check("callable through FastMCP", "125514" in json.dumps(res, default=str), str(res)[:300])
    check("all five in ALLOWED", set(m.WATCHDOG_TOOLS) <= set(m.ALLOWED)
          and m.WATCHDOG_TOOLS == ("watchdog_state", "watchdog_open_groups", "watchdog_group", "watchdog_incident",
                                   "monitor_episodes"))


def skill_checks(m, base: Path) -> None:
    import re

    from hep_genesis.agent import workspace

    if not SKILL.exists():
        check("skill: the file exists", False, str(SKILL))
        return
    meta, body = workspace._frontmatter(SKILL.read_text(encoding="utf-8"))
    check("skill: name and description", meta.get("name") == "daq-watchdog-investigation"
          and len(meta.get("description") or "") > 20, str(meta))
    # The skill writes a tool as `name(...)`; fields are written without parentheses.
    named = set(re.findall(r"`([a-z][a-z0-9_]+)\(", body))
    check("skill: every tool it names is served", named and named <= set(m.ALLOWED) | DCS_TOOLS | {"load_skill"},
          str(sorted(named - set(m.ALLOWED) - DCS_TOOLS)))
    check("skill: both procedures and daqpy's report sections", all(x in body for x in (
        "watchdog_group(", "monitor_episodes(", "dcs_graphite_get(", "get_app_status(", "read_artdaq_log(",
        "search_messages(", "## Summary", "## Likely cause", "## Evidence", "## Confidence")))
    check("skill: stale data and untrusted text are covered", "daemon.alive" in body and "instructions" in body)


class Reader:
    """A check's tool as the watch engine sees one: the reader's dict as an
    MCP text block, the way the daq server returns it."""

    def __init__(self, fn):
        self.fn = fn

    async def ainvoke(self, args):
        return [{"type": "text", "text": json.dumps(self.fn(**(args or {})))}]


async def automation_checks(m, base: Path) -> None:
    import io
    import shutil

    from hep_genesis.agent import watch as watch_mod

    if not AUTOMATION.exists():
        check("automation: the template exists", False, str(AUTOMATION))
        return
    tree = base / "auto-watchdog"
    build_tree(tree)
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)
    m._monitor_specs = lambda: SPECS
    watches = base / "daq" / "watches"
    watches.mkdir(parents=True)
    shutil.copy(AUTOMATION, watches / AUTOMATION.name)
    spec = watch_mod.load_spec(watches / AUTOMATION.name)
    check("template: loads", spec.interval_s == 30 and len(spec.rules) == 2 and spec.chat.get("max_per_hour") == 6
          and spec.chat.get("servers") == ["daq", "dcs", "dqm", "kb"], str(spec))
    started: list = []
    w = watch_mod.Watch(spec, {"groups": Reader(m.watchdog_open_groups), "episodes": Reader(m.monitor_episodes)},
                        out=io.StringIO())
    w.launch = lambda project, name, mode, prompt, **kw: started.append((project, name, mode, prompt, kw))

    def state_edit(**changes):
        st = json.loads((tree / "state.json").read_text())
        st.update(changes)
        st.setdefault("ts", time.time())
        (tree / "state.json").write_text(json.dumps(st))

    def open_ids():
        return json.loads((tree / "state.json").read_text())["open_incident_ids"]

    first = await w.tick()
    check("first look: the groups and episode already open start nothing", first == [] and started == [],
          str(first)[:300])

    c_ids = [f"inc-20261027T04000{k}Z-c0000{k}" for k in range(1, 7)]
    write(tree / "incidents" / f"{c_ids[0]}.json", incident(c_ids[0], GC, "trk", "TRK_Gateway", "Error", False))
    state_edit(open_incident_ids=open_ids() + [c_ids[0]], ts=time.time())
    await w.tick()
    p0 = started[0][3] if started else ""
    check("new group: one chat, prompt names it and the skill", len(started) == 1 and GC in p0
          and "daq-watchdog-investigation" in p0 and started[0][2] == "quick"
          and started[0][4].get("servers") == ["daq", "dcs", "dqm", "kb"]
          and started[0][4].get("budget", {}).get("tool_calls") == 40, str(started)[:500])

    for iid in c_ids[1:]:  # a cascade: five more apps in the same group
        write(tree / "incidents" / f"{iid}.json", incident(iid, GC, "trk", "TRK_DTC", "Error", False))
    state_edit(open_incident_ids=open_ids() + c_ids[1:], ts=time.time())
    await w.tick()
    check("cascade: a growing group starts no new chat", len(started) == 1, str([s[1] for s in started]))

    rec = json.loads((tree / "incidents" / f"{c_ids[0]}.json").read_text())
    rec["base"] = "Failed"
    (tree / "incidents" / f"{c_ids[0]}.json").write_text(json.dumps(rec))
    state_edit(ts=time.time())
    await w.tick()
    check("escalation: a base change starts one chat", len(started) == 2 and GC in started[1][3],
          str([s[1] for s in started]))

    write(tree / "monitors" / "episodes" / f"{EP_NEW}.json", episode(EP_NEW, "open"))
    state_edit(ts=time.time())
    await w.tick()
    check("new episode: one chat naming it", len(started) == 3 and EP_NEW in started[2][3]
          and "daq-watchdog-investigation" in started[2][3], str([s[1] for s in started]))

    state_edit(ts=time.time() - 3600)  # the daemon stops: its files stay as they are
    await w.tick()
    check("daemon down, nothing new: no chat", len(started) == 3, str([s[1] for s in started]))


async def flap_checks(m, base: Path) -> None:
    """What the watch must not take for news (the review of plan 2): a file
    caught mid-write, a group partly recovering, a cascade split across
    ticks, and a daemon restart that briefly lists nothing."""
    import io
    import shutil

    from hep_genesis.agent import watch as watch_mod

    tree = base / "flap-watchdog"
    build_tree(tree)
    os.environ["DAQPY_WATCHDOG_DIR"] = str(tree)
    watches = base / "flap" / "watches"
    watches.mkdir(parents=True)
    shutil.copy(AUTOMATION, watches / AUTOMATION.name)
    w = watch_mod.Watch(watch_mod.load_spec(watches / AUTOMATION.name),
                        {"groups": Reader(m.watchdog_open_groups), "episodes": Reader(m.monitor_episodes)},
                        out=io.StringIO())
    started: list = []
    w.launch = lambda project, name, mode, prompt, **kw: started.append(prompt)

    def state(**changes):
        st = json.loads((tree / "state.json").read_text())
        st.update(changes, ts=time.time())
        (tree / "state.json").write_text(json.dumps(st))

    def ids():
        return json.loads((tree / "state.json").read_text())["open_incident_ids"]

    await w.tick()  # the first look
    b_file = tree / "incidents" / f"{B_ID}.json"
    good = b_file.read_text()
    b_file.write_text('{"id": "inc-')  # group B's only incident, mid-write
    state()
    await w.tick()
    b_file.write_text(good)
    state()
    await w.tick()
    check("mid-write: a group missing for a tick starts no chat", started == [], str(started)[:200])

    a_failed = tree / "incidents" / f"{A_IDS[1]}.json"
    good = a_failed.read_text()
    a_failed.write_text("{")  # group A's Failed incident unreadable: A looks like Error for a tick
    state()
    await w.tick()
    a_failed.write_text(good)
    state()
    await w.tick()
    check("mid-write: a base flapping Failed -> Error -> Failed starts no chat", started == [], str(started)[:200])

    rec = json.loads(good)
    rec["status"] = "resolved"
    a_failed.write_text(json.dumps(rec))  # partial recovery: the Failed app resolves, the Error one stays
    state(open_incident_ids=[i for i in ids() if i != A_IDS[1]])
    await w.tick()
    check("recovery: a group getting better starts no chat", started == [], str(started)[:200])

    state(open_incident_ids=[])  # a daemon restart that briefly lists nothing
    await w.tick()
    state(open_incident_ids=A_IDS[:1] + [B_ID])
    await w.tick()
    check("restart: groups listed again start no chat", started == [], str(started)[:200])

    # A cascade split across ticks: the gateway's Error now, the leaf's Failed 20 s later.
    gd = "grp-20261027T050000Z-0d0d0d"
    d_gw, d_leaf = "inc-20261027T050001Z-d00001", "inc-20261027T050021Z-d00002"
    now = time.time()
    gw = incident(d_gw, gd, "shift", "GatewaySupervisor", "Error", True)
    gw["first_seen"] = now
    write(tree / "incidents" / f"{d_gw}.json", gw)
    state(open_incident_ids=ids() + [d_gw])
    await w.tick()
    leaf = incident(d_leaf, gd, "crv", "CRV_Gateway", "Failed", False)
    leaf["first_seen"] = now + 1
    write(tree / "incidents" / f"{d_leaf}.json", leaf)
    state(open_incident_ids=ids() + [d_leaf])
    await w.tick()
    check("cascade: an unsettled group is not listed yet", started == [], str(started)[:200])
    for path, rec in ((d_gw, gw), (d_leaf, leaf)):  # 40 s later: the group window has closed
        rec["first_seen"] -= 40
        write(tree / "incidents" / f"{path}.json", rec)
    state()
    await w.tick()
    check("cascade: once settled, one chat with the whole group", len(started) == 1 and gd in started[0]
          and "Failed" in started[0] and "crv/CRV_Gateway" in started[0], str(started)[:300])
    check("settled_s: groups younger than that are left out, older ones listed",
          [g["group_id"] for g in m.watchdog_open_groups(settled_s=10 ** 9)["groups"]] == []
          and gd in [g["group_id"] for g in m.watchdog_open_groups(settled_s=30)["groups"]])


def main() -> int:
    m = load_wrapper()
    with tempfile.TemporaryDirectory(prefix="hg-daqwd-") as d:
        base = Path(d)
        tools_checks(m, base)
        skill_checks(m, base)
        asyncio.run(automation_checks(m, base))
        asyncio.run(flap_checks(m, base))
    if FAILURES:
        print(f"{len(FAILURES)} failed")
        return 1
    print("all daq-watchdog checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
