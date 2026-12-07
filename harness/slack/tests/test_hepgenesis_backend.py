"""The hep-genesis backend against a stand-in for hep-genesis's interpreter:
a script that answers like `python -m hep_genesis.agent`. No hep-genesis, no
Slack, no network."""

import asyncio
import json
import os
import stat
import textwrap
from pathlib import Path

import pytest

from mu2e_slack.backend import NotSupported
from mu2e_slack.hepgenesis_backend import HepGenesisBackend, Settings, chat_name

CLIENT = textwrap.dedent('''
    from __future__ import annotations   # as the real client: its dataclasses then need sys.modules
    import asyncio, json, os
    from dataclasses import dataclass, field
    @dataclass
    class Reply:
        text: str = ""
        usage: dict | None = None
        images: list = field(default_factory=list)
        queued: bool = False
        error: str | None = None
    class HepGenesis:
        def __init__(self, python, env=None):
            self.python, self.env = python, dict(env or {})
        async def ask(self, project_dir, chat, text, *, on_event=None, **kwargs):
            proc = await asyncio.create_subprocess_exec(
                self.python, "-m", "hep_genesis.agent", project_dir, chat, json.dumps(kwargs), text,
                stdout=asyncio.subprocess.PIPE, env={**os.environ, **self.env})
            reply = Reply()
            async for raw in proc.stdout:
                event = json.loads(raw)
                if on_event is not None:
                    await on_event(event)
                if event["type"] == "artifact":
                    reply.images.append(event["artifact"]["path"])
                if event["type"] == "turn-done":
                    reply.text, reply.usage, reply.error = event["reply"], event["usage"], event["error"]
                    reply.queued = event["queued"]
            await proc.wait()
            return reply
    def chat_url(base, project, chat):
        return f"{base}/chat/{project}~{chat}"
''')

# Stands in for <install>/current/venv/bin/python: argv is "-m hep_genesis.agent ..." or "-c <code> <project>".
PYTHON = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    if sys.argv[1] == "-c":      # the line that makes a missing project
        os.makedirs(os.path.join(os.environ["HEP_PROJECTS_DIR"], sys.argv[3])); print(sys.argv[3]); sys.exit(0)
    args = sys.argv[3:]
    if args[:1] == ["--list-servers"]:
        print("daq   streamable-http  enabled"); print("dcs   streamable-http  enabled"); sys.exit(0)
    project_dir, chat, options, text = args
    def emit(**event): print(json.dumps(event), flush=True)
    if text == "fail":
        emit(type="turn-done", reply="", usage=None, error="Traceback\\nmodel endpoint refused", queued=False); sys.exit(0)
    if text == "busy":
        emit(type="turn-done", reply="", usage=None, error=None, queued=True); sys.exit(0)
    emit(type="tool-call", call={"server": "daq", "tool": "get_current_state", "args": {"subsystem": "crv"}})
    emit(type="assistant-delta", delta="Run")
    plot = os.path.join(project_dir, "plot.png")
    open(plot, "wb").write(b"PNG-bytes")
    emit(type="artifact", artifact={"kind": "image", "path": plot})
    os.makedirs(os.path.join(project_dir, "chats"), exist_ok=True)
    open(os.path.join(project_dir, "chats", chat + ".json"), "a").close()
    said = {"chat": chat, "project": os.path.basename(project_dir), "options": json.loads(options), "text": text,
            "coding": os.environ.get("HEP_CODING"), "servers_file": os.environ.get("HEP_SERVERS_FILE")}
    emit(type="turn-done", reply=json.dumps(said), usage={"input": 1200, "output": 30}, error=None, queued=False)
