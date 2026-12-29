#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage:
  epics-mcp-install-unit.sh --mikey-keys-file <path> | --no-auth
                            [--port <port>] [--host <host>]
                            [--timeout-seconds <secs>] [--max-scan-rows <n>]
                            [--mcplog-env-file <path>]
                            [--no-enable]

Renders a systemd --user unit for epics-mcp into THIS install's own share/
directory (share/epics-mcp/epics-mcp.service) -- not into ~/.config -- and
registers it with `systemctl --user link`, which creates a symlink in
~/.config/systemd/user pointing back here. So the real unit file content
stays with the installed code; ~/.config only ever holds a pointer to it.

--mcplog-env-file names the settings for logging each tool call to a database
(see mcp/mcplog/README.md). Without it the server runs but logs no calls.

Nothing here is a credential (Query Engine needs no secrets), so config goes
straight into the unit as plain Environment=/ExecStart values, not an
EnvironmentFile=.

--mikey-keys-file sets MIKEY_KEYS_FILE (the path itself isn't sensitive,
only the file's contents are -- mikey's own file permissions are the
actual protection). It is REQUIRED: pass it, or pass --no-auth to state
explicitly that you want an unauthenticated server.

That is deliberate. epics-mcp starts happily with auth off, so a redeploy
that forgets this flag would silently reopen the server to anyone who can
reach the port, with nothing failing to signal it.

ExecStart itself is resolved from this script's own location (same trick
epics-mcp.sh uses to find its sibling), so no path needs to be hand-edited
or substituted.

Safe to re-run (e.g. after changing --port, or after a redeploy):
re-linking and re-enabling an already-installed unit is a no-op other than
picking up the new ExecStart/Environment lines.

Examples:
  <venv>/bin/epics-mcp-install-unit.sh --mikey-keys-file /path/to/keys
  <venv>/bin/epics-mcp-install-unit.sh --port 8012 \
      --mikey-keys-file /path/to/keys --max-scan-rows 500000
  <venv>/bin/epics-mcp-install-unit.sh --no-auth      # deliberately open
USAGE
  exit 2
}

port=8012
host=0.0.0.0
mikey_keys_file=""
no_auth=0
timeout_seconds=""
max_scan_rows=""
mcplog_env_file=""
do_enable=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) port="$2"; shift 2 ;;
    --host) host="$2"; shift 2 ;;
    --mikey-keys-file) mikey_keys_file="$2"; shift 2 ;;
    --no-auth) no_auth=1; shift ;;
    --timeout-seconds) timeout_seconds="$2"; shift 2 ;;
    --max-scan-rows) max_scan_rows="$2"; shift 2 ;;
    --mcplog-env-file) mcplog_env_file="$2"; shift 2 ;;
    --no-enable) do_enable=0; shift ;;
    --help|-h) usage ;;
    *) echo "ERROR: unknown argument: $1" >&2; usage ;;
  esac
done

# Auth must be an explicit choice: the server starts fine either way, so a
# forgotten flag would go unnoticed until someone probes the port.
if [[ -n "$mikey_keys_file" && $no_auth -eq 1 ]]; then
  echo "ERROR: --mikey-keys-file and --no-auth are mutually exclusive" >&2
  exit 2
fi
if [[ -z "$mikey_keys_file" && $no_auth -eq 0 ]]; then
  echo "ERROR: no authentication configured." >&2
  echo "  Pass --mikey-keys-file <path> to enable mikey auth (what you almost" >&2
  echo "  certainly want), or --no-auth to deliberately run an open server." >&2
  echo "  Note that omitting this on a redeploy silently reopens a server that" >&2
  echo "  was previously authenticated." >&2
  exit 2
fi
if [[ -n "$mikey_keys_file" && ! -f "$mikey_keys_file" ]]; then
  echo "ERROR: mikey keys file not found: $mikey_keys_file" >&2
  exit 2
fi

if [[ -n "$mcplog_env_file" && ! -f "$mcplog_env_file" ]]; then
  echo "ERROR: --mcplog-env-file not found: $mcplog_env_file" >&2
  exit 2
fi

script_dir="$(cd "$(dirname "$0")" && pwd)"
venv_root="$(cd "$script_dir/.." && pwd)"
share_dir="$venv_root/share/epics-mcp"
unit_file="$share_dir/epics-mcp.service"

mkdir -p "$share_dir"

exec_start="$script_dir/epics-mcp.sh --host=$host --port=$port"
[[ -n "$timeout_seconds" ]] && exec_start="$exec_start --timeout-seconds=$timeout_seconds"
[[ -n "$max_scan_rows" ]] && exec_start="$exec_start --max-scan-rows=$max_scan_rows"

environment_lines=""
[[ -n "$mikey_keys_file" ]] && environment_lines="Environment=MIKEY_KEYS_FILE=$mikey_keys_file"$'\n'

mcplog_line=""
[[ -n "$mcplog_env_file" ]] && mcplog_line="EnvironmentFile=$mcplog_env_file"$'\n'

cat > "$unit_file" <<EOF
[Unit]
Description=epics-mcp (read-only streamable-HTTP MCP server for the Mu2e EPICS archive database)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
${environment_lines}ExecStart=$exec_start
${mcplog_line}Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

echo "Wrote unit: $unit_file"
echo "  mcplog:   ${mcplog_env_file:-off (no --mcplog-env-file)}"
if [[ -n "$mikey_keys_file" ]]; then
  echo "  auth:  mikey  (keys file: $mikey_keys_file)"
else
  echo "  auth:  DISABLED -- this server is open to anyone who can reach port $port"
fi
mkdir -p "$HOME/.config/systemd/user"
systemctl --user link --force "$unit_file"
systemctl --user daemon-reload

if [[ $do_enable -eq 1 ]]; then
  systemctl --user enable --now epics-mcp
  systemctl --user status epics-mcp --no-pager
else
  echo "Run manually:"
  echo "  systemctl --user enable --now epics-mcp"
fi
