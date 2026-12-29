"""Check that MCPLOG_DB works and may insert, without writing anything."""

import os
import sys

from mcplog import ENV_DB, connect


def main() -> int:
    conninfo = os.environ.get(ENV_DB, "").strip()
    if not conninfo:
        print(f"FAILED: {ENV_DB} is not set", file=sys.stderr)
        return 1
    try:
        with connect(conninfo, "check") as conn:
            user, may_insert = conn.execute(
                "SELECT current_user, has_table_privilege('mcplog.calls', 'INSERT')"
            ).fetchone()
    except Exception as e:  # noqa: BLE001 -- any failure is the answer
        print(f"FAILED: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if not may_insert:
        print(f"FAILED: {user} may not insert into mcplog.calls", file=sys.stderr)
        return 1
    print(f"OK: {user} may insert into mcplog.calls")
    return 0


if __name__ == "__main__":
    sys.exit(main())
