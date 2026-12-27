"""Time handling, sample classification, and timeline reduction -- no network."""

from __future__ import annotations

from datetime import datetime

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from epics_mcp import server as S
from epics_mcp import timeline
from epics_mcp.reader import EpicsReader, Sample, where


class FakeReader(EpicsReader):
    """Serves canned rows, honoring the parts of a query the code relies on."""

    tables = {
        "severity": [["1", "OK"], ["2", "MINOR"], ["4", "INVALID"], ["5", "NONE"], ["6", "UNDEFINED"]],
        "status": [["8", "Archive_Off"], ["9", "NO_ALARM"], ["11", "UDF_ALARM"], ["15", "HIGH_ALARM"]],
        "chan_grp": [["4", "DAQ"]],
        "smpl_mode": [["1", "Monitor"]],
        "channel": [["7", "Mu2e:calo:ROC1:temp", "No Comment", "4", "1"],
                    ["8", "Mu2e:calo:ROC2:temp", "board temp", "4", "1"]],
        "num_metadata": [["degC", "1", "15.0", "30.0", "-1e+23", "1e+23"]],
    }
    rows: list[list[str]] = []

    def query(self, table, columns, wheres=None, order="", limit=None):
        if table != "sample":
            rows = self.tables[table]
            names = [w[1].removeprefix("name:eq:") for w in wheres or [] if w[1].startswith("name:")]
            return [r for r in rows if not names or r[1] in names]
        rows = list(self.rows)
        for _, term in wheres:
            column, op, value = term.split(":", 2)
            if column == "smpl_time":
                t = datetime.fromisoformat(value)
                keep = {"ge": lambda x: x >= t, "lt": lambda x: x < t}[op]
                rows = [r for r in rows if keep(datetime.fromisoformat(r[0]))]
            elif column == "severity_id":
                rows = [r for r in rows if r[4] != value]
        rows.sort(key=lambda r: datetime.fromisoformat(r[0]), reverse=order.startswith("-"))
        return rows[:limit]


NAME = "Mu2e:calo:ROC1:temp"


def row(clock, value, severity="5", status="9"):
    text = isinstance(value, str)
    return [f"2026-12-05 {clock}-06:00", "None", "None" if text else str(value),
            value if text else "None", severity, status]


@pytest.fixture
def reader(monkeypatch):
    fake = FakeReader()
    fake.rows = [
        row("00:30:00", 10.0),
        row("01:30:00", 20.0),
        row("02:00:00", "Archive_Off", "4", "8"),
        row("02:15:00", 0.0, "4", "11"),
        row("02:30:00", 40.0, "2", "15"),
    ]
    monkeypatch.setattr(S, "_reader", fake)
    return fake


def series(**kwargs):
    return S.get_timeseries(NAME, start="2026-12-05T01:00", end="2026-12-05T03:00", **kwargs)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2026-12-05", "2026-12-05T00:00:00.000-06:00"),
        ("2026-07-05 14:30", "2026-07-05T14:30:00.000-05:00"),
        ("2026-12-05T14:30:00Z", "2026-12-05T08:30:00.000-06:00"),
        ("2026-12-05T14:30:00-0500", "2026-12-05T13:30:00.000-06:00"),
        ("2026-12-05T14:30:00.250+00:00", "2026-12-05T08:30:00.250-06:00"),
        ("2026-12-05T14:30-06", "2026-12-05T14:30:00.000-06:00"),
    ],
)
def test_times_are_local_unless_offset_given(text, expected):
    assert S._local(S._parse_time(text)) == expected


def test_bad_windows_are_rejected(reader):
    for kwargs in ({"start": "yesterday"}, {"start": "2026-12-05", "end": "2026-12-04"},
                   {"start": "2026-12-05", "days": 1}, {"days": 0}):
        with pytest.raises(ToolError, match="bad_request"):
            S.get_timeseries(NAME, **kwargs)


def test_unknown_operator_is_rejected():
    with pytest.raises(ValueError):
        where("name", "like", "x")


def test_placeholders_and_markers_are_not_readings(reader):
    out = series()
    assert [r[1:] for r in out["samples"]["rows"]] == [
        [20.0, None], [None, "INVALID/Archive_Off"], [None, "INVALID/UDF_ALARM"],
        [40.0, "MINOR/HIGH_ALARM"]]
    summary = out["summary"]
    assert (summary["valid"], summary["invalid"], summary["archiver_markers"]) == (2, 1, 1)
    assert summary["min"]["value"] == 20.0
    assert summary["valid_samples_in_alarm"] == {"MINOR/HIGH_ALARM": 1}
    assert summary["interruptions"]["count"] == 1
    assert summary["interruptions"]["total_seconds"] == 1800
    # include_invalid lets the stored zero back in
    assert series(include_invalid=True)["summary"]["min"]["value"] == 0.0


