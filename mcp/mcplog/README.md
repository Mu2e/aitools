# mcplog

Records each tool call made to a Mu2e MCP server as one row in `mcplog.calls`:

| Column | |
|---|---|
| `call_time` | when the call arrived |
| `mcp_name` | the server, as named in the registry |
| `tool_name` | as the client sent it, so it may not exist |
| `ok` | false if the call returned an error, null if it was cancelled |
| `duration_ms` | |

Who made the call, its arguments and its results are not recorded.

This is separate from `harness/usage`: the servers write these rows, so they
cover every client.

## Use in a server

Add the dependency next to `mcp`:

```toml
"mcplog @ git+https://github.com/Mu2e/aitools#subdirectory=mcp/mcplog",
```

and one call just before `mcp.run()`:

```python
mcplog.attach(mcp, "epics")
```

It uses the SDK's `middleware` list, which the SDK calls provisional: check it
when moving to a new `mcp` release.

## Turning it on

1. Create the table once: `sql/create_tables.sql`.
2. Copy `mcplog.env.example`, fill it in, and check it as the service account:

   ```bash
   (set -a; . /path/to/mcplog.env; <release>/.venv/bin/python -m mcplog)
   ```

3. Add `--mcplog-env-file /path/to/mcplog.env` to the server's
   `*-mcp-install-unit.sh` command, then restart the server. One file serves
   every server.

Without that option the server runs normally and logs nothing. The startup log
says whether logging is on.

## If the database is unavailable

Tool calls are unaffected. Rows are written by a background thread, which retries
every minute and keeps up to about 10,000 waiting rows in memory. Rows beyond
that, and any still waiting when the server stops, are lost.

## Reading it

`mcplog-summary` prints the number of calls to each server in the last day, the
last week and since logging began; `--tools` splits that by tool. To install it
in a directory of your choice (no checkout is needed):

```bash
mu2einit
slc uv                # if uv is not already on your PATH
VENV=/path/to/mcplog-venv
uv venv "$VENV"
uv pip install --python "$VENV/bin/python" \
  "mcplog @ git+https://github.com/Mu2e/aitools#subdirectory=mcp/mcplog"
```

To install from a checkout instead, give its `mcp/mcplog` directory in place of
the `mcplog @ git+...` argument.

Then, with a Kerberos ticket and a database account that may read the table:

```bash
export MCPLOG_DB="host=<db-host> port=<db-port> dbname=<db-name> gssencmode=require"
"$VENV/bin/mcplog-summary"
```

If the install or the command fails on an unexpected package, `unset PYTHONPATH`
first: the Mu2e environment sets it, and it takes precedence over the venv.

For anything else, query the table:

```sql
SELECT mcp_name, tool_name, count(*) AS calls,
       count(*) FILTER (WHERE NOT ok) AS errors,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS median_ms
  FROM mcplog.calls
 WHERE call_time > now() - interval '7 days'
 GROUP BY 1, 2 ORDER BY calls DESC;
```

## Tests

```bash
uv venv && uv pip install -e ".[dev]" && .venv/bin/pytest    # no database needed
```
