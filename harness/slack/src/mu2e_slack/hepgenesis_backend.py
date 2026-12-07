"""hep-genesis as the agent behind the Slack adapter.

One Slack thread is one hep-genesis quick chat: every message runs
``hep-genesis-agent --quick`` once, in its own process, on the chat file
``<data>/projects/<project>/chats/slack-<channel>-<thread>.json`` (through
hep-genesis's own ``client.py``, see its docs/WEB.md, "Calling hep-genesis
from another program"). So a thread

- has the MCP servers, context, skills and model of that hep-genesis
  deployment, and nothing configured here;
- shows up in its web UI (chat list, source "slack") and can be continued
  there; ``!links`` gives the address when ``MU2E_SLACK_HG_WEB_URL`` is set;
- keeps its history on disk: a thread picked up again after the adapter
  forgot it (idle timeout, a restart) continues the same chat.

Each chat is held to the limits of its first turn (``--keep-limits``): the
servers of ``MU2E_SLACK_HG_SERVERS``, the budget, no coding tasks, and no
``remember`` (a chat that anyone in a channel can steer must not write the
shared memory). Usage is logged by hep-genesis itself (its turn hook), so
the adapter writes no usage record.

Chosen with ``MU2E_SLACK_BACKEND=hep-genesis``. Environment (``mu2e-slack-bot
--check`` shows what was found):

  HEP_GENESIS_ROOT          the install: <root>/current (required)
  HG_DATA_DIR               its data folder (required)
  HEP_ENV_FILE              its .env (default <data>/.env)
  MU2E_SLACK_HG_PROJECT     project the chats go to (default "slack"; made when missing)
  MU2E_SLACK_HG_SERVERS     comma-separated server names (default: all enabled ones)
  MU2E_SLACK_HG_MINUTES     budget per message (default 10)
  MU2E_SLACK_HG_TOOL_CALLS  budget per message (default 40)
  MU2E_SLACK_HG_WEB_URL     the web UI's address, for !links
  MU2E_SLACK_HG_RULES       a note put before the first message of a thread, in
                            place of DEFAULT_RULES ("-" for none)

Images a tool returned and hep-genesis showed are posted to the thread (up to
the adapter's limit). Not offered (the adapter answers "not available with
this bot"): !reset, !compact (long chats compact themselves) and !model.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from .backend import Backend, Conversation, NotSupported, OnTool

log = logging.getLogger(__name__)

# Put before the first message of a thread: hep-genesis does not know by
# itself that the chat comes from Slack, or who may be reading.
DEFAULT_RULES = (
    "This chat is a Slack thread; your answer is posted there for everyone in the channel. "
    "Keep it short and plain, with the key numbers and where they come from. "
    "Do not write anywhere else unless the person asks for it: no Slack posts of your own, "
    "and an agent note or agentlog report only when the finding really matters to the shifters "
    "beyond this thread; then say in your answer what you wrote where.")
MAX_IMAGE_BYTES = 3_500_000


class ShownImage:
    """An image for the adapter to post after the answer (it reads .name and .data)."""

    def __init__(self, name: str, data: bytes):
        self.name = name
        self.data = data


class Settings:
    """Where the hep-genesis deployment is, from the environment."""

    def __init__(self, env: dict[str, str] | None = None):
        env = dict(os.environ if env is None else env)
        root = env.get("HEP_GENESIS_ROOT", "").strip()
        data = env.get("HG_DATA_DIR", "").strip()
        if not root or not data:
            raise RuntimeError("HEP_GENESIS_ROOT (the hep-genesis install) and HG_DATA_DIR (its data folder) must be set")
        self.release = Path(root) / "current"
        self.data = Path(data)
        self.python = str(self.release / "venv" / "bin" / "python")
        self.client_file = self.release / "src" / "backend" / "src" / "hep_genesis" / "client.py"
        self.project = env.get("MU2E_SLACK_HG_PROJECT", "").strip() or "slack"
        self.servers = [name.strip() for name in env.get("MU2E_SLACK_HG_SERVERS", "").split(",") if name.strip()]
        self.minutes = float(env.get("MU2E_SLACK_HG_MINUTES", "").strip() or 10)
        self.tool_calls = int(env.get("MU2E_SLACK_HG_TOOL_CALLS", "").strip() or 40)
        self.web_url = env.get("MU2E_SLACK_HG_WEB_URL", "").strip().rstrip("/")
        self.env_file = env.get("HEP_ENV_FILE", "").strip() or str(self.data / ".env")
        rules = env.get("MU2E_SLACK_HG_RULES", "").strip()
        self.rules = "" if rules == "-" else (rules or DEFAULT_RULES)

    @property
    def project_dir(self) -> Path:
        return self.data / "projects" / self.project

    def child_env(self) -> dict[str, str]:
        """What a turn's process gets, as the hep-genesis service units set it."""
        env = {
            "HEP_PROJECTS_DIR": str(self.data / "projects"),
            "HEP_WORKSPACE_DIR": str(self.data / "workspace"),
            "HEP_STAGING_DIR": str(self.data / "staging"),
            "DISPATCH_ARTIFACT_DIR": str(self.data / "artifacts"),
            "HEP_SERVERS_FILE": str(self.data / "servers.json"),
            "HEP_CONTEXT_FILE": str(self.release / "site" / "context.md"),
            "HEP_MODEL_PRESETS_FILE": str(self.release / "site" / "models.json"),
            "HEP_ENV_FILE": self.env_file,
            "HEP_CODING": "0",   # a chat that anyone in a channel can steer runs no commands
            "PYTHONUNBUFFERED": "1",
        }
        logger = self.release / "usage" / "log-session.py"
        if logger.is_file():
            env["HEP_TURN_HOOK"] = f"{self.python} {logger}"
        return env


