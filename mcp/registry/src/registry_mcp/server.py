"""registry-mcp: trivial streamable-HTTP MCP server with a live registry endpoint.

Proof of principle for the uv-installed / systemd-run HTTP MCP pattern:
  - installed with `uv` from a pyproject.toml (no top-level project needed)
  - runs as a persistent process (unlike stdio MCPs, which the client spawns)
  - all runtime config (host/port/registry file) comes in as CLI args, so
    the systemd unit is a single self-contained ExecStart line
  - also serves a plain GET /registry endpoint returning ready-to-use
    mcpServers JSON (url + description per server), built from a ports.json
    registry file, so a client-side sync step can bootstrap its static MCP
    config from one known URL instead of hand-editing ports as new HTTP
    MCPs come online -- and so an agent calling the list_mcp_servers tool
    gets enough context to judge which server to use, not just where it is.
  - also serves a GET /list HTML page -- the same data, for humans.
"""

from __future__ import annotations

import argparse
import functools
import html
import importlib.metadata
import json
import logging
import os
import socket
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

LOGGER = logging.getLogger("registry_mcp")

_DEFAULT_REGISTRY_FILE = "config/ports.json"


def _server_version() -> str:
    """Resolved from the installed package's metadata -- itself derived from
    the nearest git tag by setuptools_scm at build/install time (see
    pyproject.toml). Falls back gracefully for a raw checkout run without an
    install (e.g. `python -m registry_mcp.server` against source directly)."""
    try:
        return importlib.metadata.version("registry-mcp")
    except importlib.metadata.PackageNotFoundError:
        return "unknown (not installed as a package)"


def _default_registry_file() -> str:
    """Prefer the ports.json shipped via [tool.setuptools.data-files] into
    this venv's share/ dir (present for a real `uv pip install`, absent for
    an editable/-e install); fall back to a checkout-relative path for local
    dev. Either way this is only the *default* -- pass --registry explicitly
    for any real deployment, since this file is a template, not something
    upgrades are expected to preserve edits to."""
    installed = Path(sys.prefix) / "share" / "registry-mcp" / "ports.json"
    return str(installed) if installed.exists() else _DEFAULT_REGISTRY_FILE

# mcp>=2.0 renamed FastMCP -> MCPServer and dropped host/port from the
# constructor / .settings -- they're passed to run() instead, see main().
mcp = MCPServer("registry")

# Set once by main() from CLI args before mcp.run(); read per-request by the
# tools/routes below.
_state: dict = {
    "port": 8000,
    "public_host": None,
    "registry_file": Path(_DEFAULT_REGISTRY_FILE),
}


def _load_entries() -> dict[str, dict]:
    """name -> {"port": int, "description": str, "token": "yes"|"no"}, straight from ports.json.

    "token" records whether that server requires a mikey bearer token to
    call -- "no" for servers auth hasn't been rolled out to yet, not
    necessarily "this server has no sensitive data." Missing/older entries
    default to "no" via .get() below, not enforced here.
    """
    try:
        with _state["registry_file"].open() as f:
            return json.load(f)
    except FileNotFoundError:
        return {
            "registry": {
                "port": _state["port"],
                "description": "MCP server registry (this service).",
                "token": "no",
            }
        }


def _build_registry() -> dict:
    host = _state["public_host"] or socket.getfqdn()
    entries = _load_entries()
    return {
        "mcpServers": {
            name: {
                "url": f"http://{host}:{info['port']}/mcp",
                "description": info.get("description", ""),
                "token": info.get("token", "no"),
            }
            for name, info in entries.items()
        }
    }


