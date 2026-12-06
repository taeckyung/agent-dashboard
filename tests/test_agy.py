"""Gemini turns on the Antigravity CLI (agy): the stream translation, the approval hook and real agy runs.

Run: python3 tests/test_agy.py
The parts that run agy are skipped when agy is not installed or not signed in. They register the dashboard's hook in
agy's hooks file of this account (~/.gemini/config/hooks.json) and put that entry back as it was at the end.
"""

import asyncio
import atexit
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
ROOT = Path(__file__).resolve().parent / "run" / f"agy-{os.getpid()}"
shutil.rmtree(ROOT, ignore_errors=True)
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
(ROOT / "agents").mkdir(parents=True)
(ROOT / "work").mkdir()
NAMES = ["기획자", "개발자", "작가"]
for n in NAMES:
    (ROOT / "agents" / f"{n}.md").write_text(f"임무: {n} 역할 본문", encoding="utf-8")

fake = ROOT / "claude"  # a Claude Code stand-in for the turns of Claude models
fake.write_text(
    """#!/usr/bin/env python3
import json, os, sys, uuid
args, prompt = sys.argv[1:], sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps({"args": args, "prompt": prompt}) + "\\n")
sid = args[args.index("--resume") + 1] if "--resume" in args else "s-" + uuid.uuid4().hex[:6]
print(json.dumps({"type": "result", "result": "CLAUDE-REPLY mango", "session_id": sid, "is_error": False}), flush=True)
"""
)
fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
os.environ["FAKE_LOG"] = str(ROOT / "claude_calls.jsonl")
AGY_BIN = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
(ROOT / "yaml.py").write_text("import json\nsafe_load = json.loads\n")
agents = {"기획자": {"tools": "Read"}, "개발자": {"tools": "Read,Write"}, "작가": {"tools": "Read"}}
config = {"language": "ko", "lead": "기획자", "log_dir": str(ROOT / "logs"), "work_dir": str(ROOT / "work"), "stream_interval_sec": 0, "claude_bin": str(fake), "claude_engine": "cli", "agy_bin": AGY_BIN, "router": False, "agents": agents}
(ROOT / "config.yaml").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
os.environ["AGENT_DASHBOARD_HOME"] = str(ROOT)
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(ROOT))
from agent_dashboard import agy_engine, agy_hook, approvals, engine, store  # noqa: E402

FAILED = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    if not cond:
        FAILED.append(name)


# --- the stream translation, on lines agy 1.5.23 wrote -------------------------------------------------------------
CID = "15b6bdfe-5a97-4342-a224-1ef86ac55ded"
step = lambda i, kind, **kw: {"event": "step_update", "step_update": {"conversation_id": CID, "step_index": i, "step_type": kind, **kw}}
LINES = [
    {"event": "init", "conversation_id": CID, "init": {"model": "gemini-4-neon-medium", "tools": ["write_to_file"]}},
    step(0, "user_input", state="DONE"),
    step(1, "agent_response", state="ACTIVE", text_delta="먼저 "),
    step(1, "agent_response", state="DONE", text_delta="파일을 씀\n"),
    step(2, "tool", state="ACTIVE", tool_name="write_file", tool_info={"name": "write_file", "parameters": {"Path": "/w/a.txt"}}),
    step(2, "tool", state="ERROR", tool_name="write_file", tool_info={"error": {"type": "TOOL_ERROR", "message": "tool call denied by pre-tool hook: no"}}),
    step(3, "tool", state="ACTIVE", tool_name="run_command", tool_info={"parameters": {"CommandLine": "ls"}}),
    step(3, "tool", state="DONE", tool_name="run_command", tool_info={"parameters": {"CommandLine": "ls"}, "output": "a.txt"}),
    step(4, "agent_response", state="ACTIVE", text_delta="거부됨"),
    {"event": "result", "result": {"conversation_id": CID, "status": "SUCCESS", "response": "거부됨", "usage": {"input_tokens": 9}}},
]


class FakeProc:
    def __init__(self, lines):
        self.pid, self.returncode, self.raw = 0, 0, lines

    @property
    def stdout(self):
        async def gen():
            for line in self.raw:
                yield line

        return gen()

    async def wait(self):
        return 0


