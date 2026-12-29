#!/usr/bin/env python3
"""Smoke test for a running inspirehep-mcp: MCP handshake + tool calls over
streamable-HTTP.

Run with the same Python that has `mcp` installed (the release venv), e.g.:
  <deploy-root>/current/.venv/bin/python scripts/smoke_test_http.py http://host:8004

Usage:
  smoke_test_http.py [base-url]   (default: http://127.0.0.1:8004)
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS = {
    "get_server_info",
    "server_stats",
    "search_papers",
    "get_paper_details",
    "get_author_papers",
    "get_citations",
    "search_by_collaboration",
    "get_references",
    "get_bibtex",
    "get_paper_figures",
}


async def check_mcp(base_url: str) -> None:
    url = base_url.rstrip("/") + "/mcp"
    print(f"Connecting to {url} ...")
    async with streamable_http_client(url) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print(f"OK: tools/list -> {names}")
            missing = EXPECTED_TOOLS - set(names)
            assert not missing, f"missing expected tools: {sorted(missing)}"

            result = await session.call_tool("get_server_info", {})
            text = result.content[0].text if result.content else ""
            print(f"OK: get_server_info -> {text}")
            info = json.loads(text)
            assert info.get("transport") == "streamable-http", (
                f"unexpected transport in get_server_info: {info.get('transport')!r}"
            )

            result = await session.call_tool(
                "search_papers", {"collaboration": "Mu2e", "max_results": 1}
            )
            text = result.content[0].text if result.content else ""
            print(f"OK: search_papers(collaboration=Mu2e, max_results=1) -> {text}")

            result = await session.call_tool("search_papers", {"collaboration": "Mu2e", "sort": "bogus"})
            text = result.content[0].text if result.content else ""
            assert result.is_error and "sort must be" in text, (
                f"bad argument not explained to the caller: {text!r}"
            )
            print(f"OK: bad argument -> {text}")


def main() -> None:
    base_url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8004"
    asyncio.run(check_mcp(base_url))
    print("All checks passed.")


if __name__ == "__main__":
    main()
