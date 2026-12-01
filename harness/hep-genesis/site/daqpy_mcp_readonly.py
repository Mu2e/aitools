"""Read-only daqpy MCP server for hep-genesis: the live Mu2e DAQ (OTS run control).

Run it with daqpy's own interpreter: daqpy needs mcp>=2 and hep-genesis
mcp<2, so it is always a separate stdio process. On mu2e-dl-02, in
servers.json (``--list`` prints the tool names for ``include_tools``):

    {"name": "daq", "transport": "stdio",
     "command": "/home/mu2eshift/ots_ops/daqpy/.venv/bin/python",
     "args": ["-I", "/data/archi/hep-genesis/hg/current/site/daqpy_mcp_readonly.py"],
     "include_tools": [...]}

It inherits the web server's environment, which must carry the OTS setup
(dl-02's start.sh sources ~/ots_ops/setup_ots.sh); the run-log tools appear
only when that includes the run-info DB (OTSDAQ_RUNINFO_DATABASE_*). The OTS
session is daqpy's usual one (`daqpy ots login` on the host).

Differences from stock ``daqpy-mcp-stdio``:

- FE macros (``run_fe_macro``, acts on hardware) and run-log comments
  (``runlog_add_comment``) are never registered, whatever the environment
  says, and ``send_chat`` (posts to the operators' OTS chat) is removed.
- Three tools build shell commands from their arguments: daqpy runs them
  with ``bash -c`` or ``ssh <host> <cmd>``, with the value unquoted or in
  double quotes, so ``$(...)``, quotes, spaces or a host starting with ``-``
  (an ssh option such as ProxyCommand) would run commands on dl-02 or a DAQ
  host. They are replaced by wrappers with the same names and arguments that
  refuse anything outside a plain character set:
    read_artdaq_log       host: a host name; path: an absolute ``*.log`` or
                          ``launch_attempt_*`` path (what run records list)
    read_run_record_file  filename: a plain file name
    search_logs           pattern: one token, no spaces or shell characters
- Five tools read the files daqpy's watchdog daemon writes (state.json,
  incidents/, monitors/episodes/ under DAQPY_WATCHDOG_DIR) and never write
  anything there (the daemon is their only writer): watchdog_state,
  watchdog_open_groups, watchdog_group, watchdog_incident, monitor_episodes.
  They leave out daqpy's own investigator output (report_md, summary,
  chat_id, investigations), so an investigation here can't copy it. They are
  plain functions that need no daqpy (backend/tests/daq_watchdog_check.py).
- Anything not in ALLOWED is removed, so a tool a later daqpy adds stays off
  until it has been reviewed here.

    python -I daqpy_mcp_readonly.py          # serve on stdio
    python -I daqpy_mcp_readonly.py --list   # print the tools it serves, exit
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("daqpy_mcp_readonly")

# Every tool this server may offer, by daqpy's names. Reviewed against daqpy
# 6a31d10 (mu2e-dl-02, 2026-11-18); the runlog_* four exist only with the
# run-info DB configured.
ALLOWED = (
    # state and status
    "get_current_state", "get_app_status", "get_system_messages",
    # MessageFacility messages
    "list_message_sources", "search_messages",
    # gateway logs
    "list_log_files", "read_log", "search_logs",
    # artdaq processes
    "list_artdaq_processes", "get_artdaq_stats", "read_artdaq_log", "list_artdaq_fcl_files",
    # DAQInterface run records
    "list_run_records", "get_run_record", "read_run_record_file",
    # online run log (run-info DB)
    "runlog_find", "runlog_run", "runlog_config", "runlog_trigger_menu",
    # front ends (list only) and operator docs
    "get_fe_macro_list", "list_docs", "read_doc",
    # the watchdog daemon's files, read only (below)
    "watchdog_state", "watchdog_open_groups", "watchdog_group", "watchdog_incident", "monitor_episodes",
)

_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*")
# Past-run logs as run records list them: artdaq logs (*.log) and pmt's
# launch_attempt_<host>_<user>_partition<N>_<time> files.
_LOG_PATH = re.compile(r"/[A-Za-z0-9._/+-]*(\.log|/launch_attempt_[A-Za-z0-9._+-]+)")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
_TOKEN = re.compile(r"[A-Za-z0-9_.:,=+@%/-]+")


def _bad(message: str) -> dict[str, Any]:
    return {"error": "bad_request", "message": message}


def _names(mcp) -> set[str]:
    return {t.name for t in asyncio.run(mcp.list_tools())}


# ---------------------------------------------------------------- watchdog
# The files watchdogd writes, as daqpy 6a31d10 (mu2e-dl-02) writes them:
# daqpy/watchdog/{paths,incidents,daemon}.py and watchdog/monitors/store.py.

WATCHDOG_TOOLS = ("watchdog_state", "watchdog_open_groups", "watchdog_group", "watchdog_incident",
                  "monitor_episodes")
_INC_ID = re.compile(r"inc-\d{8}T\d{6}Z-[0-9a-f]{6}")
_GRP_ID = re.compile(r"grp-(\d{8}T\d{6}Z)-[0-9a-f]{6}")
_EP_ID = re.compile(r"ep-\d{8}T\d{6}Z-[0-9a-f]{6}")
ACTIVE_STATUSES = ("open", "investigating", "reported", "failed")  # daqpy's, incidents and episodes
_DAQPY_AGENT_FIELDS = ("report_md", "summary", "chat_id", "investigations")
_BASE_RANK = {"Failed": 3, "Error": 2, "Soft-Error": 1}
DOWN_AFTER_INTERVALS = 3.0  # daqpy paths.daemon_online
LIST_TEXT, FULL_TEXT = 300, 2000
HISTORY_KEEP = 20
EPISODE_SCAN = 500  # newest episode files looked at


def watchdog_dir() -> Path:
    """DAQPY_WATCHDOG_DIR (``~`` expanded), else ~/.daqpy/watchdog — as daqpy."""
    raw = os.environ.get("DAQPY_WATCHDOG_DIR")
    return Path(raw).expanduser() if raw else Path.home() / ".daqpy" / "watchdog"


def _load(path: Path) -> tuple[dict | None, str | None]:
    """(record, None); (None, None) when missing; (None, why) when unreadable
    (e.g. caught while the daemon rewrites it)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as exc:
        return None, f"{path.name}: {type(exc).__name__}"
    if not isinstance(data, dict):
        return None, f"{path.name}: not a record"
    return data, None