async def translated(lines):
    seen = []

    async def progress(text, tool):
        seen.append((text, tool))

    return await engine.runner.read_stream(agy_engine.Translated(FakeProc(lines)), progress), seen


async def stream_tests():
    raw = [(json.dumps(x, ensure_ascii=False) + "\n").encode() for x in LINES] + [b"jetski: a notice\n"]
    (result, junk), seen = await translated(raw)
    check("the result holds the last message, as Claude Code's does", result["result"] == "거부됨" and not result["is_error"])
    check("the conversation id is the session id", result["session_id"] == CID)
    check("text streams as it comes", ("먼저 ", None) in seen and ("먼저 파일을 씀\n", None) in seen)
    check("a tool call shows as the tool in use", ("먼저 파일을 씀\n", "write_file") in seen)
    check("a new message starts its text again", seen[-1] == ("거부됨", None))
    check("lines that are not JSON are kept as the tail", "jetski: a notice" in junk)
    proc = agy_engine.Translated(FakeProc([]))
    events = [e for line in LINES for e in proc.translate(line)]
    tool_use = [e for e in events if e["type"] == "assistant"]
    tool_result = [e for e in events if e["type"] == "user"]
    check("a tool call is an assistant tool_use block for the trace", tool_use[0]["message"]["content"][0]["name"] == "write_file")
    check("a failed tool is an error tool_result", tool_result[0]["message"]["content"][0]["is_error"] and "denied" in tool_result[0]["message"]["content"][0]["content"])
    check("a tool's output is its tool_result, for the trace", tool_result[1]["message"]["content"][0] == {"type": "tool_result", "tool_use_id": f"agy-{CID}-3", "content": "a.txt", "is_error": False})
    check("every translated line carries the session id (the web keeps it for a stopped turn)", all(e.get("session_id") == CID for e in events))
    error = {"event": "result", "result": {"conversation_id": "", "status": "ERROR", "error": "Eligibility check failed", "finished_reason": "error"}}
    (result, _), _ = await translated([(json.dumps(error) + "\n").encode()])
    check("an ERROR result is an error with agy's reason", result["is_error"] and result["errors"] == ["Eligibility check failed"] and result["result"] == "")


# --- the hook --------------------------------------------------------------------------------------------------------
REQUESTS = []


async def stub_decide(client, request, render, look=None, noted=None):
    REQUESTS.append(request)
    allow = (ROOT / "answer").read_text() == "allow" if (ROOT / "answer").exists() else False
    return {"behavior": "allow", "updatedInput": request["input"]} if allow else {"behavior": "deny", "message": "사용자가 거부함"}


approvals.decide = stub_decide


def hook_env(tools, token=None, port=None):
    env = {agy_hook.RUN_MARK: "r1", "AGY_TOOLS": tools, "PERM_CONTEXT": json.dumps({"agent": "개발자"})}
    if token:
        env.update(PERM_TOKEN_FILE=str(approvals.token_path(token)), PERM_PORT=str(port or approvals.PORT))
    return env


