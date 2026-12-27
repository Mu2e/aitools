"""Reduce a list of samples to statistics and a binned shape.

The archive stores a sample when the value changes, so between two samples the
first one's value still holds. Plain averages over samples would overweight
the busy periods; means here are weighted by how long each value was held.
A bad sample or an archiver marker ends the hold: from there until the next
good reading the value is unknown, and that span is an "interruption".

Some channels archive occasional garbage words (a 528455816 degC board
temperature) as ordinary readings in alarm. One of those ruins a mean, so
quantiles are always given next to it.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from typing import Any, Callable

from .reader import Sample

MAX_INTERRUPTIONS = 10
MAX_DISTINCT = 12


def flag(s: Sample) -> str | None:
    """Severity/status of a sample, or None when there is nothing to report."""
    if s.severity in ("OK", "NONE") and s.kind == "ok":
        return None
    return f"{s.severity}/{s.status}"


def compact(value: Any) -> Any:
    """Trim binary-float noise. Ten digits keep a unix time to the second."""
    return float(f"{value:.10g}") if isinstance(value, float) else value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float))


def _quantiles(weighted: list[tuple[float, float]], fractions: tuple[float, ...]) -> list[float]:
    """Values below which the given fractions of the total weight lie."""
    weighted = sorted(weighted)
    total = sum(w for _, w in weighted)
    out, seen, i = [], weighted[0][1], 0
    for f in sorted(fractions):
        while seen < f * total and i < len(weighted) - 1:
            i += 1
            seen += weighted[i][1]
        out.append(weighted[i][0])
    return out


def _held(samples: list[Sample], before: Sample | None, start: float, end: float):
    """Yield (t0, t1, sample): the sample in force over each piece of [start, end)."""
    current, t0 = before, start
    for s in samples:
        if current is not None and s.t > t0:
            yield t0, s.t, current
        current, t0 = s, max(s.t, start)
    if current is not None and end > t0:
        yield t0, end, current


def interruptions(
    samples: list[Sample], before: Sample | None, start: float, end: float,
    fmt: Callable[[float], str],
) -> dict[str, Any]:
    spans: list[list[Any]] = []
    for t0, t1, s in _held(samples, before, start, end):
        if s.kind == "ok":
            continue
        if spans and spans[-1][1] == t0:
            spans[-1][1] = t1
        else:
            spans.append([t0, t1, flag(s)])
    longest = sorted(spans, key=lambda x: x[0] - x[1])[:MAX_INTERRUPTIONS]
    out: dict[str, Any] = {
        "count": len(spans),
        "total_seconds": round(sum(b - a for a, b, _ in spans), 1),
        "columns": ["from", "to", "reason"],
        "rows": [[fmt(a), fmt(b), why] for a, b, why in sorted(longest)],
    }
    if len(spans) > len(longest):
        out["note"] = f"only the {len(longest)} longest are listed"
    return out


def summarize(
    samples: list[Sample], before: Sample | None, start: float, end: float,
    fmt: Callable[[float], str],
) -> dict[str, Any]:
    """Statistics over [start, end). `before` is the last sample before start."""
    good = [s for s in samples if s.kind == "ok"]
    out: dict[str, Any] = {
        "samples": len(samples),
        "valid": len(good),
        "invalid": sum(s.kind == "bad" for s in samples),
        "archiver_markers": sum(s.kind == "marker" for s in samples),
    }

    def point(s: Sample) -> dict[str, Any]:
        return {"time": fmt(s.t), "value": compact(s.value)}

    if good:
        out["first"], out["last"] = point(good[0]), point(good[-1])

    numeric = [s for s in good if _is_number(s.value)]
    if numeric:
        out["min"] = point(min(numeric, key=lambda s: s.value))
        out["max"] = point(max(numeric, key=lambda s: s.value))

    held = [
        (s.value, t1 - t0)
        for t0, t1, s in _held(samples, before, start, end)
        if s.kind == "ok" and _is_number(s.value)
    ]
    if held:
        weight = sum(w for _, w in held)
        mean = sum(v * w for v, w in held) / weight
        variance = sum(w * (v - mean) ** 2 for v, w in held) / weight
        p05, p50, p95 = _quantiles(held, (0.05, 0.5, 0.95))
        out["time_weighted"] = {
            "median": compact(p50),
            "p05": compact(p05),
            "p95": compact(p95),
            "mean": compact(mean),
            "std": compact(math.sqrt(variance)),
        }

    # Worth listing for states and text, where a mean says nothing
    counts = Counter(s.value for s in good)
    if len(counts) <= MAX_DISTINCT or not numeric:
        out["value_counts"] = [[compact(v), n] for v, n in counts.most_common(MAX_DISTINCT)]
        if len(counts) > MAX_DISTINCT:
            out["distinct_values"] = len(counts)

    alarms = Counter(flag(s) for s in good if flag(s))
    if alarms:
        out["valid_samples_in_alarm"] = dict(alarms.most_common())
    out["interruptions"] = interruptions(samples, before, start, end, fmt)
    return out


def bins(
    samples: list[Sample], before: Sample | None, start: float, end: float, n_bins: int,
    fmt: Callable[[float], str],
) -> dict[str, Any]:
    """Equal-width bins with the extremes kept, so spikes survive reduction."""
    width = (end - start) / n_bins

    def index(t: float) -> int:
        return min(n_bins - 1, max(0, int((t - start) / width)))

    values: list[list[float]] = [[] for _ in range(n_bins)]
    weight, total = [0.0] * n_bins, [0.0] * n_bins

    for s in samples:
        if s.kind == "ok" and _is_number(s.value):
            values[index(s.t)].append(s.value)

    for t0, t1, s in _held(samples, before, start, end):
        if s.kind != "ok" or not _is_number(s.value):
            continue
        for i in range(index(t0), index(t1) + 1):
            overlap = min(t1, start + (i + 1) * width) - max(t0, start + i * width)
            if overlap > 0:
                weight[i] += overlap
                total[i] += overlap * s.value

    rows = []
    for i, inside in enumerate(values):
        if inside:
            median = statistics.median(inside)
            # all of a bin's samples can sit on its very last instant
            mean = total[i] / weight[i] if weight[i] else median
            numbers = (min(inside), median, max(inside), mean)
            rows.append([fmt(start + i * width), len(inside), *map(compact, numbers)])
    return {
        "bin_seconds": round(width, 3),
        "columns": ["bin_start", "samples", "min", "median", "max", "time_weighted_mean"],
        "rows": rows,
        "note": "bins without a valid sample are omitted: the previous value still "
        "held there, unless summary.interruptions covers it",
    }