def _no_watchdog(d: Path) -> dict[str, Any]:
    return {"error": "no_watchdog", "message": f"no watchdog state in {d}: daqpy's watchdog daemon is not set up "
                                               "on this host, or DAQPY_WATCHDOG_DIR points elsewhere"}


def _cut(text: Any, n: int) -> Any:
    return text[:n] + " …" if isinstance(text, str) and len(text) > n else text


def _true(v: Any) -> bool:
    return v is True or str(v).lower() == "true"


def _daemon(state: dict) -> dict[str, Any]:
    interval = float(state.get("interval") or 5.0)
    age = time.time() - float(state.get("ts") or 0)
    return {"alive": age < DOWN_AFTER_INTERVALS * interval, "age_s": int(age), "interval": interval,
            "health": state.get("health"), "last_error": state.get("last_error"), "pid": state.get("pid"),
            "agent": state.get("agent")}


def _state() -> tuple[dict | None, dict | None]:
    """(state.json, None) or (None, the error to return)."""
    d = watchdog_dir()
    state, err = _load(d / "state.json")
    if state is None:
        return None, ({"error": "unreadable", "message": err} if err else _no_watchdog(d))
    return state, None


def _incident(rec: dict, text: int) -> dict[str, Any]:
    out = {k: v for k, v in rec.items() if k not in _DAQPY_AGENT_FIELDS}
    out["error_text"] = _cut(rec.get("error_text"), text)
    return out