def run_hook(event, env):
    """The hook as agy starts it: a process with the event on stdin."""
    out = subprocess.run([sys.executable, str(store.PKG / "agy_hook.py")], input=json.dumps(event), capture_output=True, text=True, env={**os.environ, **env}, timeout=30)
    return json.loads(out.stdout)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def hook_tests():
    call = lambda name: {"toolCall": {"id": "c1", "name": name, "args": {"Path": "/w/a.txt"}}, "conversationId": CID}
    loop = asyncio.get_running_loop()
    hook = lambda event, env: loop.run_in_executor(None, run_hook, event, env)
    check("a run the dashboard did not start: agy decides as without the hook", (await hook(call("write_file"), {})) == {"decision": "ask"})
    check("a tool of the agent's list runs unasked", (await hook(call("read_file"), hook_env("Read")))["decision"] == "auto_approve")
    check("Bash on the list covers run_command", (await hook(call("run_command"), hook_env("Read,Bash")))["decision"] == "auto_approve")
    check("a run with fixed tools refuses the rest without asking", (await hook(call("write_file"), hook_env("Read")))["decision"] == "deny" and not REQUESTS)
    token = approvals.register({"channel": "C1", "thread": "1.0", "agent": "개발자", "run": "r1", "cwd": str(ROOT)})
    (ROOT / "answer").write_text("allow")
    check("approved: the tool runs", (await hook(call("write_file"), hook_env("Read", token)))["decision"] == "auto_approve")
    asked = REQUESTS[-1] if REQUESTS else {}
    check("the request carries agy's tool name, input and id, and the run's context from the token", asked.get("tool_name") == "write_file" and asked.get("input") == {"Path": "/w/a.txt"} and asked.get("tool_use_id") == "c1" and asked.get("thread") == "1.0")
    (ROOT / "answer").write_text("deny")
    denied = await hook(call("write_file"), hook_env("Read", token))
    check("denied: the tool is refused with the reason", denied == {"decision": "deny", "reason": "사용자가 거부함"})
    gone = await hook(call("write_file"), hook_env("Read", token, free_port()))
    check("no approval host: refused", gone["decision"] == "deny" and "연결하지 못함" in gone["reason"])
    approvals.release(token)
    stale = await hook(call("write_file"), {**hook_env("Read"), "PERM_TOKEN_FILE": str(ROOT / "none.token"), "PERM_PORT": str(approvals.PORT)})
    check("a token that is not a live run's: refused", stale["decision"] == "deny")


def hooks_file_tests():
    saved = agy_hook.HOOKS_FILE
    agy_hook.HOOKS_FILE = ROOT / "hooks" / "hooks.json"
    try:
        check("no hooks file: created with the dashboard's hook", agy_hook.ensure_hook() and json.loads(agy_hook.HOOKS_FILE.read_text())["agent-dashboard"] == agy_hook.hook_entry())
        agy_hook.HOOKS_FILE.write_text(json.dumps({"mine": {"PreToolUse": []}, "agent-dashboard": {"old": 1}}))
        kept = agy_hook.ensure_hook() and json.loads(agy_hook.HOOKS_FILE.read_text())
        check("the user's hooks are kept, the dashboard's own entry is replaced", kept["mine"] == {"PreToolUse": []} and kept["agent-dashboard"] == agy_hook.hook_entry())
        check("uninstall's remove_hook takes out the dashboard's entry only", agy_hook.remove_hook() and json.loads(agy_hook.HOOKS_FILE.read_text()) == {"mine": {"PreToolUse": []}} and not agy_hook.remove_hook())
        agy_hook.HOOKS_FILE.write_text("{not json")
        check("a hooks file that is not JSON is left alone and the run refused", not agy_hook.ensure_hook() and agy_hook.HOOKS_FILE.read_text() == "{not json")
    finally:
        agy_hook.HOOKS_FILE = saved
    if os.name != "nt":
        command = agy_hook.hook_entry()["PreToolUse"][0]["hooks"][0]["command"]
        event = json.dumps({"toolCall": {"id": "c1", "name": "read_file", "args": {}}})
        run = lambda cmd: subprocess.run(["sh", "-c", cmd], input=event, capture_output=True, text=True, env={**os.environ, **hook_env("Read")}, timeout=30).stdout
        check("the hook command runs the hook", json.loads(run(command)) == {"decision": "auto_approve"})
        moved = command.replace(str(store.PKG / "agy_hook.py"), str(ROOT / "gone" / "agy_hook.py"))
        check("an install moved or removed answers ask instead of blocking every tool", moved != command and json.loads(run(moved)) == {"decision": "ask"})
        broken = ROOT / "broken" / "agy_hook.py"  # an install caught half-written: the script is there but fails
        broken.parent.mkdir()
        broken.write_text("def (:\n")
        failing = command.replace(str(store.PKG / "agy_hook.py"), str(broken))
        check("a hook script that fails answers ask instead of blocking every tool", failing != command and json.loads(run(failing)) == {"decision": "ask"})