def load_client(client_file: Path):
    """hep-genesis's client.py, from the install (it imports the standard
    library only, so it loads into this environment)."""
    spec = importlib.util.spec_from_file_location("hep_genesis_client", client_file)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {client_file}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module   # its dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def chat_name(key: str) -> str:
    """The chat of a Slack thread ("<channel>:<thread_ts>"): the same name
    every time, so a thread picked up again continues its chat."""
    return "slack-" + re.sub(r"[^A-Za-z0-9]+", "-", key).strip("-").lower()


class HepGenesisConversation(Conversation):
    def __init__(self, key: str, settings: Settings, client: Any, context: dict[str, Any]):
        self.key = key
        self.settings = settings
        self.client = client
        self.context = context
        self.chat = chat_name(key)
        self.lock = asyncio.Lock()
        self.last_active = time.monotonic()
        self.tool_notifications = True
        self.model = "(set in hep-genesis)"
        self.turns = 0
        self.tool_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.last_error = ""
        self.turn_shown: list[ShownImage] = []   # the adapter posts these after the answer

    async def ask(self, text: str, on_tool: OnTool | None = None) -> str:
        self.turns += 1

        async def on_event(event: dict) -> None:
            if event.get("type") != "tool-call":
                return
            self.tool_calls += 1
            call = event.get("call") or {}
            if on_tool is not None:
                name = "__".join(part for part in (call.get("server"), call.get("tool")) if part)
                await on_tool(name or "tool", call.get("args") or {})

        self.turn_shown = []
        chat_file = self.settings.project_dir / "chats" / f"{self.chat}.json"
        if self.settings.rules and not chat_file.exists():   # the first message of this chat
            where = self.context.get("slack_channel")
            who = self.context.get("user_name")
            origin = "Slack" + (f" #{where}" if where and not self.context.get("is_dm") else "") + (f", from {who}" if who else "")
            text = f"[{origin}. {self.settings.rules}]\n\n{text}"
        hep_genesis = self.client.HepGenesis(self.settings.python, env=self.settings.child_env())
        reply = await hep_genesis.ask(
            str(self.settings.project_dir), self.chat, text, on_event=on_event,
            servers=self.settings.servers or None,
            budget={"minutes": self.settings.minutes, "tool_calls": self.settings.tool_calls},
            keep_limits=True, no_memory=True, source="slack",
            principal=self.context.get("user_name") or None)
        self.last_active = time.monotonic()
        usage = reply.usage or {}
        self.input_tokens += int(usage.get("input") or 0)
        self.output_tokens += int(usage.get("output") or 0)
        self.last_error = reply.error or ""
        for path in getattr(reply, "images", None) or []:
            try:
                data = Path(path).read_bytes()
            except OSError as exc:
                log.warning("thread %s: image %s not read: %s", self.key, path, exc)
                continue
            if len(data) <= MAX_IMAGE_BYTES:
                self.turn_shown.append(ShownImage(Path(path).name, data))
        if reply.error:
            log.warning("thread %s (chat %s): %s", self.key, self.chat, reply.error.splitlines()[-1][:300])
        if reply.queued:
            return "_This thread is still working on the message before; this one was added to it._"
        if reply.text:
            return reply.text
        if reply.error:
            return f"_hep-genesis could not answer: {reply.error.splitlines()[-1][:300]}_"
        return "(no answer)"

    def status(self) -> dict[str, Any]:
        return {
            "model": self.model, "turns": self.turns, "llm_calls": 0, "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "last_prompt_tokens": 0, "context_limit": 0, "tool_notifications": self.tool_notifications,
            "hep-genesis chat": f"{self.settings.project}/{self.chat}",
            "servers": ", ".join(self.settings.servers) or "all enabled in hep-genesis",
            "budget per message": f"{self.settings.minutes:g} min, {self.settings.tool_calls} tool calls",
            **({"last error": self.last_error.splitlines()[-1][:200]} if self.last_error else {}),
        }

    def links(self) -> dict[str, str]:
        if not self.settings.web_url:
            return {}
        return {"this chat in hep-genesis": self.client.chat_url(self.settings.web_url, self.settings.project, self.chat)}

    def reset(self) -> None:
        raise NotSupported("the chat is kept by hep-genesis; start a new Slack thread for a fresh conversation")

    async def compact(self) -> str:
        raise NotSupported("hep-genesis compacts a long chat by itself")

    def set_model(self, name: str) -> None:
        raise NotSupported("the model is set in hep-genesis (its Models panel)")

    def usage_snapshot(self) -> dict[str, Any] | None:
        return None  # hep-genesis logs its own usage after every turn


