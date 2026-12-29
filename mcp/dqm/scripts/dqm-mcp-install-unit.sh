#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage:
  dqm-mcp-install-unit.sh --mikey-keys-file <path> | --no-auth
                           [--port <port>] [--host <host>] [--qe-base-url <url>]
                           [--qe-dbname <name>] [--qe-timeout-seconds <secs>]
                           [--mcplog-env-file <path>]
                           [--no-enable]

Renders a systemd --user unit for dqm-mcp into THIS install's own share/
directory (share/dqm-mcp/dqm-mcp.service) -- not into ~/.config -- and
registers it with `systemctl --user link`, which creates a symlink in
~/.config/systemd/user pointing back here. So the real unit file content
stays with the installed code; ~/.config only ever holds a pointer to it.

--mikey-keys-file sets MIKEY_KEYS_FILE (the path itself isn't sensitive,
only the file's contents are -- mikey's own file permissions are the
actual protection). It is REQUIRED: pass it, or pass --no-auth to state
explicitly that you want an unauthenticated server.

That is deliberate. dqm-mcp starts happily with auth off, so a redeploy
that forgets this flag would silently reopen the server to anyone who can
reach the port, with nothing failing to signal it.

--mcplog-env-file names the settings for logging each tool call to a database
(see mcp/mcplog/README.md). Without it the server runs but logs no calls.

ExecStart is resolved from this script's own location (same trick
dqm-mcp.sh uses to find its sibling), so no path needs to be hand-edited or
substituted. Any QE flag left unset is simply omitted from ExecStart, so
dqm-mcp falls back to its own built-in defaults (nocache endpoint,
mu2e_dqm_prd, 30s timeout) or the DQM_QE_* env vars, same as running it
directly.

Safe to re-run (e.g. after changing --port, or after a redeploy):
re-linking and re-enabling an already-installed unit is a no-op other than
picking up the new ExecStart/Environment lines.

Examples:
  <venv>/bin/dqm-mcp-install-unit.sh --mikey-keys-file /path/to/keys
  <venv>/bin/dqm-mcp-install-unit.sh --port 8001 \
      --mikey-keys-file /path/to/keys --no-enable
  <venv>/bin/dqm-mcp-install-unit.sh --no-auth      # deliberately open
USAGE
  exit 2
}

port=8001
host=0.0.0.0
mikey_keys_file=""
no_auth=0
qe_base_url=""
qe_dbname=""
qe_timeout_seconds=""
mcplog_env_file=""
do_enable=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) port="$2"; shift 2 ;;
    --host) host="$2"; shift 2 ;;
    --mikey-keys-file) mikey_keys_file="$2"; shift 2 ;;
    --no-auth) no_auth=1; shift ;;
    --qe-base-url) qe_base_url="$2"; shift 2 ;;
    --qe-dbname) qe_dbname="$2"; shift 2 ;;
    --qe-timeout-seconds) qe_timeout_seconds="$2"; shift 2 ;;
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
share_dir="$venv_root/share/dqm-mcp"
unit_file="$share_dir/dqm-mcp.service"

mkdir -p "$share_dir"

exec_start="$script_dir/dqm-mcp.sh --host=$host --port=$port"
[[ -n "$qe_base_url" ]] && exec_start="$exec_start --qe-base-url=$qe_base_url"
[[ -n "$qe_dbname" ]] && exec_start="$exec_start --qe-dbname=$qe_dbname"
[[ -n "$qe_timeout_seconds" ]] && exec_start="$exec_start --qe-timeout-seconds=$qe_timeout_seconds"

environment_lines=""
[[ -n "$mikey_keys_file" ]] && environment_lines="Environment=MIKEY_KEYS_FILE=$mikey_keys_file"$'\n'

mcplog_line=""
[[ -n "$mcplog_env_file" ]] && mcplog_line="EnvironmentFile=$mcplog_env_file"$'\n'

cat > "$unit_file" <<EOF
[Unit]
Description=dqm-mcp (read-only streamable-HTTP MCP server for Mu2e DQM Query Engine access)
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
  systemctl --user enable --now dqm-mcp
  systemctl --user status dqm-mcp --no-pager
else
  echo "Run manually:"
  echo "  systemctl --user enable --now dqm-mcp"
fi