def model_tests():
    check("Gemini models run on agy, the rest on Claude Code", store.engine_of("gemini-4-neon-low") == "agy" and store.engine_of("opus") == "claude" and store.engine_of("") == "claude")
    saved, store.AGY, store.AGY_MODELS = store.AGY, None, None
    check("without agy only Claude Code's models are offered", store.models() == store.MODELS)
    silent = ROOT / "agy-silent"  # an agy that is not signed in: no models
    silent.write_text(f"#!/bin/sh\necho x >> {ROOT / 'silent.log'}\necho 'Error: Please sign in'\n")
    silent.chmod(0o755)
    store.AGY, store.AGY_ASKED = str(silent), 0.0
    first, second = store.models(), store.models()
    asked = len((ROOT / "silent.log").read_text().splitlines()) if (ROOT / "silent.log").exists() else 0
    check("no models from agy: not kept, asked again only after AGY_RETRY", first == second == store.MODELS and store.AGY_MODELS is None and asked == 1)
    store.AGY_ASKED -= store.AGY_RETRY + 1
    store.models()
    check("... and asked again after it", len((ROOT / "silent.log").read_text().splitlines()) == 2)
    store.AGY, store.AGY_MODELS, store.AGY_ASKED = saved, None, 0.0


def fake_agy_script(name, body):
    """Cross-platform fake agy executable for tests."""
    script = ROOT / f"{name}.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        launcher = ROOT / f"{name}.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = ROOT / name
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return str(launcher)


async def usage_tests():
    import datetime as dt

    at = lambda iso: dt.datetime.fromisoformat(iso).astimezone().strftime("%m/%d %H:%M %Z")
    agy_week = at("2099-12-11T05:03:16Z")
    agy_5h = at("2099-12-04T10:03:16Z")
    both_line = f"주간 사용량: 14% · 초기화 {agy_week} / 5시간 사용량: 53% · 초기화 {agy_5h}"
    sample = {
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.858379, "reset_time": "2099-12-11T05:03:16Z"},
                            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.4685, "reset_time": "2099-12-04T10:03:16Z"},
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [{"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.9965, "reset_time": "2026-12-11T05:04:54Z"}],
                    },
                ]
            },
        },
    }
    check("agy_usage_line shows Gemini weekly and 5-hour used% with reset times", engine.agy_usage_line(sample) == both_line)
    no_reset = {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": 1.0}]}]}}}
    check("agy_usage_line handles 100% remaining (0% used) without reset_time", engine.agy_usage_line(no_reset) == "주간 사용량: 0%")
    bad_5h = {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "5h", "remaining_fraction": "x"}, {"window": "weekly", "remaining_fraction": 0.5}]}]}}}
    check("agy_usage_line keeps the weekly line when the 5-hour bucket is unusable", engine.agy_usage_line(bad_5h) == "주간 사용량: 50%")
    order = {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "5h", "remaining_fraction": 0.25}, {"window": "weekly", "remaining_fraction": 0.5}]}]}}}
    check("agy_usage_line puts weekly first, then 5-hour, whatever agy's order", engine.agy_usage_line(order) == "주간 사용량: 50% / 5시간 사용량: 75%")
    epoch = {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": 0.5}, {"window": "5h", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"}]}]}}}
    check("agy_usage_line drops a reset time in the past (unused 5-hour bucket)", engine.agy_usage_line(epoch) == "주간 사용량: 50% / 5시간 사용량: 0%")
    full_used = {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": ["x", {}, {"window": "weekly", "remaining_fraction": 0.0, "reset_time": "bad"}]}]}}}
    check("agy_usage_line skips broken buckets and handles 0% remaining (100% used)", engine.agy_usage_line(full_used) == "주간 사용량: 100%")
    bad_payloads = [
        None,
        [],
        {},
        {"status": "ERROR", "error": "not signed in"},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Claude and GPT models", "buckets": [{"window": "weekly", "remaining_fraction": 0.5}]}]}}},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "5h", "remaining_fraction": 0.5}]}]}}},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": "86%"}]}]}}},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": True}]}]}}},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": -0.1}]}]}}},
        {"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": 1.5}]}]}}},
    ]
    check("agy_usage_line rejects malformed or missing Gemini weekly payloads", all(engine.agy_usage_line(p) == "" for p in bad_payloads))

    saved_agy, saved_timeout = store.AGY, engine.USAGE_TIMEOUT
    agy_log = ROOT / "agy_usage_calls.jsonl"
    agy_mode = ROOT / "agy_usage_mode"
    agy_bin = fake_agy_script(
        "fake-agy-usage",
        f"""import json, pathlib, sys, time
with open({str(agy_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
mode = pathlib.Path({str(agy_mode)!r}).read_text(encoding="utf-8")
if mode == "ok":
    print({json.dumps(json.dumps(sample))})
elif mode == "text":
    print("Error: Please sign in")
    sys.exit(1)
elif mode == "errjson":
    print(json.dumps({{"status": "ERROR", "error": "not signed in"}}))
elif mode == "empty":
    print(json.dumps({{"status": "SUCCESS", "command": {{"data": {{"groups": []}}}}}}))
elif mode == "hang":
    time.sleep(5)
""",
    )
    try:
        store.AGY = None
        check("agy_usage returns empty when agy is not configured", await engine.agy_usage() == "")
        only_claude = await engine.cmd_usage()
        check("cmd_usage keeps Claude-only output when agy is None", only_claude == "CLAUDE-REPLY mango" and "Gemini:" not in only_claude)

        store.AGY = str(ROOT / "no-such-agy")
        check("agy_usage returns empty when agy binary is missing", await engine.agy_usage() == "")
        check("cmd_usage keeps Claude-only output when agy binary is missing", await engine.cmd_usage() == "CLAUDE-REPLY mango")

        store.AGY = agy_bin
        agy_mode.write_text("ok", encoding="utf-8")
        got = await engine.agy_usage()
        called_args = json.loads(agy_log.read_text(encoding="utf-8").splitlines()[-1])
        check("agy_usage calls 'agy usage --json' and returns formatted Gemini weekly line", got == both_line and called_args == ["usage", "--json"])
        both = await engine.cmd_usage()
        check("cmd_usage combines Claude Code and Gemini when agy succeeds", both == f"Claude Code: CLAUDE-REPLY mango / Gemini: {both_line}")

        for bad_mode in ("text", "errjson", "empty"):
            agy_mode.write_text(bad_mode, encoding="utf-8")
            check(f"agy_usage returns empty on {bad_mode} response", await engine.agy_usage() == "")
            check(f"cmd_usage keeps Claude-only on agy {bad_mode} response", await engine.cmd_usage() == "CLAUDE-REPLY mango")

        agy_mode.write_text("hang", encoding="utf-8")
        engine.USAGE_TIMEOUT = 0.3
        check("agy_usage returns empty on timeout without breaking cmd_usage", await engine.agy_usage() == "" and await engine.cmd_usage() == "CLAUDE-REPLY mango")
    finally:
        store.AGY = saved_agy
        engine.USAGE_TIMEOUT = saved_timeout