class HepGenesisBackend(Backend):
    name = "hep-genesis"
    adapter_usage_log = False

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client: Any = None

    # Makes a missing project the way hep-genesis's own commands do, and
    # prints its folder name (a project's folder is its slug).
    MAKE_PROJECT = ("import sys; from hep_genesis import projects; name = sys.argv[1]; "
                    "meta = projects.get_project(name) or projects.get_project(projects.slugify(name)) "
                    "or projects.create_project(name); print(projects.project_dir(meta).name)")

    async def _run(self, *args: str, timeout: float = 120) -> tuple[int, str]:
        """The install's interpreter with these arguments; (exit status, output)."""
        proc = await asyncio.create_subprocess_exec(
            self.settings.python, *args,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **self.settings.child_env()})
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return 1, f"no answer within {timeout:.0f} s"
        return proc.returncode or 0, out.decode("utf-8", "replace")

    async def open(self) -> None:
        self.client = load_client(self.settings.client_file)
        if not self.settings.project_dir.is_dir():
            status, out = await self._run("-c", self.MAKE_PROJECT, self.settings.project)
            folder = out.strip().splitlines()[-1] if status == 0 and out.strip() else ""
            if not folder or not (self.settings.data / "projects" / folder).is_dir():
                raise RuntimeError(f"could not make the project {self.settings.project} (exit {status}): {out[-300:]}")
            if folder != self.settings.project:
                log.info("the project %s is the folder %s", self.settings.project, folder)
                self.settings.project = folder
            log.info("hep-genesis project for Slack threads: %s", folder)

    async def close(self) -> None:
        return None

    async def new_conversation(self, key: str, context: dict[str, Any]) -> HepGenesisConversation:
        conv = HepGenesisConversation(key, self.settings, self.client, context)
        log.info("Slack thread %s -> hep-genesis chat %s/%s", key, self.settings.project, conv.chat)
        return conv

    async def close_conversation(self, conv: Conversation) -> None:
        return None  # nothing is held between turns: the chat is a file

    async def list_models(self) -> list[str]:
        return []

    def tools_by_server(self) -> tuple[dict[str, list[str]], dict[str, str]]:
        names = self.settings.servers or ["(all servers enabled in hep-genesis)"]
        return {name: ["see hep-genesis"] for name in names}, {}

    async def check(self) -> tuple[bool, list[str]]:
        settings = self.settings
        ok = True
        lines = [f"hep-genesis install: {settings.release}", f"  data folder: {settings.data}",
                 f"  project: {settings.project}" + ("" if settings.project_dir.is_dir() else "  (made at the first start)"),
                 f"  servers: {', '.join(settings.servers) or 'all enabled ones'}",
                 f"  budget per message: {settings.minutes:g} min, {settings.tool_calls} tool calls",
                 f"  web links: {settings.web_url or '(MU2E_SLACK_HG_WEB_URL unset: !links gives nothing)'}"]
        for what, path in (("interpreter", Path(settings.python)), ("client", settings.client_file),
                           ("data folder", settings.data), (".env", Path(settings.env_file))):
            if not path.exists():
                ok = False
                lines.append(f"  MISSING {what}: {path}")
        if ok:
            try:
                load_client(settings.client_file)
            except Exception as exc:  # noqa: BLE001
                ok = False
                lines.append(f"  the client does not load: {exc}")
        if ok:
            status, out = await self._run("-m", "hep_genesis.agent", "--list-servers")
            listed = [line for line in out.splitlines() if line.strip()]
            lines.append(f"  hep-genesis --list-servers: exit {status}, {len(listed)} line(s)")
            lines.extend("    " + line[:160] for line in listed[:25])
            ok = status == 0
            missing = [name for name in settings.servers if not any(name in line for line in listed)]
            if missing:
                ok = False
                lines.append(f"  NOT in hep-genesis's server list: {', '.join(missing)}")
        return ok, lines
