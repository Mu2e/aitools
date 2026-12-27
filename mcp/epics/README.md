# epics-mcp

Read-only streamable-HTTP MCP server for the Mu2e EPICS archive database
(`dcs_archive`): the recorded history of slow-controls variables such as
temperatures, voltages, currents, PDUs, computer status, weather, building and
accelerator readings. mikey-authenticated (auth stays off unless
`MIKEY_KEYS_FILE` is set, same as the other servers here).

It follows the access pattern of `EpicsTool` in `Offline/DbService` (name to
`channel_id` in `channel`, then rows of `sample`), reading through Query Engine
(QE) over HTTPS with only the Python standard library. No Offline environment
or credentials are needed. All reads use the no-cache QE endpoint, because
samples are added continuously.

## Exposed tools

- `search_variables(query=, limit=, offset=)` -- names and descriptions
  containing every term; `*` and `?` terms match the whole name. When the
  matches do not fit, it adds `name_patterns`, the matching names with numbers
  collapsed to `#`, which reduces the ~23,700 names to ~450 patterns.
- `get_variable_info(name)` -- unit, limits, group, first and latest sample.
- `get_value_at(names, time=)` -- the value of up to 50 variables at one
  moment, default now.
- `get_timeseries(name, start=, end=, days=, mode=, max_points=,
  newest_first=, include_invalid=)` -- history in `start <= time < end`:
  - `auto` (default): statistics, plus all samples if there are at most
    `max_points` (default 200, ceiling 2000), otherwise that many bins with
    min, median, max and mean.
  - `summary`: statistics only.
  - `raw`: samples only, with `next_start`/`next_end` to continue.
- `get_server_info()` -- version, configuration, limits.

## Times

`sample.smpl_time` is a `timestamp with time zone`, so stored times are
unambiguous. This server speaks Fermilab local time (`America/Chicago`) in both
directions: an input without an offset is local, a bare date is midnight at the
start of that day, and output always carries the offset. It sends UTC to the
database, so nothing depends on the database session's time zone. In the
repeated hour when daylight saving ends, an input without an offset means the
first (CDT) pass.

This differs from `epicsTool --time`, whose help says a time without a zone is
UTC.

## What the archive data looks like

These properties, seen in the database, are why the tools do more than pass
rows through:

- **Samples are stored on change.** A steady value can have no samples for
  hours. Results therefore include the value in force at the start of the
  window, and statistics are weighted by how long each value held.
- **Not every number is a reading.** Rows with severity `INVALID` or
  `UNDEFINED` hold a placeholder, nearly always `0.0`. They are returned as null
  with a `flag` and left out of statistics, unless `include_invalid=true`.
- **The archiver's notes are mixed in.** `Archive_Off`, `Disconnected` and
  `Write_Error` appear as string rows among a channel's floats. Together with
  invalid rows they form the `interruptions` in a summary.
- **Garbage can be flagged as valid.** For example a DTC temperature reports
  528455816 degC with severity `MAJOR`. The server does not guess at these;
  it reports the median and percentiles beside the mean.

## Size limits

A channel can have over a million samples, and QE has no aggregate functions,
so reducing a history means reading all its rows. One call reads at most
`EPICS_MCP_MAX_SCAN_ROWS` (300,000, up to about 20 s). Past that, the result
says `scan.complete: false` and describes only the part up to
`scan.covered_to`.

## Not covered

The same database has `trk_channel` and `trk_value` tables with tracker power
supply readings, separate from `channel` and `sample`. `EpicsTool` does not read
them, and neither does this server.

## Environment variables

| Variable                    | Default          | Purpose                                 |
|-----------------------------|------------------|-----------------------------------------|
| `EPICS_MCP_HOST`            | `0.0.0.0`        | HTTP bind host                          |
| `EPICS_MCP_PORT`            | `8012`           | HTTP bind port                          |
| `EPICS_MCP_QE_URL`          | QE no-cache URL  | Query Engine `query` endpoint           |
| `EPICS_MCP_DBNAME`          | `dcs_archive`    | QE database name                        |
| `EPICS_MCP_TIMEOUT_SECONDS` | `90`             | timeout for one QE request              |
| `EPICS_MCP_MAX_SCAN_ROWS`   | `300000`         | most rows read to reduce one timeline   |
| `EPICS_MCP_LOG_LEVEL`       | `INFO`           | logger level                            |
| `MIKEY_KEYS_FILE`           | _(unset)_        | mikey's keys file; unset means auth off |

## Local dev

```bash
mu2einit
slc uv
cd aitools/mcp/epics
uv venv
uv pip install -e ".[dev]"
.venv/bin/pytest                 # no network needed
.venv/bin/epics-mcp.sh --check   # reads a small table from the database
.venv/bin/epics-mcp.sh --port=8012
.venv/bin/python scripts/smoke_test_http.py http://127.0.0.1:8012 [mikey_<token>]
```

## Server-account install

```bash
cd aitools/mcp/epics
./scripts/install.sh /path/to/deploy/epics <tag>
/path/to/deploy/epics/current/.venv/bin/epics-mcp.sh --check
/path/to/deploy/epics/current/.venv/bin/epics-mcp-install-unit.sh \
  --port 8012 --mikey-keys-file /path/to/shared/keys
```

Also add the `epics` entry from `registry/config/ports.json` to the deployed
registry's own `ports.json`; installs do not update that file.

## Client config

```bash
claude mcp add --transport http --scope user epics http://<host>:8012/mcp \
  --header "Authorization: Bearer <mikey-token>"
```