# --- real agy turns --------------------------------------------------------------------------------------------------
def live_updater(client, channel, thread, ts, look):  # what web_engine sets: the turn's progress callback, the messages it sent, a heartbeat
    async def progress(text, tool, status=None):
        pass

    async def heartbeat():
        await asyncio.sleep(3600)

    return progress, [ts], heartbeat


engine.live_updater = live_updater


class FakeClient:
    def __init__(self):
        self.msgs, self.n = {}, 0

    async def chat_postMessage(self, **kw):
        self.n += 1
        self.msgs[str(self.n)] = dict(kw)
        return {"ts": str(self.n)}

    async def chat_update(self, channel, ts, text, **kw):
        self.msgs[ts].update(text=text, **kw)

    async def chat_delete(self, channel, ts):
        self.msgs.pop(ts, None)

    async def files_upload_v2(self, **kw):
        pass

    async def conversations_info(self, channel):
        return {"channel": {"name": "agy-test"}}


MODEL = "gemini-4-hydrogen-low"  # the cheapest Gemini model


def signed_in():
    try:
        out = subprocess.run([AGY_BIN, "models"], capture_output=True, text=True, timeout=60).stdout
        return MODEL in out
    except (OSError, subprocess.SubprocessError):
        return False


async def turn(c, thread, name, text, model=MODEL):
    engine.STATE["overrides"][thread] = {"model": model} if model else {}
    store.record("agy-test", thread, "사용자", text)
    await engine.agent_turn(c, "C1", thread, name, NAMES)
    return engine.STATE["threads"][thread][-1][1]


