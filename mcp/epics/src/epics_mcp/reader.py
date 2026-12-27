"""Query Engine access to the EPICS archive database (dcs_archive).

Follows the access pattern of Offline's DbService/EpicsTool: resolve a
variable name to a channel_id in `channel`, then read that channel's rows from
`sample`. Unlike EpicsTool, the time selection is done by the database rather
than after reading the channel's whole history.

Every read uses the no-cache Query Engine endpoint, because samples are added
continuously and the web cache would return stale results.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOGGER = logging.getLogger("epics_mcp")

DEFAULT_QE_URL = "https://dbdata0vm.fnal.gov:9443/QE/mu2e/prod/app/SQ/query"
DEFAULT_DBNAME = "dcs_archive"
DEFAULT_TIMEOUT_SECONDS = 90

QE_OPERATORS = frozenset({"lt", "le", "eq", "ne", "ge", "gt"})

# In these severities the archived number is a placeholder (nearly always
# 0.0), not a reading.
BAD_SEVERITIES = frozenset({"INVALID", "UNDEFINED"})

RETRY_HTTP_CODES = frozenset({502, 503, 504})
# A gateway error that took this long is a query too slow for the server, and
# repeating it would only be slow again.
RETRY_IF_FASTER_THAN_SECONDS = 20
MAX_TRIES = 3

# Some records spell "no limit" as +-1e23
NO_LIMIT = 1e20

SAMPLE_COLUMNS = "smpl_time,num_val,float_val,str_val,severity_id,status_id"


class QueryError(RuntimeError):
    """Query Engine or the database behind it failed."""


class Channel(NamedTuple):
    channel_id: int
    name: str
    description: str | None
    group_id: str | None
    mode_id: str | None


class Sample(NamedTuple):
    """One archived row.

    kind is 'ok' (a reading), 'bad' (a value whose severity says it is not a
    reading) or 'marker' (the archiver noting Archive_Off, Disconnected, ...;
    value is None).
    """

    t: float  # unix time
    value: float | int | str | None
    kind: str
    severity: str
    status: str


def where(column: str, op: str, value: object) -> tuple[str, str]:
    """One QE `w` parameter.

    QE folds an operator it does not know into the value of an equality, which
    on a text column is a silent empty result, so it has to be rejected here.
    """
    if op not in QE_OPERATORS:
        raise ValueError(f"unsupported Query Engine operator {op!r}")
    return ("w", f"{column}:{op}:{value}")


def _null(text: str) -> str | None:
    # QE's csv writes SQL NULL as the string None
    return None if text == "None" else text


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


@dataclass
class EpicsReader:
    base_url: str = DEFAULT_QE_URL
    dbname: str = DEFAULT_DBNAME
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        self._names: dict[str, dict[str, str]] = {}

    # ---- transport

    def query(
        self,
        table: str,
        columns: str,
        wheres: list[tuple[str, str]] | None = None,
        order: str = "",
        limit: int | None = None,
    ) -> list[list[str]]:
        params = [("dbname", self.dbname), ("t", table), ("c", columns), *(wheres or [])]
        if order:
            params.append(("o", order))
        if limit is not None:
            params.append(("l", str(limit)))
        text = self._get(self.base_url + "?" + urlencode(params))
        rows = [r for r in csv.reader(io.StringIO(text)) if r]
        header = columns.split(",")
        if not rows or rows[0] != header:
            raise QueryError(f"unexpected reply from Query Engine: {text[:200]!r}")
        if any(len(r) != len(header) for r in rows):
            raise QueryError("malformed row in Query Engine reply (truncated transfer?)")
        return rows[1:]

    def _get(self, url: str) -> str:
        request = Request(url, headers={"User-Agent": "epics-mcp"})
        for attempt in range(1, MAX_TRIES + 1):
            start = time.monotonic()
            try:
                with urlopen(request, timeout=self.timeout_seconds) as response:
                    return response.read().decode("utf-8", errors="replace")
            except HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")
                # QE puts the database's own message in the page's <h3>
                found = re.search(r"<h3>(.*?)</h3>", body, re.S)
                detail = " ".join((found.group(1) if found else e.reason or "").split())
                message = f"Query Engine HTTP {e.code}: {detail}"
                retry = e.code in RETRY_HTTP_CODES
            except (URLError, OSError) as e:
                message = f"Query Engine unreachable: {getattr(e, 'reason', e)}"
                retry = True
            elapsed = time.monotonic() - start
            if not retry or attempt == MAX_TRIES or elapsed > RETRY_IF_FASTER_THAN_SECONDS:
                raise QueryError(f"{message} (after {elapsed:.0f}s)")
            LOGGER.warning("%s; retrying", message)
            time.sleep(attempt)
        raise AssertionError("unreachable")

    # ---- catalogs

    def _name(self, table: str, id_column: str, id_: str | None) -> str | None:
        """Name for an id in one of the small id->name tables.

        Held in memory, and reread when an unknown id turns up.
        """
        if id_ is None:
            return None
        if id_ not in self._names.get(table, {}):
            self._names[table] = {k: v for k, v in self.query(table, f"{id_column},name")}
        return self._names[table].get(id_, f"{id_column}={id_}")

    def severity(self, id_: str) -> str:
        return self._name("severity", "severity_id", id_)

    def status(self, id_: str) -> str:
        return self._name("status", "status_id", id_)

    def group(self, id_: str | None) -> str | None:
        return self._name("chan_grp", "grp_id", id_)

    def mode(self, id_: str | None) -> str | None:
        return self._name("smpl_mode", "smpl_mode_id", id_)

    def channels(self, name: str | None = None) -> list[Channel]:
        """All channels by name, or only the one with exactly this name."""
        wheres = [where("name", "eq", name)] if name is not None else []
        rows = self.query("channel", "channel_id,name,descr,grp_id,smpl_mode_id", wheres, "name")
        out = []
        for id_, name_, descr, group_id, mode_id in rows:
            descr = None if descr in ("None", "", "No Comment") else descr
            out.append(Channel(int(id_), name_, descr, _null(group_id), _null(mode_id)))
        return out

    def metadata(self, channel_id: int) -> dict[str, object]:
        """Unit, display precision and limits, omitting whatever is not set."""
        columns = (
            "unit,prec,low_warn_lmt,high_warn_lmt,low_alarm_lmt,high_alarm_lmt"
        )
        rows = self.query("num_metadata", columns, [where("channel_id", "eq", channel_id)])
        if not rows:
            return {}
        unit, prec, *limits = rows[0]
        low_warn, high_warn, low_alarm, high_alarm = (
            float(x) if _null(x) is not None and abs(float(x)) < NO_LIMIT else None
            for x in limits
        )
        out: dict[str, object] = {}
        if unit.strip() and unit not in ("DEFAULT", "None"):
            out["unit"] = unit.strip()
        if _null(prec) is not None:
            out["precision"] = int(prec)
        # an EPICS record with no limits configured reports low == high (== 0)
        if low_warn != high_warn:
            out["warn_limits"] = [low_warn, high_warn]
        if low_alarm != high_alarm:
            out["alarm_limits"] = [low_alarm, high_alarm]
        return out

    # ---- samples

    def _sample(self, row: list[str]) -> Sample:
        when, num, flt, text, severity_id, status_id = row
        severity, status = self.severity(severity_id), self.status(status_id)
        value: float | int | str | None
        if num != "None":
            value = int(num)
        elif flt != "None":
            value = float(flt)
        else:
            value = _null(text)
        # The archiver's own notes are string rows repeating the status name,
        # interleaved with the readings of an otherwise numeric channel.
        if value is None or (isinstance(value, str) and value.lower() == status.lower()):
            value, kind = None, "marker"
        elif severity in BAD_SEVERITIES or value in (float("inf"), float("-inf")) or value != value:
            kind = "bad"
        else:
            kind = "ok"
        return Sample(datetime.fromisoformat(when).timestamp(), value, kind, severity, status)

    def samples(
        self,
        channel_id: int,
        start: float | None = None,
        end: float | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        readings_only: bool = False,
    ) -> list[Sample]:
        """Samples with start <= time < end, in time order (or reversed)."""
        wheres = [where("channel_id", "eq", channel_id)]
        if start is not None:
            wheres.append(where("smpl_time", "ge", _utc(start)))
        if end is not None:
            wheres.append(where("smpl_time", "lt", _utc(end)))
        if readings_only:
            self.severity("1")  # make sure the table is loaded
            wheres += [
                where("severity_id", "ne", id_)
                for id_, name in self._names["severity"].items()
                if name in BAD_SEVERITIES
            ]
        order = "-smpl_time" if newest_first else "smpl_time"
        return [self._sample(r) for r in self.query("sample", SAMPLE_COLUMNS, wheres, order, limit)]

    def last_before(
        self, channel_id: int, t: float | None = None, readings_only: bool = False
    ) -> Sample | None:
        """Newest sample earlier than t (or newest of all)."""
        found = self.samples(
            channel_id, end=t, limit=1, newest_first=True, readings_only=readings_only
        )
        return found[0] if found else None
