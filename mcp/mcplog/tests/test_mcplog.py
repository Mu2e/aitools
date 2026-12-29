import asyncio
import contextlib
import time

import mcplog
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcplog.summary import format_table


class FakeConn:
    def __init__(self, db):
        self.db = db

    def transaction(self):
        return contextlib.nullcontext()

    def cursor(self):
        return contextlib.nullcontext(self)

    def executemany(self, _sql, rows):
        if self.db.down:
            raise OSError("server closed the connection")
        self.db.rows += rows

    def close(self):
        pass


class FakeDb:
    def __init__(self):
        self.rows = []
        self.down = False

    def connect(self, conninfo, mcp_name):
        if self.down:
            raise OSError("no route to host")
        return FakeConn(self)

    def wait(self, n):
        end = time.monotonic() + 5
        while len(self.rows) < n and time.monotonic() < end:
            time.sleep(0.01)
        return self.rows


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr(mcplog, "connect", fake.connect)
    monkeypatch.setattr(mcplog, "RETRY_SECONDS", 0.05)
    monkeypatch.setenv("MCPLOG_DB", "host=nowhere")
    return fake


def server():
    mcp = MCPServer("test")

    @mcp.tool()
    def good(x: int = 0) -> str:
        return "fine"

    @mcp.tool()
    def bad() -> str:
        raise ToolError("bad_request: no")

    @mcp.tool()
    def crash() -> str:
        raise RuntimeError("oops")

    return mcp


def call(mcp, *names):
    async def run():
        async with Client(mcp) as client:
            await client.list_tools()
            out = []
            for n in names:
                try:
                    out.append(await client.call_tool(n, {}))
                except Exception as e:  # noqa: BLE001
                    out.append(e)
            return out

    return asyncio.run(run())


def test_off_without_setting(monkeypatch):
    monkeypatch.delenv("MCPLOG_DB", raising=False)
    mcp = server()
    before = list(mcp.middleware)
    assert mcplog.attach(mcp, "test") is False
    assert mcp.middleware == before


def test_only_tool_calls_are_logged(db):
    mcp = server()
    assert mcplog.attach(mcp, "test") is True
    call(mcp, "good", "bad", "crash", "missing\x00tool" + "x" * 500)
    rows = db.wait(4)
    assert [(r[1], r[3]) for r in rows] == [
        ("test", True), ("test", False), ("test", False), ("test", False)
    ]
    assert [r[2] for r in rows[:3]] == ["good", "bad", "crash"]
    assert rows[3][2].startswith("missingtool") and len(rows[3][2]) == 200
    assert all(r[0].tzinfo and r[4] >= 0 for r in rows)


def test_outage_does_not_affect_calls_or_lose_rows(db):
    mcp = server()
    mcplog.attach(mcp, "test")
    call(mcp, "good")
    db.wait(1)
    db.down = True
    results = call(mcp, "good", "good")
    assert not any(r.is_error for r in results)
    time.sleep(0.2)
    assert len(db.rows) == 1
    db.down = False
    assert len(db.wait(3)) == 3


def test_full_queue_drops_rows(db, monkeypatch):
    monkeypatch.setattr(mcplog, "MAX_QUEUED", 1)
    db.down = True
    mcp = server()
    mcplog.attach(mcp, "test")
    assert not any(r.is_error for r in call(mcp, *["good"] * 5))


def test_summary_table():
    text = format_table("server", [("dqm", 1, 2, 30), ("epics", 4, 5, 600)])
    assert [line.split() for line in text.splitlines()[1:]] == [
        ["dqm", "1", "2", "30"], ["epics", "4", "5", "600"], ["total", "5", "7", "630"]
    ]