def claude_calls():
    path = ROOT / "claude_calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def turn_tests(c):
    t1 = "1700000001.000001"
    first = await turn(c, t1, "작가", "Remember the code word PELICAN. Reply with only: OK")
    key = f"{t1}|작가"
    session = engine.STATE["sessions"].get(key, "")
    check("a Gemini turn answers", "OK" in first)
    check("its agy conversation is kept as the session", len(session) == 36 and engine.STATE["engines"][key] == "agy")
    second = await turn(c, t1, "작가", "What was the code word? Reply with only the word.")
    check("the next turn goes on in the same conversation and remembers", "PELICAN" in second.upper() and engine.STATE["sessions"][key] == session)
    check("/compact is refused in a Gemini session", "지원하지 않음" in await engine.compact_session(c, "C1", t1, "작가"))
    check("/btw is refused in a Gemini session", "지원하지 않음" in await engine.btw_reply("C1", t1, "작가", "아무거나"))
    t2 = "1700000002.000001"
    await turn(c, t2, "작가", "안녕", model="")
    key = f"{t2}|작가"
    claude_session = engine.STATE["sessions"][key]
    check("a turn without a Gemini model runs on Claude Code", claude_session.startswith("s-") and engine.STATE["engines"][key] == "claude")
    switched = await turn(c, t2, "작가", "Repeat the fruit word from the earlier agent reply in this thread. Reply with only that word.")
    check("Claude to Gemini: a new agy conversation", engine.STATE["sessions"][key] != claude_session and engine.STATE["engines"][key] == "agy")
    check("... handed the whole talk", "MANGO" in switched.upper())
    await turn(c, t2, "작가", "다시 클로드", model="")
    back = claude_calls()[-1]
    check("Gemini to Claude: a new Claude session, no --resume", "--resume" not in back["args"] and engine.STATE["engines"][key] == "claude")
    check("... handed the whole talk, the Gemini answer too", switched.strip()[:20] in back["prompt"] and "[사용자] 안녕" in back["prompt"])


async def clear_tests(c):
    """/clear keeps the cursor so the old talk is not fed again; a change of CLI after it must keep it too."""
    prompts = []

    async def fake_agy(name, prompt, *args, **kwargs):
        prompts.append(prompt)
        return "GEMINI-OK", "conv-1"

    real, agy_engine.run_agy = agy_engine.run_agy, fake_agy
    try:
        t3 = "1700000009.000001"
        await turn(c, t3, "작가", "OLD-SECRET 안녕", model="")
        engine.cmd_clear(t3)
        await turn(c, t3, "작가", "NEW 질문")
        check("/clear, then a Gemini model: only the messages after the clear are handed over", prompts and "NEW 질문" in prompts[-1] and "OLD-SECRET" not in prompts[-1])
        check("... and the Gemini session is recorded", engine.STATE["sessions"][f"{t3}|작가"] == "conv-1" and engine.STATE["engines"][f"{t3}|작가"] == "agy")
    finally:
        agy_engine.run_agy = real


async def plan_tests(c):
    """/plan with a Gemini model: agy has no plan approval and --mode plan does not stop changes, so it is refused unrun."""
    started = []
    real_start, real_agy = engine.runner.start, agy_engine.run_agy

    async def no_start(cmd, cwd, env=None):
        started.append(cmd)
        raise AssertionError("agy must not run")

    async def quiet(text, tool):
        pass

    engine.runner.start = no_start
    try:
        text, session = await agy_engine.run_agy("개발자", "계획", NAMES, "conv-9", ROOT, quiet, "1700000010.000001", "C1", plan=True, model=MODEL)
        check("run_agy in plan mode: the notice, agy not started, the session kept", text == "Gemini 세션에서는 지원하지 않음: /plan" and not started and session == "conv-9")
        thread, key = "1700000011.000001", "1700000011.000001|개발자"
        engine.STATE["overrides"][thread] = {"model": MODEL}
        engine.STATE["sessions"][key], engine.STATE["engines"][key] = "s-claude1", "claude"  # a Claude session, the model just changed
        store.record("agy-test", thread, "사용자", "계획 세워 줘")
        before, posted = engine.STATE["cursors"].get(key), len(c.msgs)
        handoff = await engine.agent_turn(c, "C1", thread, "개발자", NAMES, plan=True)
        notes = [m["text"] for m in list(c.msgs.values())[posted:]]
        check("/plan on a Gemini turn: only the notice, nothing runs", handoff == [] and notes == ["Gemini 세션에서는 지원하지 않음: /plan"] and not started)
        check("... and the session, its CLI and the cursor are left as they were", engine.STATE["sessions"][key] == "s-claude1" and engine.STATE["engines"][key] == "claude" and engine.STATE["cursors"].get(key) == before)
    finally:
        engine.runner.start, agy_engine.run_agy = real_start, real_agy


