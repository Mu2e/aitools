"""epics-mcp: read-only streamable-HTTP MCP server for the Mu2e EPICS archive."""

from __future__ import annotations

import argparse
import difflib
import functools
import importlib.metadata
import logging
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import mcplog
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mikey import build_auth_kwargs

from . import timeline
from .reader import (
    DEFAULT_DBNAME,
    DEFAULT_QE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    Channel,
    EpicsReader,
    Sample,
)

LOGGER = logging.getLogger("epics_mcp")

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8012

LOCAL_TZ_NAME = "America/Chicago"
LOCAL_TZ = ZoneInfo(LOCAL_TZ_NAME)

DEFAULT_SEARCH_LIMIT = 50
MAX_SEARCH_LIMIT = 500
MAX_PATTERNS = 40
DEFAULT_POINTS = 200
MAX_POINTS = 2000
MAX_VALUE_NAMES = 50
# Rows read from the database to reduce one timeline. Query Engine cannot
# aggregate, so statistics need every row, and this many take up to about 20 s.
DEFAULT_MAX_SCAN_ROWS = 300_000

INSTRUCTIONS = f"""
Read-only access to the Mu2e EPICS archive (slow controls / DCS history):
temperatures, voltages, currents, power distribution, computer status, DAQ
counters, weather, building and accelerator readings, as recorded over time.

FLOW: search_variables to find exact names, then get_timeseries for a history
between two times, or get_value_at for the value at one moment (or now).
get_variable_info gives units, limits and the time range that has data.

TIMES: everything is Fermilab local time ({LOCAL_TZ_NAME}). A time given
without an offset is read as local, a bare date is midnight at the START of
that day, and results carry an explicit offset. Other Mu2e servers (dqm,
agentlog, memory) use UTC, so keep the offset when passing times between them.

VALUES ARE STORED ON CHANGE. No sample for hours usually means the value held,
not that data is missing. The value at time T is the last sample before T.

BAD DATA: severity INVALID or UNDEFINED marks a stored number (nearly always
0.0) that is a placeholder, not a reading. Those are returned as null with the
reason in `flag`, and are excluded from statistics. Archive_Off and
Disconnected flags mark times when the archiver was not recording. Severity
MINOR or MAJOR means a reading outside its limits. A few channels also archive
garbage words that way (a board at 528455816 degC), which ruin a mean: prefer
the median and percentiles, and look at an implausible min or max before
reporting it.

SIZE: histories reach millions of samples. get_timeseries returns samples only
if they fit in max_points, and otherwise statistics plus binned min/median/max/mean
shape; narrow the window to see more detail.
""".strip()

mcp = MCPServer("epics", instructions=INSTRUCTIONS, **build_auth_kwargs())

