"""Print how many tool calls each MCP server received."""

from __future__ import annotations

import argparse
import os
import sys

from mcplog import ENV_DB, connect

COUNTS = """
       count(*) FILTER (WHERE call_time > now() - interval '1 day'),
       count(*) FILTER (WHERE call_time > now() - interval '7 days'),
       count(*)
  FROM mcplog.calls
"""
BY_SERVER = f"SELECT mcp_name, {COUNTS} GROUP BY 1 ORDER BY 1"
BY_TOOL = f"SELECT mcp_name || '.' || tool_name, {COUNTS} GROUP BY 1 ORDER BY 1"


def format_table(label: str, rows: list[tuple]) -> str:
    total = ("total", *(sum(r[i] for r in rows) for i in (1, 2, 3)))
    lines = [(label, "last day", "last 7 days", "all time"), *rows, total]
    width = max(len(line[0]) for line in lines)
    return "\n".join(
        f"{name:<{width}}  {day:>10}  {week:>11}  {ever:>10}"
        for name, day, week, ever in lines
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcplog-summary", description=__doc__)
    parser.add_argument("--tools", action="store_true", help="one line per tool")
    args = parser.parse_args(argv)

    conninfo = os.environ.get(ENV_DB, "").strip()
    if not conninfo:
        print(f"ERROR: {ENV_DB} is not set (see README.md)", file=sys.stderr)
        return 1
    try:
        with connect(conninfo, "summary") as conn:
            rows = conn.execute(BY_TOOL if args.tools else BY_SERVER).fetchall()
            (since,) = conn.execute("SELECT min(call_time) FROM mcplog.calls").fetchone()
    except Exception as e:  # noqa: BLE001 -- any failure is reported the same way
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1

    if not rows:
        print("no calls logged")
        return 0
    print(f"MCP tool calls, logged since {since:%Y-%m-%d %H:%M %Z}\n")
    print(format_table("tool" if args.tools else "server", rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
