-- One row per tool call made to a Mu2e MCP server.
--
-- Written by the servers themselves, so it covers every client. That makes it
-- different from usage.sessions, which the AI harnesses write about their own
-- sessions.
--
-- Who made the call, its arguments and its results are deliberately not recorded.
--
-- Run once, by a member of admin_role (owner of the other schemas here):
--   psql "host=<db-host> port=<db-port> dbname=<db-name>" -f create_tables.sql
-- Safe to re-run.

BEGIN;

SET LOCAL ROLE admin_role;

CREATE SCHEMA IF NOT EXISTS mcplog AUTHORIZATION admin_role;

CREATE TABLE IF NOT EXISTS mcplog.calls (
    call_time    TIMESTAMPTZ NOT NULL DEFAULT now(),  -- when the call arrived
    mcp_name     TEXT        NOT NULL,   -- as in the registry: epics, runs, ...
    tool_name    TEXT        NOT NULL,   -- as the client sent it, so it may not exist
    ok           BOOLEAN,                -- false if the tool returned an error
    duration_ms  INTEGER
);

CREATE INDEX IF NOT EXISTS calls_time_idx ON mcplog.calls (call_time);

-- Append-only: the servers (mu2eai, through update_role) can add and read rows
-- but not change or delete them.
GRANT USAGE ON SCHEMA mcplog TO update_role;
GRANT SELECT, INSERT ON mcplog.calls TO update_role;

COMMIT;
