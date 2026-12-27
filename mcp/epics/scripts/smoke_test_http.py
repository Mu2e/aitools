#!/usr/bin/env python3
"""Smoke test for a running epics-mcp: MCP handshake + tool calls over
streamable-HTTP.

Run with the same Python that has `mcp` installed (the release venv), e.g.:
  <deploy-root>/current/.venv/bin/python scripts/smoke_test_http.py \
      http://host:8012 mikey_<token>

Usage:
  smoke_test_http.py [base-url] [bearer-token]
    base-url      default: http://127.0.0.1:8012
    bearer-token  omit only if this deployment has auth disabled
                  (MIKEY_KEYS_FILE unset); otherwise every call gets a 401
"""

from __future__ import annotations

import asyncio
import json
import sys

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS = {
    "get_server_info",
    "search_variables",
    "get_variable_info",
    "get_value_at",
    "get_timeseries",
}


async def check_mcp(base_url: str, token: str | None) -> None:
    url = base_url.rstrip("/") + "/mcp"
    print(f"Connecting to {url} ...")

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers, timeout=120) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                tools = await session.list_tools()
                names = sorted(t.name for t in tools.tools)
                print(f"OK: tools/list -> {names}")
                missing = EXPECTED_TOOLS - set(names)
                assert not missing, f"missing expected tools: {sorted(missing)}"

                async def call(tool: str, **args) -> dict:
                    result = await session.call_tool(tool, args)
                    text = result.content[0].text if result.content else ""
                    assert not result.is_error, f"{tool}({args}) failed: {text}"
                    print(f"OK: {tool}({args}) -> {text[:300]}")
                    return json.loads(text)

                info = await call("get_server_info")
                assert info["transport"] == "streamable-http"

                found = await call("search_variables", query="CompStatus dtctemp", limit=3)
                assert found["variables"], "no variables matched"
                name = found["variables"][0]["name"]

                await call("get_variable_info", name=name)
                await call("get_value_at", names=[name])
                series = await call("get_timeseries", name=name, days=30, max_points=5)
                assert "summary" in series


def main() -> None:
    base_url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8012"
    token = sys.argv[2] if len(sys.argv) > 2 else None
    asyncio.run(check_mcp(base_url, token))
    print("All checks passed.")


if __name__ == "__main__":
    main()
