"""Record each tool call made to an MCP server in the mcplog.calls table.

    import mcplog
    mcplog.attach(mcp, "epics")
    mcp.run(...)

Logging is on when MCPLOG_DB holds a libpq connection string. It must never
affect the server: rows are written by a background thread, and a row that
cannot be written is eventually dropped rather than delaying or failing a call.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any

__all__ = ["attach", "connect"]

LOGGER = logging.getLogger("mcplog")

ENV_DB = "MCPLOG_DB"

MAX_QUEUED = 10_000
MAX_BATCH = 500
MAX_NAME_LENGTH = 200
RETRY_SECONDS = 60
# The connection is closed after this long without a call, so that quiet
# servers do not each hold one of the database's connection slots.
IDLE_SECONDS = 300

INSERT = (
    "INSERT INTO mcplog.calls (call_time, mcp_name, tool_name, ok, duration_ms) "
    "VALUES (%s, %s, %s, %s, %s)"
)


def connect(conninfo: str, mcp_name: str):
    # Imported here so that a broken psycopg install costs the log, not the server.
    import psycopg

    return psycopg.connect(
        conninfo, connect_timeout=10, application_name=f"mcplog-{mcp_name}"
    )


class _Writer:
    def __init__(self, conninfo: str, mcp_name: str):
        self._conninfo = conninfo
        self._mcp_name = mcp_name
        self._queue: queue.Queue[tuple] = queue.Queue(MAX_QUEUED)
        self._conn: Any = None
        self._failing = False
        threading.Thread(target=self._run, name="mcplog", daemon=True).start()

    def put(self, row: tuple) -> None:
        try:
            self._queue.put_nowait(row)
        except queue.Full:
            pass  # the database has been away for a long time; _write has said so

    def _run(self) -> None:
        while True:
            try:
                batch = [self._queue.get(timeout=IDLE_SECONDS)]
            except queue.Empty:
                self._close()
                continue
            while len(batch) < MAX_BATCH and not self._queue.empty():
                batch.append(self._queue.get_nowait())
            while not self._write(batch):
                time.sleep(RETRY_SECONDS)

    def _write(self, batch: list[tuple]) -> bool:
        # The second try is for a connection that died while idle.
        for last in (False, True):
            try:
                if self._conn is None:
                    self._conn = connect(self._conninfo, self._mcp_name)
                with self._conn.transaction(), self._conn.cursor() as cur:
                    cur.executemany(INSERT, batch)
            except Exception as e:  # noqa: BLE001 -- nothing here may end the thread
                self._close()
                if last:
                    if not self._failing:
                        LOGGER.warning(
                            "mcplog: cannot log tool calls, retrying every %s s: %s: %s",
                            RETRY_SECONDS, type(e).__name__, e,
                        )
                    self._failing = True
            else:
                if self._failing:
                    LOGGER.info("mcplog: logging tool calls again")
                self._failing = False
                return True
        return False

    def _close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 -- already unusable
                pass


def _is_error(result: Any) -> bool:
    if isinstance(result, dict):
        return bool(result.get("isError"))
    return bool(getattr(result, "is_error", False))


def _tool_name(params: Any) -> str:
    # Raw client input: Postgres rejects NUL, and the length is unbounded.
    name = params.get("name") if params else None
    return str(name).replace("\x00", "")[:MAX_NAME_LENGTH]


def attach(mcp: Any, mcp_name: str) -> bool:
    """Log every tool call `mcp` receives; returns whether logging is on.

    Call it once, before mcp.run(). mcp_name is the server's name in the
    registry.
    """
    conninfo = os.environ.get(ENV_DB, "").strip()
    if not conninfo:
        LOGGER.info("mcplog: tool call logging is off (%s is not set)", ENV_DB)
        return False

    writer = _Writer(conninfo, mcp_name)

    async def log_call(ctx, call_next):
        if ctx.method != "tools/call":
            return await call_next(ctx)
        call_time = datetime.now(timezone.utc)
        start = time.monotonic()
        ok = None  # stays null for a cancelled call
        try:
            result = await call_next(ctx)
            ok = not _is_error(result)
            return result
        except Exception:
            ok = False
            raise
        finally:
            duration_ms = round((time.monotonic() - start) * 1000)
            writer.put((call_time, mcp_name, _tool_name(ctx.params), ok, duration_ms))

    mcp.middleware.append(log_call)
    LOGGER.info("mcplog: tool call logging is on")
    return True