def test_mean_is_weighted_by_holding_time_and_includes_value_before_start(reader):
    out = series()
    assert out["value_before_start"]["value"] == 10.0
    # 10 for 30 min, 20 for 30 min, unknown for 30 min, 40 for 30 min
    assert out["summary"]["time_weighted"]["mean"] == pytest.approx(70 / 3)


def test_window_without_samples_reports_the_held_value(reader):
    out = S.get_timeseries(NAME, start="2026-12-05T00:40", end="2026-12-05T00:50")
    assert out["samples"]["rows"] == []
    assert out["summary"]["time_weighted"]["mean"] == 10.0


def test_bins_replace_samples_over_max_points(reader):
    out = series(max_points=2)
    assert "samples" not in out
    assert out["bins"]["rows"] == [
        ["2026-12-05T01:00:00-06:00", 1, 20.0, 20.0, 20.0, 15.0],
        ["2026-12-05T02:00:00-06:00", 1, 40.0, 40.0, 40.0, 40.0]]


def test_bins_keep_a_spike_and_every_sample():
    samples = [Sample(float(i), 99.0 if i == 500 else 1.0, "ok", "NONE", "NO_ALARM") for i in range(1000)]
    rows = timeline.bins(samples, None, 0.0, 1000.0, 7, str)["rows"]
    assert sum(r[1] for r in rows) == 1000
    assert max(r[4] for r in rows) == 99.0
    stats = timeline.summarize(samples, None, 0.0, 1000.0, str)["time_weighted"]
    assert stats["mean"] == pytest.approx(1.098)
    assert stats["median"] == stats["p95"] == 1.0


def test_quantiles_are_weighted():
    # 5 held for 9 of 10 seconds, though it is one sample of four
    assert timeline._quantiles([(5, 9.0), (1, 0.25), (2, 0.25), (9, 0.5)], (0.05, 0.5, 0.95)) == [2, 5, 5]


def test_partial_scan_says_so(reader, monkeypatch):
    monkeypatch.setitem(S._state, "max_scan_rows", 2)
    out = series()
    assert out["scan"] == {"rows": 2, "complete": False,
                           "covered_to": "2026-12-05T02:15:00.000000-06:00"}
    # 10 then 20 for 30 min each; nothing is claimed past covered_to
    assert out["summary"]["time_weighted"]["mean"] == 15.0


@pytest.mark.parametrize("newest_first", [False, True])
def test_raw_paging_covers_every_sample_once(reader, newest_first):
    window = {"start": "2026-12-05T00:00", "end": "2026-12-05T03:00"}
    times = []
    while True:
        out = S.get_timeseries(NAME, mode="raw", max_points=2, newest_first=newest_first, **window)
        times += [r[0] for r in out["samples"]["rows"]]
        if not out["truncated"]:
            break
        if newest_first:
            window["end"] = out["next_end"]
        else:
            window["start"] = out["next_start"]
    assert len(times) == 5
    assert times == sorted(times, reverse=newest_first)


def test_value_at(reader):
    out = S.get_value_at([NAME, "nope"], time="2026-12-05T02:20")
    entry, missing = out["values"]
    assert entry["value"] is None and entry["flag"] == "INVALID/UDF_ALARM"
    assert entry["latest_valid"]["value"] == 20.0
    assert entry["age_seconds"] == 300 and entry["unit"] == "degC"
    assert "no variable named" in missing["error"]
    # a sample exactly at the requested time counts
    assert S.get_value_at([NAME], time="2026-12-05T01:30")["values"][0]["value"] == 20.0


def test_search(reader):
    def names(q):
        return [v["name"] for v in S.search_variables(q)["variables"]]

    assert len(names("CALO temp")) == 2
    assert names("board") == ["Mu2e:calo:ROC2:temp"]
    assert names("*roc?:temp roc1") == [NAME]
    assert names("roc?") == []  # a wildcard term is matched against the whole name
    assert S.search_variables("", limit=1)["name_patterns"] == [["Mu2e:calo:ROC#:temp", 2]]


def test_unset_limits_are_omitted(reader):
    info = S.get_variable_info(NAME)
    assert info["warn_limits"] == [15.0, 30.0]
    assert "alarm_limits" not in info