def _wrap(fn):
    """Turn an exception into a ToolError carrying a readable message.

    The SDK reports any other exception to the caller as a bare "Error
    executing tool <name>". No tool here validates its arguments, so every
    failure (an unreadable ports.json, say) is the server's, and is also
    logged with a traceback.
    """

    @functools.wraps(fn)
    def inner(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001 -- deliberately broad, see docstring
            LOGGER.exception("registry-mcp tool %s failed", fn.__name__)
            raise ToolError(f"tool_failed: {type(e).__name__}: {e}") from e

    return inner


@mcp.tool()
@_wrap
def get_server_info() -> dict:
    """Return server capabilities and version info, matching the shape of
    dqm-mcp's and metacat-mcp's get_server_info() tools."""
    host = _state["public_host"] or socket.getfqdn()
    return {
        "name": "registry",
        "version": _server_version(),
        "transport": "streamable-http",
        "port": _state["port"],
        "public_host": host,
        "registry_file": str(_state["registry_file"]),
    }


@mcp.tool()
@_wrap
def say_hello(name: str = "world") -> str:
    """Return a greeting. Trivial tool proving the install/config/start pattern works end to end."""
    host = _state["public_host"] or socket.getfqdn()
    return f"Hello, {name}! registry-mcp is alive on {host}:{_state['port']}."


@mcp.tool()
@_wrap
def list_mcp_servers() -> str:
    """Return the known MCP server registry (name -> url, description) for this deployment, as JSON text."""
    return json.dumps(_build_registry(), indent=2)


@mcp.custom_route("/registry", methods=["GET"])
async def registry_endpoint(request: Request) -> JSONResponse:
    """Plain HTTP GET, outside the MCP protocol -- for client-side config sync scripts."""
    return JSONResponse(_build_registry())


@mcp.custom_route("/list", methods=["GET"])
async def list_page(request: Request) -> HTMLResponse:
    """Human-readable HTML listing of the registry -- same data as /registry, for people."""
    host = _state["public_host"] or socket.getfqdn()
    entries = _load_entries()
    rows = []
    for name, info in sorted(entries.items()):
        port = info.get("port", "")
        description = info.get("description", "")
        token = info.get("token", "no")
        url = f"http://{host}:{port}/mcp"
        rows.append(
            "<tr>"
            f"<td>{html.escape(name)}</td>"
            f"<td>{html.escape(str(port))}</td>"
            f"<td><code>{html.escape(url)}</code></td>"
            f"<td>{html.escape(token)}</td>"
            f"<td>{html.escape(description)}</td>"
            "</tr>"
        )
    body = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>MCP Registry</title>"
        "<style>"
        "body{font-family:sans-serif;margin:2rem;}"
        "table{border-collapse:collapse;}"
        "th,td{border:1px solid #ccc;padding:0.4rem 0.8rem;text-align:left;}"
        "th{background:#f0f0f0;}"
        "</style></head><body>"
        f"<h1>MCP Registry &mdash; {html.escape(host)}</h1>"
        "<table><thead><tr><th>Name</th><th>Port</th><th>URL</th><th>Token</th><th>Description</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        "<p>Machine-readable: <a href='/registry'>/registry</a></p>"
        "</body></html>"
    )
    return HTMLResponse(body)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="registry-mcp", description=__doc__)
    parser.add_argument(
        "--host",
        default=os.environ.get("REGISTRY_MCP_HOST", "0.0.0.0"),
        help="bind address (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("REGISTRY_MCP_PORT", "8000")),
        help="bind port (default: 8000)",
    )
    parser.add_argument(
        "--registry",
        default=os.environ.get("REGISTRY_MCP_REGISTRY_FILE", _default_registry_file()),
        help=(
            "path to the mcp-servers ports.json registry file (default: the "
            "template shipped in this install's share/registry-mcp/ports.json "
            "if present, else %(default)s -- pass an absolute path to your "
            "own copy for a real deployment)"
        ),
    )
    parser.add_argument(
        "--public-host",
        default=os.environ.get("REGISTRY_MCP_PUBLIC_HOST"),
        help="hostname advertised in registry URLs (default: this host's FQDN)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="import/construct only, then exit -- does not bind a socket",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)

    _state["port"] = args.port
    _state["public_host"] = args.public_host
    _state["registry_file"] = Path(args.registry)

    if args.check:
        print(
            f"OK: registry_mcp constructed "
            f"(host={args.host} port={args.port} registry={args.registry})"
        )
        return

    mcp.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