def _group(gid: str, incidents: list[dict]) -> dict[str, Any]:
    """A group from its incidents (daqpy keeps no group file): the title from
    the first non-gateway incident, the worst base of the active ones."""
    incs = sorted(incidents, key=lambda i: float(i.get("first_seen") or 0))
    active = [i for i in incs if i.get("status") in ACTIVE_STATUSES]
    lead = next((i for i in incs if not _true(i.get("is_gateway"))), incs[0])
    worst = max((active or incs), key=lambda i: _BASE_RANK.get(i.get("base"), 0))
    return {"group_id": gid, "title": f"{lead.get('subsystem')}/{lead.get('app')} {lead.get('base')}",
            "base": worst.get("base"), "active": bool(active),
            "subsystems": sorted({str(i.get("subsystem")) for i in incs}),
            "apps": sorted({str(i.get("app")) for i in incs}), "n_incidents": len(active),
            "first_seen_iso": incs[0].get("first_seen_iso"),
            "last_seen_iso": max(incs, key=lambda i: float(i.get("last_seen") or 0)).get("last_seen_iso"),
            "run_number": lead.get("run_number"), "fsm_state": lead.get("fsm_state"),
            "error_text": _cut(lead.get("error_text"), LIST_TEXT), "incident_ids": [i.get("id") for i in incs]}


def watchdog_state() -> dict[str, Any]:
    """The DAQ watchdog daemon now: whether it is alive (``daemon.alive``; when
    false, everything the watchdog tools return is as old as ``daemon.age_s``),
    the FSM state and run number it last saw, its open incident groups, and
    the apps it last saw in Failed/Error/Soft-Error."""
    state, err = _state()
    if err:
        return err
    rows = [{**r, "error_text": _cut(r.get("error_text"), LIST_TEXT)} for r in state.get("error_rows") or []
            if isinstance(r, dict)]
    return {"daemon": _daemon(state), "fsm_state": state.get("fsm_state"), "run_number": state.get("run_number"),
            "run_number_raw": state.get("run_number_raw"), "open_group_ids": list(state.get("open_groups") or []),
            "open_incidents": len(state.get("open_incident_ids") or []),
            "investigating_group": state.get("investigating_group"),
            "investigating_episode": state.get("investigating_episode"), "error_rows": rows[:20]}


def watchdog_open_groups(settled_s: float = 0) -> dict[str, Any]:
    """The watchdog's open incident groups (apps that went to Failed, Error or
    Soft-Error within ~25 s of each other), oldest first: ``group_id``,
    ``title`` (the first non-gateway app), the worst ``base``, ``subsystems``,
    ``apps``, ``n_incidents``, first/last seen, run number, FSM state and the
    error text. ``watchdog_group`` has every incident of one. ``settled_s``:
    leave out a group whose newest incident is younger than that (one that
    may still be growing: the watchdog groups incidents over 25 s)."""
    state, err = _state()
    if err:
        return err
    d, unreadable, by_group = watchdog_dir() / "incidents", [], {}
    for iid in state.get("open_incident_ids") or []:
        if not isinstance(iid, str) or not _INC_ID.fullmatch(iid):
            continue
        rec, why = _load(d / f"{iid}.json")
        if why:
            unreadable.append(why)
        if rec and rec.get("group_id"):
            by_group.setdefault(str(rec["group_id"]), []).append(rec)
    young = time.time() - float(settled_s or 0)
    groups = sorted((_group(g, incs) for g, incs in by_group.items()
                     if not settled_s or max(float(i.get("first_seen") or 0) for i in incs) <= young),
                    key=lambda g: g["first_seen_iso"] or "")
    return {"daemon": _daemon(state), "groups": groups, "unreadable": unreadable}