async def tool_tests(c):
    work = engine.work_dir("C1", "작가")
    ask = lambda f: f"Use the write_file tool to create {work / f} with the content hi. Then reply DONE or FAILED."
    REQUESTS.clear()
    (ROOT / "answer").write_text("allow")
    await turn(c, "1700000003.000001", "작가", ask("allowed.txt"))
    check("a tool outside the list goes to the approval host", any(r["tool_name"] == "write_file" and r["agent"] == "작가" for r in REQUESTS))
    check("... approved: done", (work / "allowed.txt").exists())
    (ROOT / "answer").write_text("deny")
    await turn(c, "1700000004.000001", "작가", ask("denied.txt"))
    check("... denied: not done", not (work / "denied.txt").exists())
    port, approvals.PORT = approvals.PORT, free_port()
    await turn(c, "1700000005.000001", "작가", ask("nohost.txt"))
    approvals.PORT = port
    check("... no approval host: not done", not (work / "nohost.txt").exists())
    REQUESTS.clear()
    dev = engine.work_dir("C1", "개발자")
    await turn(c, "1700000006.000001", "개발자", f"Use the write_file tool to create {dev / 'listed.txt'} with the content hi. Then reply DONE.")
    check("a tool on the agent's list runs without asking", (dev / "listed.txt").exists() and not REQUESTS)

    async def quiet(text, tool):
        pass

    engine.STATE["overrides"]["1700000007.000001"] = {"model": MODEL}
    await engine.run_claude("개발자", f"Use the write_file tool to create {dev / 'fixed.txt'} with hi. Reply DONE.", NAMES, None, dev, quiet, "1700000007.000001", "C1", tools="Read")
    check("a run with fixed tools refuses the others without asking", not (dev / "fixed.txt").exists() and not REQUESTS)


async def error_tests(c):
    engine.STATE["overrides"]["1700000008.000001"] = {"model": "gemini-no-such-model"}

    async def quiet(text, tool):
        pass

    text, _ = await engine.run_claude("작가", "hi", NAMES, None, ROOT / "work", quiet, "1700000008.000001", "C1")
    check("a run agy refuses ends as an error with agy's reason", text.startswith(("(오류로 끝남", "(실행 오류")) and len(text) > 12)
    print("   error text:", text[:160], flush=True)


async def main():
    await stream_tests()
    hooks_file_tests()
    model_tests()
    await usage_tests()
    await approvals.serve(FakeClient(), lambda text: [text])
    await hook_tests()
    await clear_tests(FakeClient())
    await plan_tests(FakeClient())
    if not Path(AGY_BIN).exists() or not signed_in():
        print("SKIP real agy runs: agy is not installed or not signed in", flush=True)
        return
    live_usage = await engine.agy_usage()
    check("real agy usage reports Gemini weekly and 5-hour quota", live_usage.startswith("주간 사용량:") and "5시간 사용량:" in live_usage)
    before = (agy_hook.read_hooks() or {}).get(agy_hook.HOOK_NAME)  # only the dashboard's entry is put back: the other hooks are not this test's
    try:
        c = FakeClient()
        await turn_tests(c)
        await tool_tests(c)
        await error_tests(c)
    finally:
        hooks = agy_hook.read_hooks()
        if before is None:
            agy_hook.remove_hook()
        elif hooks is not None:
            agy_hook.write_hooks({**hooks, agy_hook.HOOK_NAME: before})


asyncio.run(main())
print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}", flush=True)
sys.exit(1 if FAILED else 0)