_reader = EpicsReader(
    base_url=os.environ.get("EPICS_MCP_QE_URL", DEFAULT_QE_URL),
    dbname=os.environ.get("EPICS_MCP_DBNAME", DEFAULT_DBNAME),
    timeout_seconds=float(os.environ.get("EPICS_MCP_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)),
)
_state: dict[str, Any] = {
    "max_scan_rows": int(os.environ.get("EPICS_MCP_MAX_SCAN_ROWS", DEFAULT_MAX_SCAN_ROWS)),
}


def _server_version() -> str:
    try:
        return importlib.metadata.version("epics-mcp")
    except importlib.metadata.PackageNotFoundError:
        return "unknown (not installed as a package)"


def _wrap(fn):
    """Turn exceptions into ToolError, whose message reaches the caller; the
    SDK withholds the text of any other exception."""

    @functools.wraps(fn)
    def inner(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as e:
            raise ToolError(f"bad_request: {e}") from e
        except Exception as e:  # noqa: BLE001 -- report anything, with a traceback in the log
            LOGGER.exception("epics-mcp tool %s failed", fn.__name__)
            raise ToolError(f"tool_failed: {type(e).__name__}: {e}") from e

    return inner


# ---- times


def _parse_time(text: str) -> float:
    """Unix time from ISO 8601 or 'now'; local time unless it has an offset."""
    cleaned = text.strip()
    if cleaned.lower() == "now":
        return time.time()
    # datetime.fromisoformat accepts neither Z nor -0500 before Python 3.11
    normal = re.sub(r"[zZ]$", "+00:00", cleaned)
    normal = re.sub(r"(:\d\d(?:\.\d+)?)([+-]\d\d)(\d\d)?$", lambda m: f"{m[1]}{m[2]}:{m[3] or '00'}", normal)
    try:
        when = datetime.fromisoformat(normal)
    except ValueError:
        raise ValueError(
            f"cannot parse time {text!r}; use ISO 8601 such as 2026-12-05T14:30:00 "
            "(Fermilab local time), 2026-12-05T14:30:00-06:00, or 'now'"
        ) from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=LOCAL_TZ)
    return when.timestamp()


def _local(t: float, timespec: str = "milliseconds") -> str:
    # via UTC: rounds to the microsecond the database stores
    when = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(LOCAL_TZ)
    return when.isoformat(timespec=timespec)


def _window(start: str, end: str, days: float | None) -> tuple[float, float]:
    if start and days is not None:
        raise ValueError("give either start or days, not both")
    t1 = _parse_time(end) if end else time.time()
    if start:
        t0 = _parse_time(start)
    else:
        days = 1.0 if days is None else days
        if days <= 0:
            raise ValueError("days must be > 0")
        t0 = t1 - days * 86400
    if t0 >= t1:
        raise ValueError(f"start {_local(t0)} is not before end {_local(t1)}")
    return t0, t1


# ---- names


def _matcher(query: str):
    """Predicate for a search: every whitespace-separated term must match.

    A plain term is a substring of the name or description; one with * or ?
    must match the whole name. Case is ignored.
    """
    tests = []
    for term in query.lower().split():
        if "*" in term or "?" in term:
            regex = re.compile(re.escape(term).replace(r"\*", ".*").replace(r"\?", "."))
            tests.append(lambda name, text, r=regex: r.fullmatch(name) is not None)
        else:
            tests.append(lambda name, text, t=term: t in text)

    def match(c: Channel) -> bool:
        name = c.name.lower()
        text = f"{name}\n{(c.description or '').lower()}"
        return all(test(name, text) for test in tests)

    return match


def _pattern(name: str) -> str:
    """Name with its numbers collapsed, so arrays of like channels group."""
    return re.sub(r"(?<!Mu)\d+", "#", name)


def _find(name: str) -> Channel:
    found = _reader.channels(name)
    if found:
        return found[0]
    names = [c.name for c in _reader.channels()]
    close = [n for n in names if n.lower() == name.lower()]
    close = close or [n for n in names if name.lower() in n.lower()][:5]
    close = close or difflib.get_close_matches(name, names, n=5)
    hint = f"; similar names: {close}" if close else ""
    raise ValueError(f"no variable named {name!r}{hint}. Use search_variables to find names")


# ---- samples


def _row(s: Sample) -> list[Any]:
    return [_local(s.t), s.value if s.kind == "ok" else None, timeline.flag(s)]


def _reading(s: Sample) -> dict[str, Any]:
    when, value, flag = _row(s)
    out = {"time": when, "value": value}
    if flag:
        out["flag"] = flag
    return out


def _trust(s: Sample) -> Sample:
    """Treat a flagged number as a reading, for include_invalid."""
    finite = s.kind == "bad" and s.value == s.value and s.value not in (float("inf"), float("-inf"))
    return s._replace(kind="ok") if finite else s


@mcp.tool(name="get_server_info")
@_wrap
def get_server_info() -> dict[str, Any]:
    """Get epics-mcp version, configuration and limits."""
    return {
        "name": "epics",
        "version": _server_version(),
        "read_only": True,
        "transport": "streamable-http",
        "auth": "mikey" if mcp.settings.auth else "disabled",
        "backend": {
            "query_engine_url": _reader.base_url,
            "dbname": _reader.dbname,
            "web_cache": False,
            "timeout_seconds": _reader.timeout_seconds,
        },
        "timezone": LOCAL_TZ_NAME,
        "limits": {
            "max_points": MAX_POINTS,
            "max_scan_rows": _state["max_scan_rows"],
            "max_search_limit": MAX_SEARCH_LIMIT,
            "max_value_names": MAX_VALUE_NAMES,
        },
    }


@mcp.tool(name="search_variables")
@_wrap
def search_variables(
    query: str = "", limit: int = DEFAULT_SEARCH_LIMIT, offset: int = 0
) -> dict[str, Any]:
    """Search EPICS variable names and descriptions.

    There are over 20,000 variables, named like
    Mu2e:CompStatus:calo-01:DTC0:dtctemp. When the matches do not all fit,
    name_patterns shows what is there with numbers collapsed to '#', which is
    the quickest way to see how to narrow the search. An empty query gives
    that overview for the whole archive.

    Args:
        query: whitespace-separated terms, all of which must match, ignoring
               case. A plain term is a substring of the name or description
               ("calo temp"); one containing * or ? must match the entire
               name ("Mu2e:PDU:*:f1").
        limit: max variables to return (default 50, ceiling 500)
        offset: skip this many matches, to page through a result
    """
    if limit < 1 or offset < 0:
        raise ValueError("limit must be > 0 and offset >= 0")
    limit = min(limit, MAX_SEARCH_LIMIT)
    match = _matcher(query)
    matches = [c for c in _reader.channels() if match(c)]
    page = matches[offset : offset + limit]
    out: dict[str, Any] = {
        "query": query,
        "total_matches": len(matches),
        "returned": len(page),
        "truncated": offset + len(page) < len(matches),
        "variables": [
            {"name": c.name, **({"description": c.description} if c.description else {})}
            for c in page
        ],
    }
    if len(matches) > limit:
        patterns = Counter(_pattern(c.name) for c in matches)
        out["name_patterns"] = [[p, n] for p, n in patterns.most_common(MAX_PATTERNS)]
        out["name_patterns_total"] = len(patterns)
    return out


@mcp.tool(name="get_variable_info")
@_wrap
def get_variable_info(name: str) -> dict[str, Any]:
    """Describe one variable: unit, limits, group, and the time range with data.

    latest is the newest archived row; if that is not a valid reading,
    latest_valid is the newest one that is.

    Args:
        name: exact variable name, from search_variables
    """
    c = _find(name)
    out: dict[str, Any] = {
        "name": c.name,
        "channel_id": c.channel_id,
        "description": c.description,
        "group": _reader.group(c.group_id),
        "sampling": _reader.mode(c.mode_id),
        **_reader.metadata(c.channel_id),
    }
    first = _reader.samples(c.channel_id, limit=1)
    if not first:
        out["note"] = "no samples have ever been archived for this variable"
        return out
    out["first_sample_time"] = _local(first[0].t)
    out.update(_latest(c.channel_id, None))
    return out


def _latest(channel_id: int, t: float | None) -> dict[str, Any]:
    newest = _reader.last_before(channel_id, t)
    if newest is None:
        return {"latest": None}
    out: dict[str, Any] = {"latest": _reading(newest)}
    if newest.kind != "ok":
        valid = _reader.last_before(channel_id, t, readings_only=True)
        out["latest_valid"] = _reading(valid) if valid else None
    return out


@mcp.tool(name="get_value_at")
@_wrap
def get_value_at(names: list[str], time: str = "now") -> dict[str, Any]:
    """Value of one or more variables at one moment, by default now.

    That is the last sample at or before the time, since values are stored on
    change. age_seconds is how long before the requested time it was stored: a
    large age is normal for a steady value, but can also mean the source
    stopped. A null value has the reason in flag, and latest_valid then gives
    the last real reading.

    Args:
        names: exact variable names (up to 50)
        time: ISO 8601, Fermilab local time unless it carries an offset
    """
    if not names:
        raise ValueError("names is empty")
    if len(names) > MAX_VALUE_NAMES:
        raise ValueError(f"at most {MAX_VALUE_NAMES} names per call, got {len(names)}")
    t = _parse_time(time)
    values = []
    for name in names:
        try:
            c = _find(name)
        except ValueError as e:
            # one bad name should not cost the caller the others
            values.append({"name": name, "error": str(e)})
            continue
        # the reader's bound is exclusive and the database stores microseconds
        found = _latest(c.channel_id, t + 1e-6)
        entry: dict[str, Any] = {"name": name}
        unit = _reader.metadata(c.channel_id).get("unit")
        if unit:
            entry["unit"] = unit
        latest = found.pop("latest")
        if latest is None:
            entry.update(value=None, flag="no sample at or before this time")
        else:
            entry.update(latest)
            entry["age_seconds"] = round(t - _parse_time(latest["time"]), 1)
            entry.update(found)
        values.append(entry)
    return {"time": _local(t), "values": values}


@mcp.tool(name="get_timeseries")
@_wrap
def get_timeseries(
    name: str,
    start: str = "",
    end: str = "",
    days: float | None = None,
    mode: str = "auto",
    max_points: int = DEFAULT_POINTS,
    newest_first: bool = False,
    include_invalid: bool = False,
) -> dict[str, Any]:
    """History of one variable between two times (start <= time < end).

    Modes:
    - auto: statistics, plus every sample if there are at most max_points,
      otherwise about max_points equal-width bins with min, median, max and
      time-weighted mean, so that spikes stay visible.
    - summary: the statistics only. The cheapest way to look at a long period.
    - raw: just the samples, at most max_points of them. If truncated is true,
      continue by passing next_start as start (or next_end as end when
      newest_first). Use auto first; paging a long history is rarely useful.

    value_before_start is the sample in force when the window opens. The
    time_weighted statistics weight each value by how long it held.
    interruptions lists the spans with no valid reading.

    If a window holds more rows than the server will scan, scan.complete is
    false and everything returned describes only the part up to
    scan.covered_to; continue from there, or shorten the window.

    Args:
        name: exact variable name, from search_variables
        start: ISO 8601, Fermilab local time unless it carries an offset. A
               bare date is midnight at the start of that day.
        end: same; default now
        days: instead of start, this many days back from end (may be
              fractional). With neither, the last day.
        mode: auto, summary or raw
        max_points: samples or bins to return (default 200, ceiling 2000)
        newest_first: raw mode only, take samples from the end of the window
        include_invalid: treat numbers flagged INVALID or UNDEFINED as
                         readings. They are nearly always placeholder zeros.
    """
    if mode not in ("auto", "summary", "raw"):
        raise ValueError(f"mode must be auto, summary or raw, not {mode!r}")
    if newest_first and mode != "raw":
        raise ValueError("newest_first applies only to mode='raw'")
    if max_points < 1:
        raise ValueError("max_points must be > 0")
    max_points = min(max_points, MAX_POINTS)
    t0, t1 = _window(start, end, days)

    c = _find(name)
    out: dict[str, Any] = {"name": c.name}
    if c.description:
        out["description"] = c.description
    out.update(_reader.metadata(c.channel_id))
    out.update(start=_local(t0), end=_local(t1), mode=mode)

    cap = max_points if mode == "raw" else _state["max_scan_rows"]
    samples = _reader.samples(c.channel_id, t0, t1, cap + 1, newest_first)
    before = _reader.last_before(c.channel_id, t0)
    if include_invalid:
        samples = [_trust(s) for s in samples]
        before = _trust(before) if before else None
    out["value_before_start"] = _reading(before) if before else None

    more = samples[cap] if len(samples) > cap else None
    samples = samples[:cap]
    listing = {"columns": ["time", "value", "flag"], "rows": [_row(s) for s in samples[:max_points]]}

    if mode == "raw":
        out.update(returned=len(samples), truncated=more is not None, samples=listing)
        if more and newest_first:
            # end is exclusive, so step past the first unreturned sample
            out["next_end"] = _local(more.t + 1e-6, "microseconds")
        elif more:
            out["next_start"] = _local(more.t, "microseconds")
        return out

    # A value cannot be assumed to hold into the future, or past the scan
    covered = min(t1, time.time()) if more is None else more.t
    out["scan"] = {"rows": len(samples), "complete": more is None}
    if more:
        out["scan"]["covered_to"] = _local(covered, "microseconds")
    if covered <= t0:
        if t0 > time.time():
            raise ValueError(f"start {_local(t0)} is in the future")
        covered = t1
    out["summary"] = timeline.summarize(samples, before, t0, covered, _local)
    if not samples:
        out["note"] = "nothing was archived in this window; value_before_start still held, if valid"
    if mode == "summary":
        return out
    if len(samples) <= max_points and more is None:
        out["samples"] = listing
    elif any(s.kind == "ok" and isinstance(s.value, (int, float)) for s in samples):
        out["bins"] = timeline.bins(samples, before, t0, covered, max_points, _local_seconds)
    else:
        out["note"] = (
            f"{len(samples)} rows exceed max_points and hold no valid numbers to bin; "
            "see summary, or list rows with mode='raw'"
        )
    return out


def _local_seconds(t: float) -> str:
    return _local(t, "seconds")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="epics-mcp", description=__doc__)
    parser.add_argument(
        "--host",
        default=os.environ.get("EPICS_MCP_HOST", DEFAULT_HOST),
        help="bind address (default: %(default)s)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("EPICS_MCP_PORT", str(DEFAULT_PORT))),
        help="bind port (default: %(default)s)",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=_reader.timeout_seconds,
        help="timeout for one Query Engine request (default: %(default)s)",
    )
    parser.add_argument(
        "--max-scan-rows",
        type=int,
        default=_state["max_scan_rows"],
        help="most rows read to reduce one timeline (default: %(default)s)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="read a small table to verify the database is reachable, then exit "
        "without binding a socket",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=os.environ.get("EPICS_MCP_LOG_LEVEL", "INFO"),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    _reader.timeout_seconds = args.timeout_seconds
    _state["max_scan_rows"] = args.max_scan_rows
    auth = "mikey" if mcp.settings.auth else "disabled"

    if args.check:
        try:
            _reader.severity("1")
        except Exception as e:  # noqa: BLE001 -- any failure is the answer
            print(f"FAILED: {e}", file=sys.stderr)
            sys.exit(1)
        print(
            f"OK: epics_mcp constructed (host={args.host} port={args.port} "
            f"qe={_reader.base_url} dbname={_reader.dbname} auth={auth})"
        )
        return

    LOGGER.info(
        "Starting epics MCP server over streamable-http on %s:%s (qe=%s, auth=%s)",
        args.host,
        args.port,
        _reader.base_url,
        auth,
    )
    mcplog.attach(mcp, "epics")
    mcp.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