def watchdog_group(group_id: str) -> dict[str, Any]:
    """One incident group, with every incident in it (``status`` tells the
    active ones: open, investigating, reported, failed). ``group_id`` as
    listed by watchdog_open_groups (grp-YYYYmmddTHHMMSSZ-xxxxxx)."""
    m = _GRP_ID.fullmatch(group_id or "")
    if not m:
        return _bad("group_id must be an id as listed by watchdog_open_groups (grp-YYYYmmddTHHMMSSZ-xxxxxx)")
    state, err = _state()
    if err:
        return err
    # Its incidents start within daqpy's 25 s group window: look at the files
    # from a minute before the group's id to a day after, not all of them.
    t0 = calendar.timegm(time.strptime(m.group(1), "%Y%m%dT%H%M%SZ"))
    lo, hi = (f"inc-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(t))}" for t in (t0 - 60, t0 + 86400))
    incs, unreadable = [], []
    for p in sorted((watchdog_dir() / "incidents").glob("inc-*.json")):
        if not lo <= p.stem <= hi:
            continue
        rec, why = _load(p)
        if why:
            unreadable.append(why)
        if rec and rec.get("group_id") == group_id:
            incs.append(rec)
    if not incs:
        return {"error": "not_found", "message": f"no incidents in group {group_id}"}
    return {**_group(group_id, incs), "daemon": _daemon(state),
            "incidents": [_incident(i, FULL_TEXT) for i in sorted(incs, key=lambda i: float(i.get("first_seen") or 0))],
            "unreadable": unreadable}


def watchdog_incident(incident_id: str) -> dict[str, Any]:
    """One watchdog incident: the app, its subsystem, ``base`` (Failed, Error,
    Soft-Error), the error text, first/last seen, status, run number."""
    if not _INC_ID.fullmatch(incident_id or ""):
        return _bad("incident_id must be an id as listed by watchdog_group (inc-YYYYmmddTHHMMSSZ-xxxxxx)")
    state, err = _state()
    if err:
        return err
    rec, why = _load(watchdog_dir() / "incidents" / f"{incident_id}.json")
    if why:
        return {"error": "unreadable", "message": why}
    if rec is None:
        return {"error": "not_found", "message": f"no incident {incident_id}"}
    return {**_incident(rec, FULL_TEXT), "daemon": _daemon(state)}


def _monitor_specs() -> dict[str, dict]:
    """daqpy's run-monitor specs (watchdog/monitors/specs/*.toml and
    DAQPY_MONITORS_DIR), by name; {} without daqpy or on any error."""
    try:
        from daqpy.watchdog.monitors.spec import load_specs

        return {name: (s.to_dict() if hasattr(s, "to_dict") else dict(vars(s))) for name, s in load_specs().items()}
    except Exception as exc:  # noqa: BLE001 - hints are optional
        log.info("monitor specs not loaded: %s", exc)
        return {}


def monitor_episodes(open_only: bool = True, limit: int = 20) -> dict[str, Any]:
    """Run-monitor episodes (a monitor that tripped, or never armed, on a run
    while OTS looked healthy), newest first: the failing conditions, the
    value history before it, and ``hints`` from the monitor's spec — shifter
    ``docs`` to read, ``artdaq_logs`` label patterns and the
    ``artdaq_subsystem`` they run in, ``console_sources``, and ``notes`` (the
    experts' notes on this kind of run). ``open_only``: active episodes only."""
    state, err = _state()
    if err:
        return err
    specs, episodes, unreadable = _monitor_specs(), [], []
    files = sorted((watchdog_dir() / "monitors" / "episodes").glob("ep-*.json"), reverse=True)[:EPISODE_SCAN]
    for p in files:
        if len(episodes) >= max(1, int(limit)):
            break
        if not _EP_ID.fullmatch(p.stem):
            continue
        rec, why = _load(p)
        if why:
            unreadable.append(why)
        if rec is None or (open_only and rec.get("status") not in ACTIVE_STATUSES):
            continue
        spec = specs.get(str(rec.get("monitor"))) or {}
        ep = {k: v for k, v in rec.items() if k not in _DAQPY_AGENT_FIELDS and k not in ("id", "history", "events")}
        ep = {"episode_id": rec.get("id"), **ep, "title": rec.get("title") or spec.get("title"),
              "active": rec.get("status") in ACTIVE_STATUSES,
              "history": list(rec.get("history") or [])[-HISTORY_KEEP:],
              "hints": {"docs": list(spec.get("docs") or []), "artdaq_logs": list(spec.get("artdaq_logs") or []),
                        "artdaq_subsystem": spec.get("artdaq_subsystem") or spec.get("subsystem"),
                        "console_sources": list(spec.get("console_sources") or []),
                        "notes": (spec.get("prompt") or "").strip()}}
        episodes.append(ep)
    return {"daemon": _daemon(state), "episodes": episodes, "unreadable": unreadable}