''')


@pytest.fixture
def settings(tmp_path):
    release = tmp_path / "hg" / "current"
    (release / "venv" / "bin").mkdir(parents=True)
    python = release / "venv" / "bin" / "python"
    python.write_text(PYTHON)
    python.chmod(python.stat().st_mode | stat.S_IXUSR)
    client = release / "src" / "backend" / "src" / "hep_genesis" / "client.py"
    client.parent.mkdir(parents=True)
    client.write_text(CLIENT)
    data = tmp_path / "data"
    (data / "projects").mkdir(parents=True)
    (data / ".env").write_text("")
    return Settings({"HEP_GENESIS_ROOT": str(tmp_path / "hg"), "HG_DATA_DIR": str(data),
                     "MU2E_SLACK_HG_SERVERS": "daq, dcs", "MU2E_SLACK_HG_WEB_URL": "http://host:8110/"})


def test_settings_need_the_install_and_the_data_folder():
    with pytest.raises(RuntimeError):
        Settings({"HG_DATA_DIR": "/x"})


def test_chat_name_is_stable_and_plain():
    assert chat_name("C0B0SEM9RE0:1796590550.704674") == "slack-c0b0sem9re0-1796590550-704674"
    assert chat_name("D1:2.3") == chat_name("D1:2.3")


def test_a_thread_is_one_limited_chat(settings):
    async def go():
        backend = HepGenesisBackend(settings)
        await backend.open()
        assert settings.project_dir.is_dir()            # the project was made
        conv = await backend.new_conversation("C1:17.5", {"user_name": "alice", "slack_channel": "mu2e-shift"})
        seen = []

        async def on_tool(name, args):
            seen.append((name, args))

        said = json.loads(await conv.ask("what state is the DAQ in?", on_tool))
        assert seen == [("daq__get_current_state", {"subsystem": "crv"})]
        assert said["chat"] == "slack-c1-17-5" and said["project"] == "slack"
        # the first message of a chat says where it comes from and what the rules are
        assert said["text"].startswith("[Slack #mu2e-shift, from alice. This chat is a Slack thread")
        assert said["text"].endswith("]\n\nwhat state is the DAQ in?")
        assert [(image.name, image.data) for image in conv.turn_shown] == [("plot.png", b"PNG-bytes")]
        assert json.loads(await conv.ask("and now?"))["text"] == "and now?"   # later messages as they are
        options = said["options"]
        assert options["servers"] == ["daq", "dcs"] and options["budget"] == {"minutes": 10.0, "tool_calls": 40}
        assert options["keep_limits"] is True and options["no_memory"] is True
        assert options["source"] == "slack" and options["principal"] == "alice"
        assert said["coding"] == "0" and said["servers_file"].endswith("data/servers.json")
        status = conv.status()
        assert status["turns"] == 2 and status["tool_calls"] == 2 and status["input_tokens"] == 2400
        assert conv.links() == {"this chat in hep-genesis": "http://host:8110/chat/slack~slack-c1-17-5"}
        assert conv.usage_snapshot() is None
        # the same thread again (after the adapter forgot it) is the same chat
        again = await backend.new_conversation("C1:17.5", {})
        assert again.chat == conv.chat
        assert "could not answer: model endpoint refused" in await conv.ask("fail")
        assert "still working" in await conv.ask("busy")
        for unsupported in (conv.reset, lambda: conv.set_model("x")):
            with pytest.raises(NotSupported):
                unsupported()
        with pytest.raises(NotSupported):
            await conv.compact()
        ok, lines = await backend.check()
        assert ok and any("--list-servers: exit 0, 2 line(s)" in line for line in lines)

    asyncio.run(go())


def test_check_names_what_is_missing(settings, monkeypatch):
    monkeypatch.setattr(settings, "servers", ["daq", "nosuch"])
    ok, lines = asyncio.run(HepGenesisBackend(settings).check())
    assert not ok and any("NOT in hep-genesis's server list: nosuch" in line for line in lines)
    os.remove(settings.client_file)
    ok, lines = asyncio.run(HepGenesisBackend(settings).check())
    assert not ok and any("MISSING client" in line for line in lines)