def register_watchdog_tools(mcp) -> None:
    """Serve the five watchdog readers on ``mcp`` (a FastMCP)."""
    for fn in (watchdog_state, watchdog_open_groups, watchdog_group, watchdog_incident, monitor_episodes):
        mcp.tool(name=fn.__name__)(fn)


def build():
    from daqpy.mcp.server import build_mcp
    from daqpy.mcp.tools import artdaq, logs, run_records

    mcp = build_mcp("daqpy-mcp-readonly", allow_fe_macros=False, runlog_read_only=True)

    def read_artdaq_log(label: str | None = None, tail: int | None = 100, art: bool = False,
                        subsystem: str | None = None, host: str | None = None,
                        path: str | None = None) -> dict[str, Any]:
        if host or path:
            if not (host and path):
                return _bad("give both host and path (as listed by get_run_record), or a label")
            if not _HOST.fullmatch(host) or not _LOG_PATH.fullmatch(path) or ".." in path:
                return _bad("host must be a host name and path a log path (*.log or launch_attempt_*), "
                            "exactly as listed by get_run_record")
        return artdaq.read_artdaq_log(label=label, tail=tail, art=art, subsystem=subsystem,
                                      host=host, path=path)

    def read_run_record_file(run_number: int, filename: str,
                             subsystem: str | None = None) -> dict[str, Any]:
        if not _FILENAME.fullmatch(filename or ""):
            return _bad("filename must be a plain file name as listed by get_run_record "
                        "(letters, digits, . _ + -)")
        return run_records.read_run_record_file_tool(run_number=run_number, filename=filename,
                                                     subsystem=subsystem)

    def search_logs(pattern: str, include_art: bool = False, context_lines: int = 2,
                    max_per_file: int = 50, max_total: int = 500) -> dict[str, Any]:
        if not _TOKEN.fullmatch(pattern or ""):
            return _bad("pattern must be one literal token: letters, digits and _ . : , = + @ % / - "
                        "(no spaces or quotes). For free text in DAQ messages use search_messages.")
        return logs.search_logs(pattern=pattern, include_art=include_art, context_lines=context_lines,
                                max_per_file=max_per_file, max_total=max_total)

    read_artdaq_log.__doc__ = (artdaq.read_artdaq_log.__doc__ or "") + (
        "\n    Past-run logs: host and path exactly as get_run_record lists them (*.log or launch_attempt_*).\n")
    read_run_record_file.__doc__ = run_records.read_run_record_file_tool.__doc__
    search_logs.__doc__ = (logs.search_logs.__doc__ or "") + (
        "\n    ``pattern`` is one token without spaces or quotes (e.g. an error code, a run\n"
        "    number, a process label); for free-text searches of DAQ messages use search_messages.\n")

    for fn in (read_artdaq_log, read_run_record_file, search_logs):
        mcp.remove_tool(fn.__name__)
        mcp.tool(name=fn.__name__)(fn)
    register_watchdog_tools(mcp)

    for name in sorted(_names(mcp) - set(ALLOWED)):
        mcp.remove_tool(name)
        log.info("not served (not in ALLOWED): %s", name)
    missing = sorted(set(ALLOWED) - _names(mcp))
    if missing:
        log.info("not available on this host: %s", ", ".join(missing))
    return mcp


def main() -> None:
    # stdout is the MCP transport: log to stderr only, quietly by default.
    level = getattr(logging, os.environ.get("DAQPY_MCP_LOG_LEVEL", "WARNING").upper(), logging.WARNING)
    logging.basicConfig(level=level, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    for noisy in ("mcp", "mcp.server", "mcp.server.lowlevel.server"):
        logging.getLogger(noisy).setLevel(level)
    mcp = build()
    if "--list" in sys.argv[1:]:
        print("\n".join(sorted(_names(mcp))))
        return
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
