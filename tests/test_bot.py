"""Exercise bot.py with a fake Slack client and a fake claude binary.

Run: python3 tests/test_bot.py   (needs no Slack, no Claude, no extra packages)
"""

import asyncio
import atexit
import json
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path

SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
ROOT = Path(__file__).resolve().parent / "run" / f"bot-{os.getpid()}"  # per-run folder: runs side by side never delete each other's files
shutil.rmtree(ROOT, ignore_errors=True)
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
(ROOT / "agents").mkdir(parents=True)
for d in ("proj", "default", "share"):
    (ROOT / d).mkdir()
NAMES = ["연구원", "리뷰어", "정리", "개발자"]
for n in NAMES:
    (ROOT / "agents" / f"{n}.md").write_text(f"임무: {n} 역할 본문\n둘째 줄", encoding="utf-8")

fake = ROOT / "claude"
fake.write_text(
    """#!/usr/bin/env python3
import json, sys, os, pathlib, uuid, re, time
args = sys.argv[1:]
prompt = sys.stdin.read()
fd = pathlib.Path(os.environ["FAKE_DIR"])
def log(extra):
    with open(fd / "calls.jsonl", "a") as f:
        f.write(json.dumps({"cwd": os.getcwd(), "args": args, "prompt": prompt, **extra}) + "\\n")
if "--system-prompt" in args and "<conversation>" in args[args.index("--system-prompt") + 1]:  # the topic's memory and instructions after a chain
    with open(fd / "learn_calls.jsonl", "a") as f:
        f.write(json.dumps({"prompt": prompt}) + "\\n")
    print(json.dumps({"type": "result", "result": "", "structured_output": {"memories": [{"action": "add", "slug": "slack-fact", "text": "슬랙에서 배운 것"}], "change_instructions": True, "instructions": "슬랙 주제 지시"}}))
    sys.exit(0)
if "--json-schema" in args:  # router call
    schema = json.loads(args[args.index("--json-schema") + 1])
    names = schema["properties"]["agents"]["items"]["enum"]
    msg = prompt.split("메시지:\\n", 1)[1]
    log({"role": "router", "names": names})
    if "ROUTEFAIL" in msg:
        print("garbage"); sys.exit(1)
    pick = []
    if "코드" in msg: pick = ["개발자"]
    if "검토" in msg: pick = ["리뷰어"]
    if "둘다" in msg: pick = names[:2]
    if "유령" in msg: pick = ["없는놈"]
    print(json.dumps({"result": "", "structured_output": {"agents": pick}}))
    sys.exit(0)
if prompt == "/usage":  # answered by the CLI itself: no system prompt, no session
    mode = (fd / "usage_mode").read_text() if (fd / "usage_mode").exists() else "two"
    log({"role": "usage"})
    row = lambda kind, pct, when, model=None, group="weekly": {"kind": kind, "group": group, "percent": pct, "resets_at": when, "scope": {"model": {"display_name": model}} if model else None, "severity": "normal"}
    rows = [row("weekly_all", 16, "2026-11-28T06:00:00.332724+00:00"), row("weekly_scoped", 31, "2026-11-28T06:00:00.332847+00:00", "Fable")]
    words = "You are currently using your subscription\\n\\nCurrent week (all models): 16% used · resets Nov 28\\nCurrent week (Fable): 31% used · resets Nov 28\\n\\nLast 24h · 558 requests"
    if mode == "fail":
        print("Not logged in", flush=True); sys.exit(1)
    if mode == "hang":
        time.sleep(5)
    if mode == "session":
        rows = [row("session", 40.4, "2026-11-25T03:00:00+00:00", group="session"), *rows, row("odd", 5, None, group="odd"), {"kind": "broken"}, "x"]
    if mode != "noreport":
        print(json.dumps({"type": "assistant", "message": {"content": []}, "usage_report": {"rate_limits": {"limits": rows}}}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "result": words, "total_cost_usd": 0}), flush=True)
    sys.exit(0)
sid = args[args.index("--resume") + 1] if "--resume" in args else "s-" + uuid.uuid4().hex[:6]
store = fd / (sid + ".n")
n = int(store.read_text()) + 1 if store.exists() else 1
store.write_text(str(n))
sysp = args[args.index("--append-system-prompt") + 1]
role = re.search("'(.+?)' 역할", sysp).group(1)
log({"sid": sid, "role": role})
def emit(o):
    print(json.dumps(o), flush=True)
def approve(requests):
    # Call the --permission-prompt-tool for each (tool_name, input) at the same time. Returns the decisions.
    import subprocess
    cfg = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["perm"]
    tool = args[args.index("--permission-prompt-tool") + 1]
    assert tool == "mcp__perm__approve", tool
    p = subprocess.Popen([cfg["command"], *cfg["args"]], env={**os.environ, **cfg["env"]}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    def rpc(mid, method, params):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params}) + "\\n"); p.stdin.flush()
    rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    assert json.loads(p.stdout.readline())["result"]["serverInfo"]["name"] == "perm"
    rpc(2, "tools/list", {})
    assert json.loads(p.stdout.readline())["result"]["tools"][0]["name"] == "approve"
    for i, (name, inp) in enumerate(requests):
        rpc(10 + i, "tools/call", {"name": "approve", "arguments": {"tool_name": name, "input": inp, "tool_use_id": f"toolu_{sid}_{n}_{i}"}})
    got = {}
    for _ in requests:
        msg = json.loads(p.stdout.readline())
        assert list(msg["result"]) == ["content"], msg  # structuredContent would be rejected by the CLI
        got[msg["id"] - 10] = json.loads(msg["result"]["content"][0]["text"])
    p.stdin.close()
    return [got[i] for i in range(len(requests))]
def question(text, labels, multi=False, header=None):
    q = {"question": text, "options": [{"label": x, "description": x + " 설명"} for x in labels], "multiSelect": multi}
    return {**q, "header": header} if header else q
if "BOOM" in prompt:
    print("some crash text", flush=True); sys.exit(1)
text = f"{role} turn{n}"
emit({"type": "stream_event", "event": {"type": "message_start"}})
emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "초안 "}}})
emit({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "Read"}}})
if "VERYSLOW" in prompt:
    time.sleep(20)
elif "SLOW" in prompt:
    time.sleep(0.6)
if "MAKEFILE" in prompt:
    for d in (os.getcwd(), os.environ["SHARE_DIR"]):
        (pathlib.Path(d) / "deck.pptx").write_text("x")
    text += f"\\nUPLOAD: {os.getcwd()}/deck.pptx\\nUPLOAD: {os.environ['SHARE_DIR']}/deck.pptx\\nUPLOAD: /etc/passwd"
if "CHAIN" in prompt and role == "연구원" and n == 1:
    text += "\\nHANDOFF: 리뷰어"
flag = fd / (sid + ".ping")
if "PING" in prompt:
    flag.write_text("1")
if flag.exists() and role in ("연구원", "리뷰어"):
    text += "\\nHANDOFF: " + ("리뷰어" if role == "연구원" else "연구원")
if "LEADLIMIT" in prompt and role == "기획자":
    text += "\\nHANDOFF: 개발자"
if "FANOUT" in prompt and role == "연구원" and n == 1:
    text += "\\nHANDOFF: @리뷰어, 개발자, 없는놈, 연구원"
if "SPLIT" in prompt and role == "기획자" and n == 1:
    text += "\\nHANDOFF: 연구원#1, 연구원#2, 연구원#10, 없는놈#1, 개발자"
if "LONG" in prompt:
    for i in range(60):
        emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "가" * 100}}})
    text = "\\n".join("줄 %d " % i + "가" * 40 for i in range(200))
if "NEEDUSER" in prompt:
    text += "\\nASK: 색을 정해 주세요\\nASK: 크기는?"
if "NUMBERED" in prompt and role == "연구원":
    text += "\\nHANDOFF: 기획자#1"
if "MEDIUM" in prompt:
    text = "가" * 1200
if prompt.startswith("/compact"):
    text = ""
if "BTW" in prompt:
    text = f"{role} 곁가지 답 fork={'--fork-session' in args}\\nHANDOFF: 리뷰어\\nASK: 이것도 정할까?"
    sid = "f-" + uuid.uuid4().hex[:6] if "--fork-session" in args else sid
show = lambda d: d["behavior"] + ":" + json.dumps(d.get("updatedInput", {}).get("answers") or d.get("message") or "", ensure_ascii=False)
if "ASKONE" in prompt:
    text = "답 " + show(approve([("AskUserQuestion", {"questions": [question("어느 색?", ["빨강", "파랑"], header="색")]})])[0])
if "ASKMULTI" in prompt:
    qs = [question("어느 색?", ["빨강", "파랑"], header="색"), question("어떤 과일?", ["사과", "배", "감"], multi=True)]
    text = "답 " + show(approve([("AskUserQuestion", {"questions": qs})])[0])
if "ASKPAR" in prompt:
    both = approve([("AskUserQuestion", {"questions": [question("첫째?", ["가", "나"])]}), ("AskUserQuestion", {"questions": [question("둘째?", ["다", "라"])]})])
    text = "답 " + " / ".join(show(d) for d in both)
if "NEEDBASH" in prompt:
    text = "Monitor " + show(approve([("mcp__perm__approve", {"command": "rm -rf x"})])[0])
if "PLANIT" in prompt:
    mode = args[args.index("--permission-mode") + 1] if "--permission-mode" in args else "none"
    plan = approve([("ExitPlanMode", {"plan": "# 계획\\n\\n1. **첫 단계**\\n2. 둘째 단계", "planFilePath": "/x/plan.md"})])[0]
    after = approve([("Bash", {"command": "touch x"})])[0]
    text = f"mode={mode} 계획 {show(plan)} 이후Bash {after['behavior']}"
if "PLANWIDE" in prompt:
    approve([("ExitPlanMode", {"plan": "넓은 계획"})])
    wide = approve([("mcp__perm__approve", {"command": "tail -f x"}), ("Write", {"file_path": "/etc/x", "content": ""}), ("Write", {"file_path": "note.txt", "content": ""}), ("WebFetch", {"url": "https://ex.com"})])
    text = "이후 " + " ".join(d["behavior"] for d in wide)
if "MIDHAND" in prompt and role == "연구원" and n == 1:  # a handoff line with more words after it: away from the end
    text += "\\nHANDOFF: 리뷰어\\n덧붙인 말"
if prompt.startswith(("(하네스 확인)", "(harness check)")) and (fd / "confirmfail").exists():
    sys.exit(1)
if prompt.startswith(("(하네스 확인)", "(harness check)")):  # the harness asks about it
    text = "의도한 넘김임.\\nHANDOFF: 리뷰어"
if "MAXTURN" in prompt:
    emit({"type": "result", "subtype": "error_max_turns", "is_error": True, "session_id": sid, "errors": ["Reached maximum number of turns (1)"]})
    sys.exit(0)
emit({"type": "result", "result": text, "session_id": sid, "is_error": False, "total_cost_usd": 0.01 * n})  # reported by the real CLI, never shown
"""
)
fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
# Windows runs no shebang script, and a .cmd shim breaks arguments with line breaks (the system prompt): python runs it.
CLAUDE_BIN = [sys.executable, str(fake)] if os.name == "nt" or os.environ.get("TEST_CLAUDE_AS_LIST") else str(fake)  # the switch: try the Windows way anywhere
os.environ["FAKE_DIR"] = str(ROOT)
os.environ["SHARE_DIR"] = str(ROOT / "share")

(ROOT / "yaml.py").write_text("import json\nsafe_load = json.loads\n")  # stand-in for PyYAML
agent = lambda tools, **kw: {"emoji": ":x:", "tools": tools, **kw}
(ROOT / "config.yaml").write_text(
    json.dumps(
        {
            "allowed_users": ["UME"],
            "language": "ko",
            "lead": "기획자",
            "log_dir": str(ROOT / "logs"),
            "work_dir": str(ROOT / "work"),
            "default_cwd": str(ROOT / "default"),
            "upload_dirs": [str(ROOT / "share")],
            "stream_interval_sec": 0,
            "claude_bin": CLAUDE_BIN,
            "agents": {
                "연구원": agent("Read,WebSearch"),
                "리뷰어": agent("Read"),
                "정리": agent("Read", final=True),
                "개발자": agent("Read,Edit,Bash"),
            },
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)

os.environ["AGENT_DASHBOARD_HOME"] = str(ROOT)  # the data folder: config.yaml, state, logs and roles of this run
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(ROOT))  # the PyYAML stand-in
from agent_dashboard import engine  # noqa: E402
from agent_dashboard import memory  # noqa: E402
from agent_dashboard import slack_format  # noqa: E402
from agent_dashboard.slack import bot  # noqa: E402

engine.store.AGY = None  # keep host agy out of Claude-only /usage assertions


class FakeClient:
    def __init__(self):
        self.msgs, self.order, self.history, self.deleted = {}, [], {}, []
        self.uploads, self.views, self.n = [], [], 0
        self.ephemeral = []
        self.update_sizes, self.fail_update = [], False
        self.fail_views = self.fail_post = False

    async def chat_postMessage(self, **kw):
        if self.fail_post:
            raise RuntimeError("not_in_channel")
        self.n += 1
        ts = f"9000.{self.n:04d}"
        self.msgs[ts] = dict(kw)
        self.history[ts] = [kw["text"]]
        self.order.append(ts)
        return {"ts": ts}

    async def chat_update(self, channel, ts, text, **kw):
        self.update_sizes.append(len(text.encode()))
        if len(text.encode()) > 4000 or self.fail_update:
            raise RuntimeError("msg_too_long")
        self.msgs[ts].update(text=text, **kw)
        self.history[ts].append(text)

    async def chat_delete(self, channel, ts):
        self.deleted.append(ts)
        self.order.remove(ts)

    async def files_upload_v2(self, **kw):
        self.uploads.append(kw)

    async def chat_postEphemeral(self, **kw):
        self.ephemeral.append(kw)

    async def views_open(self, **kw):
        if self.fail_views:
            raise RuntimeError("invalid_blocks")
        self.views.append(kw)

    async def conversations_info(self, channel):
        return {"channel": {"name": "topic-ai"}}

    @property
    def posts(self):
        return [self.msgs[t] for t in self.order]

    def since(self, n):
        return [self.msgs[t] for t in self.order[n:]]


def calls(role=None):
    p = ROOT / "calls.jsonl"
    rows = [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []
    return [r for r in rows if role is None or r["role"] == role]


def agents_only():
    return [r for r in calls() if r["role"] not in ("router", "usage")]


async def send(client, text, ts, thread=None, user="UME", channel="C1", **extra):
    ev = {"user": user, "text": text, "channel": channel, "ts": ts, **extra}
    if thread:
        ev["thread_ts"] = thread
    await bot.handle(ev, client)


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        check.failed = True


check.failed = False
speakers = lambda msgs: [x["username"] for x in msgs if "username" in x]


def view_state(agents, cwd="", channel="C3"):
    values = {"agents": {"v": {"selected_options": [{"value": a} for a in agents]}}, "cwd": {"v": {"value": cwd or None}}}
    values["edit"] = {"edit_agent": {"selected_option": None}}
    return {"private_metadata": channel, "state": {"values": values}}


async def basics(c):
    check("unassigned channel has every agent", bot.members_of("C1") == list(bot.AGENTS))
    await send(c, "@리뷰어 안녕", "100.1", channel="C0")
    check("unassigned channel answers without setup", speakers(c.since(0)) == ["리뷰어"])
    (ROOT / "calls.jsonl").unlink()
    bot.STATE["channels"]["C0"] = []
    check("empty selection also means every agent", bot.members_of("C0") == list(bot.AGENTS))
    await send(c, "/assign 연구원 없는놈", "100.2")
    check("unknown agent rejected", "알 수 없는" in c.posts[-1]["text"] and "C1" not in bot.STATE["channels"])
    await send(c, "/assign 연구원 리뷰어 정리 개발자", "100.3")
    check("assign stored", bot.STATE["channels"]["C1"] == ["연구원", "리뷰어", "정리", "개발자"])
    await send(c, "남이 보낸 명령", "100.4", user="UOTHER")
    await send(c, "봇 메시지", "100.5", bot_id="B1")
    check("other users and bots ignored", not calls())
    check("default limit is 10 steps", bot.MAX_ROUNDS == 10)

    n = len(c.order)
    await send(c, "@연구원 RAG 평가 방법 알려줘", "200.0")
    p, last = c.since(n), agents_only()[-1]
    check("mention answers in thread, router skipped", speakers(p) == ["연구원"] and p[0]["thread_ts"] == "200.0" and not calls("router"))
    check("final text replaces the live message", p[0]["text"] == "연구원 turn1")
    check("prompt carries speaker label", last["prompt"] == "[사용자] @연구원 RAG 평가 방법 알려줘")
    sysp = last["args"][last["args"].index("--append-system-prompt") + 1]
    check("role file and handoff rule in system prompt", "임무: 연구원 역할 본문" in sysp and "HANDOFF: 이름" in sysp)
    check("stream flags passed", all(f in last["args"] for f in ["stream-json", "--verbose", "--include-partial-messages"]))
    check("default cwd from config", last["cwd"] == str(ROOT / "default"))
    told = json.loads(last["args"][last["args"].index("--settings") + 1])["autoMemoryDirectory"]
    check("a Slack channel's memory is kept by its log folder (the channel's name), not its id", told == str(ROOT / "memory" / "topic-ai"))
    for _ in range(100):
        if memory.instructions("topic-ai"):
            break
        await asyncio.sleep(0.05)
    check("a Slack chain updates the memory and instructions of its log folder", (ROOT / "memory" / "topic-ai" / "slack-fact.md").is_file() and memory.instructions("topic-ai") == "슬랙 주제 지시" and not (ROOT / "memory" / "C1").exists())
    hist = c.history[c.order[n]]
    check("streamed progress then final", hist[0] == "_작업 중..._" and any("초안" in h for h in hist) and any("Read 사용 중" in h for h in hist))
    check("single answer shows no status message", len(p) == 1)

    await send(c, "@리뷰어 방금 답 어때?", "200.1", thread="200.0")
    check("named agent sees earlier thread messages", "[연구원] 연구원 turn1" in agents_only()[-1]["prompt"])
    await send(c, "@연구원 이어서", "200.2", thread="200.0")
    last = agents_only()[-1]
    check("session resumed, own reply excluded", "--resume" in last["args"] and "[연구원]" not in last["prompt"] and "[리뷰어] 리뷰어 turn1" in last["prompt"])
    await send(c, "@연구원 BOOM", "250.0")
    check("claude failure is reported with its output", "실행 오류" in c.posts[-1]["text"] and "some crash text" in c.posts[-1]["text"])


async def routing(c):
    n, k = len(c.order), len(calls("router"))
    await send(c, "이 코드 버그 고쳐줘", "300.0")
    r = calls("router")[-1]
    check("router called for unaddressed message", len(calls("router")) == k + 1 and r["names"] == ["연구원", "리뷰어", "정리", "개발자"])
    check("router sees role summaries (first line only) and the message", "- 개발자: 임무: 개발자 역할 본문" in r["prompt"] and "둘째 줄" not in r["prompt"] and r["prompt"].endswith("이 코드 버그 고쳐줘"))
    check("router model and schema passed", "--json-schema" in r["args"] and r["args"][r["args"].index("--model") + 1] == "haiku")
    check("routed to the picked agent", speakers(c.since(n)) == ["개발자"])
    check("routing note removed afterwards", len(c.deleted) >= 1 and not any("선택 중" in x["text"] for x in c.posts))
    check("agent gets the original message unchanged", agents_only()[-1]["prompt"] == "[사용자] 이 코드 버그 고쳐줘")

    n = len(c.order)
    await send(c, "그건 왜 그래?", "300.1", thread="300.0")
    check("empty pick falls back to last speaker", speakers(c.since(n)) == ["개발자"] and "직전 발언자: 개발자" in calls("router")[-1]["prompt"])
    n = len(c.order)
    await send(c, "새 주제", "310.0")
    check("empty pick in new thread falls back to first member", speakers(c.since(n)) == ["연구원"])
    n = len(c.order)
    await send(c, "ROUTEFAIL 뭔가", "320.0")
    check("router crash falls back, turn still runs", speakers(c.since(n)) == ["연구원"])
    n = len(c.order)
    await send(c, "유령 불러줘", "330.0")
    check("unknown name from router ignored", speakers(c.since(n)) == ["연구원"])
    n = len(c.order)
    t0 = time.monotonic()
    await send(c, "둘다 SLOW 의견", "340.0")
    check("router may pick several, they run in parallel", sorted(speakers(c.since(n))) == ["리뷰어", "연구원"] and time.monotonic() - t0 < 1.2)

    k = len(calls("router"))
    await send(c, "/assign 연구원", "350.0", channel="C5")
    await send(c, "혼자 있는 채널", "350.1", channel="C5")
    check("single-agent channel skips the router", len(calls("router")) == k and c.posts[-1]["username"] == "연구원")


async def handoffs(c):
    n = len(c.order)
    await send(c, "@연구원 CHAIN 조사 후 검토", "400.0")
    new = c.since(n)
    check("handoff runs the next agent", speakers(new) == ["연구원", "리뷰어"])
    check("handoff note shown, directive removed", "→ 리뷰어에게 넘김" in new[0]["text"] and "HANDOFF" not in new[0]["text"])
    check("next agent reads the handing-off message", "[연구원] 연구원 turn1" in agents_only()[-1]["prompt"])
    status = [x for x in new if "username" not in x]
    check("status message appears from step 2 and closes", len(status) == 1 and status[0]["text"] == "협업 종료 (2단계)." and status[0]["blocks"] == [])
    check("the recorder is never called by itself", "정리" not in speakers(new))

    n, made = len(c.order), len(agents_only())
    await send(c, "@연구원 MIDHAND 넘김 뒤 말", "405.0")
    new, asked = c.since(n), [r for r in agents_only()[made:] if r["prompt"].startswith("(하네스 확인)")]
    check("Slack: a handoff line away from the end is asked about once, in the agent's session with Read only", len(asked) == 1 and "--resume" in asked[0]["args"] and asked[0]["args"][asked[0]["args"].index("--tools") + 1] == "Read" and "HANDOFF: 리뷰어" in asked[0]["prompt"])
    check("Slack: the answer's end decides; the reply keeps its words, the answer noted, the status shown meanwhile", speakers(new) == ["연구원", "리뷰어"] and "덧붙인 말" in new[0]["text"] and "제어 줄 확인: 의도한 넘김임." in new[0]["text"] and "HANDOFF" not in new[0]["text"] and any("제어 줄 확인 중" in x for x in c.history[c.order[n]]))

    (ROOT / "confirmfail").write_text("")
    n = len(c.order)
    await send(c, "@연구원 MIDHAND 확인 실패", "407.0")
    new = c.since(n)
    (ROOT / "confirmfail").unlink()
    check("Slack: a failed confirmation: only the reply's own end counts (nothing here), the turn ends normally", speakers(new) == ["연구원"] and "제어 줄 확인 실패" in new[0]["text"])

    n = len(c.order)
    await send(c, "@연구원 PING 토론", "410.0")
    new = c.since(n)
    sp = speakers(new)
    check("ping-pong stops at the step limit", sp[:10] == ["연구원", "리뷰어"] * 5)
    check("no recorder follows a long exchange", "정리" not in sp and len(sp) == 10)
    check("limit notice shown", any("최대 단계(10)" in x["text"] for x in new))

    n = len(c.order)
    await send(c, "@연구원 FANOUT 나눠서", "420.0")
    sp = speakers(c.since(n))
    check("fan-out: several targets, unknown and self ignored", sp[0] == "연구원" and sorted(sp[1:]) == ["개발자", "리뷰어"] and len(sp) == 3)

    n = len(c.order)
    task = asyncio.create_task(send(c, "@연구원 PING SLOW 긴 토론", "430.0"))
    await asyncio.sleep(1.0)
    bot.STOPPED.add("430.0")
    await task
    new = c.since(n)
    check("stop ends the chain early", 1 <= len(speakers(new)) < 6 and any(x["text"] == "중단됨." for x in new))
    btn = bot.stop_blocks("430.0", 3)[0]
    check("stop button carries thread and progress", btn["accessory"]["value"] == "430.0" and "3/10" in btn["text"]["text"])
    n = len(c.order)
    await send(c, "/stop", "430.1", thread="430.0")
    await send(c, "@연구원 다시", "430.2", thread="430.0")
    check("thread usable again after stop", speakers(c.since(n))[:1] == ["연구원"])


async def long_answers(c):
    n, k, d = len(c.order), len(c.update_sizes), len(c.deleted)
    await send(c, "@연구원 LONG 길게", "500.0")
    new = c.since(n)
    live = [c.history[ts][-1] for ts in c.deleted[d:]]
    check("streaming rolled over into several live messages", len(live) > 1)
    check("first live message kept the start of the answer", len(live[0]) == bot.LIVE_CHUNK and "작성 중" not in live[0])
    check("live messages together hold the whole stream", sum(x.count("가") for x in live) == 6000 and live[0].startswith("초안"))
    check("long Korean answer posted as several messages", len(new) > 1 and speakers(new) == ["연구원"] * len(new))
    check("no line lost across messages", sum(x["text"].count("줄 ") for x in new) == 200)
    check("no update ever exceeded the Slack limit", max(c.update_sizes[k:]) <= 4000)
    check("streaming kept updating during a long answer", len(c.update_sizes[k:]) >= 30)
    check("working note replaced, none left", not any("작업 중" in x["text"] or "작성 중" in x["text"] for x in new))
    n = len(c.order)
    await send(c, "@연구원 MEDIUM 중간", "510.0")
    new = c.since(n)
    check("3600-byte answer avoids update and is posted whole", len(new) == 1 and new[0]["text"] == "가" * 1200)
    c.fail_update = True
    n = len(c.order)
    await send(c, "@연구원 짧게", "520.0")
    c.fail_update = False
    new = c.since(n)
    check("update failure falls back to a fresh post", len(new) == 1 and new[0]["text"].startswith("연구원 turn") and new[0]["username"] == "연구원")


async def folders(c):
    await send(c, "/assign 개발자 리뷰어", "600.0", channel="C2")
    await send(c, "/cwd /no/such/dir", "600.1", channel="C2")
    check("missing cwd rejected", "폴더가 없음" in c.posts[-1]["text"] and "C2" not in bot.STATE["cwd"])
    await send(c, f"/cwd {ROOT / 'proj'}", "600.2", channel="C2")
    await send(c, "@개발자 MAKEFILE 만들어줘", "700.0", channel="C2")
    check("agent runs in channel work folder", agents_only()[-1]["cwd"] == str(ROOT / "proj"))
    up = [u["file"] for u in c.uploads]
    check("uploads allowed from work folder and upload_dirs", up == [str(ROOT / "proj" / "deck.pptx"), str(ROOT / "share" / "deck.pptx")])
    check("file outside allowed folders refused", any("업로드 거부" in x["text"] and "/etc/passwd" in x["text"] for x in c.posts))
    reply = next(x for x in c.posts if x.get("thread_ts") == "700.0" and x.get("username") == "개발자")
    check("UPLOAD lines stripped from message", reply["text"] == "개발자 turn1")
    await send(c, "/cwd reset", "700.1", channel="C2")
    await send(c, "/cwd", "700.2", channel="C2")
    check("cwd reset falls back to default", "C2" not in bot.STATE["cwd"] and str(ROOT / "default") in c.posts[-1]["text"])
    await send(c, "/help", "700.3", channel="C2")
    check("/help shows the usage", "사용법" in c.posts[-1]["text"])
    n = len(c.posts)
    await send(c, "!cwd", "700.4", channel="C2")
    check("a leading '!' is no command any more", not any("사용법" in x["text"] or str(ROOT / "default") in x["text"] for x in c.posts[n:]))


async def gui(c):
    check("non-allowed user cannot open settings", await bot.open_settings(c, "UOTHER", "C1", "T") == "권한이 없음." and not c.views)
    c.fail_views = True
    check("view error is reported, not raised", "설정 창을 열지 못함" in await bot.open_settings(c, "UME", "C1", "T"))
    c.fail_views = False
    check("settings opens", await bot.open_settings(c, "UME", "C1", "T") is None and c.views[-1]["trigger_id"] == "T")
    view = c.views[-1]["view"]
    picker = next(b for b in view["blocks"] if b.get("block_id") == "edit")["accessory"]
    check("edit picker lists agents plus new", [o["value"] for o in picker["options"]] == NAMES + [bot.NEW] and picker["action_id"] == "edit_agent")
    blocks = {b["block_id"]: b["element"] for b in view["blocks"] if "element" in b}
    blocks = {k: v for k, v in blocks.items() if k in ("agents", "cwd")}
    check("modal has agents and folder inputs", list(blocks) == ["agents", "cwd"] and view["callback_id"] == "agents_settings" and view["private_metadata"] == "C1")
    check("current agents preselected", [o["value"] for o in blocks["agents"]["initial_options"]] == ["연구원", "리뷰어", "정리", "개발자"])
    fresh = {b["block_id"]: b["element"] for b in bot.settings_view("CNEW")["blocks"] if "element" in b}
    check("empty channel has no initial keys", "initial_options" not in fresh["agents"] and "initial_value" not in fresh["cwd"])
    check("submit by other user rejected", await bot.submit_settings(c, "UOTHER", view_state(["연구원"])) and "C3" not in bot.STATE["channels"])
    check("bad folder -> field error", await bot.submit_settings(c, "UME", view_state(["연구원"], cwd="/no/such")) == {"cwd": "폴더가 없음."})
    n = len(c.order)
    ok = await bot.submit_settings(c, "UME", view_state(["개발자", "리뷰어"], cwd=str(ROOT / "proj")))
    saved = bot.STATE["channels"]["C3"] == ["개발자", "리뷰어"] and bot.STATE["cwd"]["C3"] == str(ROOT / "proj")
    check("settings saved with one summary message", ok is None and saved and len(c.since(n)) == 1 and "설정 저장" in c.posts[-1]["text"])
    await bot.submit_settings(c, "UME", view_state(["개발자"]))
    check("empty folder clears the channel folder", "C3" not in bot.STATE["cwd"])
    c.fail_post = True
    err = await bot.submit_settings(c, "UME", view_state(["연구원"], channel="C9"))
    check("post failure shown in the modal", "글을 쓸 수 없음" in err["agents"] and "not_in_channel" in err["agents"])
    c.fail_post = False


def agent_state(name, tools, prompt=None, flags=(), emoji=":x:", new_name=None, model=None):
    values = {
        "emoji": {"v": {"value": emoji}},
        "tools": {"v": {"selected_options": [{"value": t} for t in tools]}},
        "flags": {"v": {"selected_options": [{"value": f} for f in flags]}},
    }
    if prompt is not None:
        values["prompt"] = {"v": {"value": prompt}}
    if new_name is not None:
        values["name"] = {"v": {"value": new_name}}
    if model is not None:
        values["model"] = {"v": {"selected_option": {"value": model}}}
    return {"private_metadata": json.dumps({"name": name, "channel": "C1"}), "state": {"values": values}}


async def editing(c):
    check("agents seeded from config when no agents.json", list(bot.AGENTS) == NAMES and not (ROOT / "agents.json").exists())
    v = bot.agent_view("리뷰어", "C1")
    b = {x["block_id"]: x["element"] for x in v["blocks"] if "element" in x}
    check("edit view prefilled", b["prompt"]["initial_value"].startswith("임무: 리뷰어") and [o["value"] for o in b["tools"]["initial_options"]] == ["Read"] and "name" not in b)
    check("edit view offers delete, title fits", [o["value"] for o in b["flags"]["options"]] == ["final", "delete"] and len(v["title"]["text"]) <= 24)
    nv = {x["block_id"]: x["element"] for x in bot.agent_view(bot.NEW, "C1")["blocks"] if "element" in x}
    check("new view asks a name, no delete, default tools", "name" in nv and [o["value"] for o in nv["flags"]["options"]] == ["final"] and len(nv["tools"]["initial_options"]) == 3)
    check("final flag preselected for closer", "initial_options" in {x["block_id"]: x["element"] for x in bot.agent_view("정리", "C1")["blocks"] if "element" in x}["flags"])

    check("edit by other user rejected", await bot.submit_agent(c, "UOTHER", agent_state("리뷰어", ["Read"], "x")))
    bot.AGENTS["리뷰어"]["tools"] = "Read,Bash(git diff *)"
    ok = await bot.submit_agent(c, "UME", agent_state("리뷰어", ["Read", "Grep"], "임무: 새 리뷰 기준\n둘째", emoji=":eyes:"))
    saved = json.loads((ROOT / "agents.json").read_text(encoding="utf-8"))
    check("edit saved to agents.json, custom tool rule kept", ok is None and saved["리뷰어"]["tools"] == "Read,Grep,Bash(git diff *)" and saved["리뷰어"]["emoji"] == ":eyes:")
    check("role file rewritten", (ROOT / "agents" / "리뷰어.md").read_text(encoding="utf-8") == "임무: 새 리뷰 기준\n둘째\n")
    check("confirmation sent to the user only", "저장함" in c.ephemeral[-1]["text"] and c.ephemeral[-1]["user"] == "UME")
    await send(c, "@리뷰어 새 기준 적용?", "900.0")
    sysp = agents_only()[-1]["args"]
    check("next turn uses the edited role and tools", "임무: 새 리뷰 기준" in sysp[sysp.index("--append-system-prompt") + 1] and sysp[sysp.index("--allowedTools") + 1] == "Read,Grep,Bash(git diff *)")
    check("edited icon used", c.posts[-1]["icon_emoji"] == ":eyes:")

    mv = lambda name: {x["block_id"]: x["element"] for x in bot.agent_view(name, "C1")["blocks"] if "element" in x}["model"]
    check("model picker defaults to the default model", [o["value"] for o in mv("리뷰어")["options"]] == [bot.DEFAULT_MODEL, "opus", "sonnet", "haiku"] and mv("리뷰어")["initial_option"]["value"] == bot.DEFAULT_MODEL)
    await bot.submit_agent(c, "UME", agent_state("리뷰어", ["Read"], "임무: 새 리뷰 기준", model="sonnet"))
    await send(c, "@리뷰어 모델 확인", "905.0")
    args = agents_only()[-1]["args"]
    check("chosen model saved and passed to claude", bot.AGENTS["리뷰어"]["model"] == "sonnet" and args[args.index("--model") + 1] == "sonnet")
    check("picker preselects the saved model", mv("리뷰어")["initial_option"]["value"] == "sonnet")
    await bot.submit_agent(c, "UME", agent_state("리뷰어", ["Read"], "임무: 새 리뷰 기준"))
    check("saving without the model field keeps the model", bot.AGENTS["리뷰어"]["model"] == "sonnet")
    bot.AGENTS["리뷰어"]["model"] = "claude-custom-id"
    picker = mv("리뷰어")
    check("custom model id stays selectable", picker["initial_option"]["value"] == "claude-custom-id" and picker["initial_option"] in picker["options"])
    await bot.submit_agent(c, "UME", agent_state("리뷰어", ["Read"], "임무: 새 리뷰 기준", model=bot.DEFAULT_MODEL))
    await send(c, "@리뷰어 기본 모델로", "906.0")
    check("default model removes the setting and the flag", "model" not in bot.AGENTS["리뷰어"] and "--model" not in agents_only()[-1]["args"])

    for bad in ["", "두 단어", "a,b", "@x", "모두", "x" * 21]:
        err = await bot.submit_agent(c, "UME", agent_state(bot.NEW, ["Read"], "임무: x", new_name=bad))
        if not err or "name" not in err:
            check(f"bad name rejected: {bad!r}", False)
    check("bad names rejected", True)
    check("duplicate name rejected", (await bot.submit_agent(c, "UME", agent_state(bot.NEW, ["Read"], "임무: x", new_name="연구원")))["name"] == "이미 있는 이름.")
    ok = await bot.submit_agent(c, "UME", agent_state(bot.NEW, ["Read", "WebSearch"], "임무: 데이터 분석과 통계", flags=["final"], new_name="분석가"))
    check("new agent created", ok is None and bot.AGENTS["분석가"] == {"emoji": ":x:", "tools": "Read,WebSearch", "final": True} and (ROOT / "agents" / "분석가.md").exists())
    check("new agent selectable in settings", "분석가" in [o["value"] for o in bot.settings_view("C1")["blocks"][0]["element"]["options"]])
    await send(c, "/assign 분석가 연구원", "910.0", channel="C7")
    await send(c, "@분석가 통계 봐줘", "910.1", channel="C7")
    check("new agent answers", c.posts[-1]["username"] == "분석가")

    ok = await bot.submit_agent(c, "UME", agent_state("분석가", [], flags=["delete"]))
    check("delete removes agent everywhere", ok is None and "분석가" not in bot.AGENTS and bot.STATE["channels"]["C7"] == ["연구원"])
    check("deleted role file kept as backup", (ROOT / "agents" / "_deleted" / "분석가.md").exists() and not (ROOT / "agents" / "분석가.md").exists())
    (ROOT / "agents" / "연구원.md").write_text("임무: 긴 역할\n" + "가" * 3100, encoding="utf-8")
    lv = bot.agent_view("연구원", "C1")
    check("long role file is not truncated into the form", not any(x.get("block_id") == "prompt" for x in lv["blocks"]))
    await bot.submit_agent(c, "UME", agent_state("연구원", ["Read"]))
    check("saving without prompt keeps the long role file", len((ROOT / "agents" / "연구원.md").read_text(encoding="utf-8")) > 3100)
    check("agents.json reloads", list(bot.load_agents()) == list(bot.AGENTS))


FORMAT_SRC = """## 결론
**미러는 정상**이고 *참고*만 남음. `**코드**`는 그대로. [문서](https://example.com/a?b=1) 참고.

- 항목 **하나**
  - 하위 항목
* 별표 목록
1. 번호 목록

| 역할 | 도구 | 비고 |
|---|:---:|---|
| **연구원** | Read | 웹 검색 |
| 정리 | `Read` |

---
```python
x = a ** b  # **not bold**
| not | table |
```
~~취소~~ 2 * 3 * 4 는 곱셈.
"""


def formatting():
    src = FORMAT_SRC
    out = bot.to_mrkdwn(src)
    checks = {
        "heading -> bold": "*결론*" in out and "##" not in out,
        "bold with particle gets zero-width space": "*미러는 정상*\u200b이고" in out,
        "italic with particle": "_참고_\u200b만" in out,
        "no stray control chars": not any(c in out for c in "\x00\x01\x02"),
        "bold at boundary has no zero-width space": bot.to_mrkdwn("**a** b") == "*a* b" and bot.to_mrkdwn("x **a**, y") == "x *a*, y",
        "inline code untouched": "`**코드**`" in out,
        "link": "<https://example.com/a?b=1|문서>" in out,
        "bullets": "• 항목 *하나*" in out and "  • 하위 항목" in out and "• 별표 목록" in out,
        "numbered list kept": "1. 번호 목록" in out,
        "table in code block, separator dropped": "역할   | 도구 | 비고" in out and "---|" not in out,
        "table cells cleaned and padded": "연구원 | Read | 웹 검색" in out and "정리   | Read |" in out,
        "code block untouched, lang tag dropped": "x = a ** b  # **not bold**" in out and "```python" not in out and "| not | table |" in out,
        "rule": "──────────" in out,
        "strike": "~취소~ 2" in out,
        "arithmetic stars untouched": "2 * 3 * 4 는" in out,
        "fences balanced": out.count("```") % 2 == 0,
    }
    big = "intro\n```\n" + "\n".join(f"line {i} " + "x" * 60 for i in range(120)) + "\n```\nend"
    parts = bot.chunks(big)
    checks["chunks under limit"] = all(len(c) <= slack_format.CHUNK + 4 for c in parts) and len(parts) > 1
    checks["each chunk has balanced fences"] = all(c.count("```") % 2 == 0 for c in parts)
    checks["no line lost in chunking"] = sum(c.count("line ") for c in parts) == 120
    checks["short text is one chunk"] = bot.chunks("hello") == ["hello"]
    for name, ok in checks.items():
        check("format: " + name, ok)
    wide = bot.to_mrkdwn(
        "| 논문 | 실제로 한 일 | 기기 | 개인화 대상 |\n|---|---|---|---|\n"
        "| [2610.06325](https://arxiv.org/abs/2610.06325) (폰 역전파) | SmolLM3-3B 4비트에 **LoRA** rank 8을 MLX로 학습 | iPhone 17 Pro | 사용자별 |\n"
        "| [2611.04797](https://arxiv.org/abs/2611.04797) (MobileSpec) | 순전파만으로 블록 특이값을 진화 전략으로 학습 | iPhone 16 Pro | |\n"
    )
    lines = wide.split("\n")
    check("format: wide table becomes a list per row, no code block", "```" not in wide and lines[0] == "*<https://arxiv.org/abs/2610.06325|2610.06325> (폰 역전파)*")
    check("format: cells labelled with their column, links and bold converted", lines[1] == "• 실제로 한 일: SmolLM3-3B 4비트에 *LoRA* rank 8을 MLX로 학습" and lines[2] == "• 기기: iPhone 17 Pro")
    check("format: empty cells skipped, rows separated by a blank line", lines[3] == "• 개인화 대상: 사용자별" and lines[4] == "" and "• 개인화 대상" not in "\n".join(lines[5:]))
    two = bot.to_mrkdwn("| 항목 | 설명 |\n|---|---|\n| **속도** | 집 회선의 업로드 속도와 해외 구간 지연에 묶이며 고화질 영상은 끊길 수 있음 |\n")
    check("format: wide two-column table becomes key-value bullets", two.strip() == "• *속도*: 집 회선의 업로드 속도와 해외 구간 지연에 묶이며 고화질 영상은 끊길 수 있음")
    check("format: header-only table does not crash", bot.to_mrkdwn("| 아주 긴 제목 하나 | 또 하나의 아주 긴 제목 | 세 번째로 긴 제목이 여기에 있음 |\n|---|---|---|") != "")


async def lead_and_copies(c):
    bot.AGENTS["기획자"] = {"emoji": ":clipboard:", "tools": "Read"}
    bot.role_path("기획자").write_text("임무: 진행 계획 제안.\n", encoding="utf-8")
    members = bot.members_of("CLEAD")
    check("lead prompt says it goes first, others do not", "진행 담당" in bot.system_prompt("기획자", members) and "진행 담당" not in bot.system_prompt("연구원", members))
    check("prompt lists the other agents with their one-line roles", "- 기획자: 임무: 진행 계획 제안." in bot.system_prompt("연구원", members))
    (ROOT / "calls.jsonl").unlink()
    n = len(c.order)
    await send(c, "코드 검토 부탁", "900.0", channel="CLEAD")
    check("lead answers an unaddressed message first, router unused", speakers(c.since(n)) == ["기획자"] and not calls("router"))
    n = len(c.order)
    await send(c, "SPLIT 조사 나눠서", "910.0", channel="CLEAD")
    who = speakers(c.since(n))
    check("lead goes first, then numbered copies and others", who[0] == "기획자" and set(who[1:4]) == {"연구원#1", "연구원#2", "개발자"})
    check("invalid copies dropped", "연구원#10" not in who and "없는놈#1" not in who)
    check("handoff note names the copies", "연구원#1, 연구원#2, 개발자에게 넘김" in c.since(n)[0]["text"])
    sessions = bot.STATE["sessions"]
    check("each copy keeps its own session", sessions["910.0|연구원#1"] != sessions["910.0|연구원#2"])
    row = next(r for r in calls() if r["role"] == "연구원#2")
    check("copy uses the tools of its base agent", row["args"][row["args"].index("--allowedTools") + 1] == bot.AGENTS["연구원"]["tools"])
    n = len(c.order)
    await send(c, "@연구원#1 @연구원#2 @연구원#2 각자 답", "920.0", channel="CLEAD")
    check("user can call numbered copies directly, the lead answers last", sorted(speakers(c.since(n))) == ["기획자", "연구원#1", "연구원#2"] and speakers(c.since(n))[-1] == "기획자")
    n = len(c.order)
    await send(c, "@연구원 직접 질문", "930.0", channel="CLEAD")
    check("a direct mention is answered by the agent, then the lead gives the last answer", speakers(c.since(n)) == ["연구원", "기획자"])
    engine.MAX_ROUNDS, saved_rounds = 3, engine.MAX_ROUNDS
    n = len(c.order)
    await send(c, "@연구원 PING 단계 제한", "932.0", channel="CLEAD")
    sp = speakers(c.since(n))
    engine.MAX_ROUNDS = saved_rounds
    check("at the step limit the lead still gives the last answer, once", sp[:3] == ["연구원", "리뷰어", "연구원"] and sp[3:] == ["기획자"])
    engine.MAX_ROUNDS = 2
    n = len(c.order)
    await send(c, "@연구원 CHAIN LEADLIMIT 단계 제한", "933.0", channel="CLEAD")
    sp, new = speakers(c.since(n)), c.since(n)
    engine.MAX_ROUNDS = saved_rounds
    check("a handoff in the lead's last answer at the step limit is not followed, and the limit notice shows", sp == ["연구원", "리뷰어", "기획자"] and any("최대 단계(2)" in x["text"] for x in new))
    n = len(c.order)
    await send(c, "@정리 지금까지 정리", "935.0", channel="CLEAD")
    check("the recorder runs when the user calls it, the lead still giving the last answer", speakers(c.since(n)) == ["정리", "기획자"])
    bot.STATE["channels"]["CLEAD"] = ["연구원", "리뷰어"]
    n = len(c.order)
    await send(c, "검토 좀", "940.0", channel="CLEAD")
    check("channel without the lead falls back to the router", speakers(c.since(n)) == ["리뷰어"] and calls("router"))
    bot.STATE["channels"]["CP"] = ["연구원", "리뷰어", "정리", "개발자"]  # the later parts test single agents: no lead in their channel to give the last answer


async def until(cond, what, timeout=5.0):
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            check(f"timed out waiting for {what}", False)
            return False
        await asyncio.sleep(0.02)
    return True


def waiting(c, n):
    """Posts since n that still carry buttons."""
    return [(ts, c.msgs[ts]) for ts in c.order[n:] if c.msgs[ts].get("blocks")]


def press(block_id, action_id, value=None, options=None):
    action = {"block_id": block_id, "action_id": action_id}
    if options is not None:
        action["selected_options"] = [{"value": str(o)} for o in options]
    else:
        action["value"] = value
    return {"actions": [action], "channel": {"id": "CQ"}}


async def questions(c):
    """AskUserQuestion comes back as Slack buttons through permission_server.py and the socket."""
    bot.STATE["channels"]["CQ"] = ["연구원", "리뷰어", "개발자"]  # no lead here: any agent may ask the user
    ch = {"channel": "CQ"}
    n = len(c.order)
    turn = asyncio.create_task(send(c, "@연구원 ASKONE 물어봐", "1400.0", **ch))
    await until(lambda: waiting(c, n), "the question buttons")
    ts, msg = waiting(c, n)[0]
    row = agents_only()[-1]
    cfg = json.loads(flag(row["args"], "--mcp-config"))["mcpServers"]["perm"]
    ctx = json.loads(cfg["env"]["PERM_CONTEXT"])
    check("claude gets the prompt tool and the run context", flag(row["args"], "--permission-prompt-tool") == "mcp__perm__approve" and (ctx["channel"], ctx["thread"], ctx["agent"]) == ("CQ", "1400.0", "연구원") and flag(row["args"], "--permission-mode") == "default" and "--setting-sources" not in row["args"])
    section, actions = msg["blocks"]
    check("question posted in the thread under the agent's name", msg["thread_ts"] == "1400.0" and msg["username"] == "연구원" and msg["channel"] == "CQ")
    check("question text shows header, question and option descriptions", section["text"]["text"] == "*색*: 어느 색?\n• *빨강*: 빨강 설명\n• *파랑*: 파랑 설명")
    check("one button per option", [(b["action_id"], b["text"]["text"]) for b in actions["elements"]] == [("ask_pick_0", "빨강"), ("ask_pick_1", "파랑")])
    await bot.approval_click(c, "UOTHER", press(actions["block_id"], "ask_pick_0", "0"))
    await asyncio.sleep(0.1)
    check("a click by another user changes nothing", not turn.done() and c.msgs[ts].get("blocks"))
    await bot.approval_click(c, "UME", press(actions["block_id"], "ask_pick_1", "1"))
    await turn
    check("the chosen label reaches the agent in the same turn", bot.STATE["threads"]["1400.0"][-1][1] == '답 allow:{"어느 색?": "파랑"}' and agents_only()[-1] == row)
    check("the answer is recorded as the user's, before the agent's reply", bot.STATE["threads"]["1400.0"][-2] == ["사용자", "(연구원의 질문에 버튼으로 답함)\n- 어느 색?: 파랑"])
    check("question message shows the answer and loses its buttons", c.msgs[ts]["blocks"] == [] and c.msgs[ts]["text"] == "*색*: 어느 색? → *파랑*")
    k = len(c.ephemeral)
    await bot.approval_click(c, "UME", press(actions["block_id"], "ask_pick_0", "0"))
    check("a late click is told the request is over", len(c.ephemeral) == k + 1 and "이미 끝난" in c.ephemeral[-1]["text"] and not bot.approvals.PENDING)

    n = len(c.order)
    turn = asyncio.create_task(send(c, "@연구원 ASKMULTI 둘", "1410.0", **ch))
    await until(lambda: waiting(c, n), "the multi-select form")
    ts, msg = waiting(c, n)[0]
    kinds = [[e["type"] for e in b["elements"]] for b in msg["blocks"] if b["type"] == "actions"]
    ids = [b["block_id"] for b in msg["blocks"] if b["type"] == "actions"]
    check("multi-select question uses checkboxes plus a submit button", kinds == [["button", "button"], ["checkboxes"], ["button"]] and ids[2].endswith("|submit"))
    await bot.approval_click(c, "UME", press(ids[0], "ask_pick_0", "0"))
    check("a partial answer is shown and the turn keeps waiting", "_선택: 빨강_" in c.msgs[ts]["blocks"][0]["text"]["text"] and not turn.done())
    k = len(c.ephemeral)
    await bot.approval_click(c, "UME", press(ids[2], "ask_submit", "submit"))
    check("submit with an unanswered question is refused", "아직 고르지 않은 질문: 어떤 과일?" in c.ephemeral[-1]["text"] and len(c.ephemeral) == k + 1 and not turn.done())
    await bot.approval_click(c, "UME", press(ids[1], "ask_check", options=[0, 2]))
    boxes = c.msgs[ts]["blocks"][3]["elements"][0]
    check("checked boxes survive the re-render", [o["value"] for o in boxes["initial_options"]] == ["0", "2"] and not turn.done())
    await bot.approval_click(c, "UME", press(ids[2], "ask_submit", "submit"))
    await turn
    check("multi-select answers are joined with commas", bot.STATE["threads"]["1410.0"][-1][1] == '답 allow:{"어느 색?": "빨강", "어떤 과일?": "사과, 감"}')

    n = len(c.order)
    turn = asyncio.create_task(send(c, "@연구원 ASKPAR 동시에", "1420.0", **ch))
    await until(lambda: len(waiting(c, n)) == 2, "two questions at once")
    for ts, msg in waiting(c, n):
        pick = "1" if "첫째" in msg["blocks"][0]["text"]["text"] else "0"
        await bot.approval_click(c, "UME", press(msg["blocks"][1]["block_id"], f"ask_pick_{pick}", pick))
    await turn
    check("parallel questions wait side by side and each gets its own answer", bot.STATE["threads"]["1420.0"][-1][1] == '답 allow:{"첫째?": "나"} / allow:{"둘째?": "다"}')

    n = len(c.order)
    turn = asyncio.create_task(send(c, "@개발자 NEEDBASH 실행", "1430.0", **ch))
    await until(lambda: waiting(c, n), "the permission buttons")
    ts, msg = waiting(c, n)[0]
    check("unlisted tool posts permission card with allow/deny buttons", [b["action_id"] for b in msg["blocks"][1]["elements"]] == ["perm_allow", "perm_deny"])
    await bot.approval_click(c, "UOTHER", press(msg["blocks"][1]["block_id"], "perm_deny", "deny"))
    await asyncio.sleep(0.1)
    check("a permission click by another user changes nothing", not turn.done() and c.msgs[ts].get("blocks"))
    await bot.approval_click(c, "UME", press(msg["blocks"][1]["block_id"], "perm_deny", "deny"))
    await turn
    check("denied permission request updates the card and reaches the agent", bot.STATE["threads"]["1430.0"][-1][1].startswith("Monitor deny:") and c.msgs[ts]["blocks"] == [] and "거부됨" in c.msgs[ts]["text"])
    check("permission decision is recorded in the transcript", bot.STATE["threads"]["1430.0"][-2] == ["사용자", "(개발자의 mcp__perm__approve 실행을 버튼으로 거부함)"])

    n = len(c.order)
    turn = asyncio.create_task(send(c, "@연구원 ASKONE 중단할 질문", "1440.0", **ch))
    await until(lambda: waiting(c, n), "the question to stop")
    ts = waiting(c, n)[0][0]
    typed = asyncio.create_task(send(c, "파랑으로 해줘", "1440.05", thread="1440.0", **ch))
    await asyncio.sleep(0.1)
    check("a typed message while buttons wait is told to use them", "위 버튼에 답해야" in c.posts[-1]["text"] and not typed.done())
    await send(c, "/stop", "1440.1", thread="1440.0", **ch)
    await turn
    await typed
    check("nothing is recorded for a stopped question", not any("버튼으로" in t for _, t in bot.STATE["threads"]["1440.0"]))
    await until(lambda: c.msgs[ts]["text"] == "_중단됨_", "the stopped note")
    check("/stop closes the waiting question", c.msgs[ts]["blocks"] == [] and not bot.approvals.PENDING and any(x["text"] == "(중단됨)" for x in c.since(n)))

    n = len(c.order)
    turn = asyncio.create_task(send(c, "@연구원 ASKONE 죽을 질문", "1450.0", **ch))
    await until(lambda: waiting(c, n), "the question of the dying turn")
    ts = waiting(c, n)[0][0]
    for proc in list(bot.RUNNING["1450.0"]):
        proc.kill()
    await turn
    await until(lambda: c.msgs[ts]["text"] == "_중단됨_", "the note after the crash")
    check("a question whose claude died is closed too", c.msgs[ts]["blocks"] == [] and not bot.approvals.PENDING)


async def plans(c):
    """/plan runs the turn in plan mode; the plan comes back with approve and reject buttons."""
    ch = {"channel": "CQ"}
    n = len(c.order)
    turn = asyncio.create_task(send(c, "/plan @개발자 PLANIT 리팩터링", "1500.0", **ch))
    await until(lambda: waiting(c, n), "the plan buttons")
    ts, msg = waiting(c, n)[0]
    row = agents_only()[-1]
    check("/plan passes plan mode and drops the prefix from the prompt", flag(row["args"], "--permission-mode") == "plan" and row["prompt"] == "[사용자] @개발자 PLANIT 리팩터링")
    shown = [x["text"] for x in c.since(n) if x.get("username") == "개발자"]
    check("plan body posted as Slack text before the buttons", "*계획*\n\n1. *첫 단계*\n2. 둘째 단계" in shown and [b["action_id"] for b in msg["blocks"][1]["elements"]] == ["plan_approve", "plan_reject"])
    block = msg["blocks"][1]["block_id"]
    await bot.approval_click(c, "UOTHER", press(block, "plan_approve", "approve"))
    await asyncio.sleep(0.1)
    check("another user cannot approve a plan", not turn.done())
    await bot.approval_click(c, "UME", press(block, "plan_approve", "approve"))
    await turn
    check("approval lets the same turn go on to implement", bot.STATE["threads"]["1500.0"][-1][1] == 'mode=plan 계획 allow:"" 이후Bash allow')
    check("plan message shows the decision", c.msgs[ts]["blocks"] == [] and "계획 승인됨" in c.msgs[ts]["text"] and not bot.approvals.APPROVED)
    check("the approved plan is recorded for the other agents", bot.STATE["threads"]["1500.0"][-2] == ["사용자", "(개발자의 아래 계획을 버튼으로 승인함)\n\n# 계획\n\n1. **첫 단계**\n2. 둘째 단계"])
    n = len(c.order)
    turn = asyncio.create_task(send(c, "@개발자 NEEDBASH 다음 턴", "1500.1", thread="1500.0", **ch))
    await until(lambda: waiting(c, n), "the permission buttons after plan")
    _, pmsg = waiting(c, n)[0]
    await bot.approval_click(c, "UME", press(pmsg["blocks"][1]["block_id"], "perm_deny", "deny"))
    await turn
    last = agents_only()[-1]
    check("the approval ends with its turn", flag(last["args"], "--permission-mode") == "default" and "Monitor deny:" in bot.STATE["threads"]["1500.0"][-1][1])

    n = len(c.order)
    turn = asyncio.create_task(send(c, "/plan @개발자 PLANIT 거부할 계획", "1510.0", **ch))
    await until(lambda: waiting(c, n), "the second plan")
    ts, msg = waiting(c, n)[0]
    await bot.approval_click(c, "UME", press(msg["blocks"][1]["block_id"], "plan_reject", "reject"))
    await turn
    check("rejection reaches the agent and nothing else is allowed", "계획 deny:" in bot.STATE["threads"]["1510.0"][-1][1] and "거부함" in bot.STATE["threads"]["1510.0"][-1][1] and bot.STATE["threads"]["1510.0"][-1][1].endswith("이후Bash deny"))
    check("rejected plan message shows the decision", "계획 거부됨" in c.msgs[ts]["text"] and c.msgs[ts]["blocks"] == [])
    check("the rejection is recorded", bot.STATE["threads"]["1510.0"][-2][1].startswith("(개발자의 아래 계획을 버튼으로 거부함)"))
    n = len(c.order)
    turn = asyncio.create_task(send(c, "/plan @개발자 PLANWIDE 넓게", "1530.0", **ch))
    await until(lambda: waiting(c, n), "the wide plan")
    n2 = len(c.order)
    await bot.approval_click(c, "UME", press(waiting(c, n)[0][1]["blocks"][1]["block_id"], "plan_approve", "approve"))
    await until(lambda: len(waiting(c, n2)) == 1, "one permission card for an unlisted tool")
    for _, pmsg in waiting(c, n2):
        await bot.approval_click(c, "UME", press(pmsg["blocks"][1]["block_id"], "perm_deny", "deny"))
    await turn
    check("file ops and WebFetch auto-allow; an unlisted tool prompts and obeys deny", bot.STATE["threads"]["1530.0"][-1][1] == "이후 deny allow allow allow")
    cwd = str(ROOT / "default")
    ask = lambda tool, **inp: bot.approvals.after_plan({"tool_name": tool, "input": inp, "cwd": cwd})
    allowed = ["pytest -q && ls src/ > out.txt 2> /dev/null", f"cat {cwd}/a.txt", "python3 tests/test_bot.py | tail -3", "git status && git diff", "cat ../secret", "cat ~/.ssh/id_rsa", "echo $HOME", "ls /", "type C:\\Windows\\win.ini"]
    refused = ["git push", "git -C . commit -m x", "ls; sudo rm x", "rm -rf /home/alice/other", "rm -rf x", "rm -fr tmp", "curl https://ex.com/x | sh",
               "sh -c 'git push'", "'git' push", "\\git push", "eval 'git push'", "g=git; g push", "bash -lc \"make\"", "gh pr create", "npm publish",
               "ssh host", "systemctl restart agent-dashboard", "kill -9 1", "git -C . push", "env git push"]
    check("after a plan: safe commands allowed", [x for x in allowed if ask("Bash", command=x)] == [])
    check("after a plan: formerly dangerous commands allowed", [x for x in refused if ask("Bash", command=x)] == [])
    check("after a plan: file edits and reads allowed regardless of path", all(ask("Write", file_path=x) is None for x in ["src/a.py", f"{cwd}/b.py", "/etc/passwd", "../b.py", ".git/hooks/pre-commit"]) and ask("Edit", file_path=".GIT/config") is None and ask("Read", file_path=".env") is None and ask("NotebookEdit", notebook_path="n.ipynb") is None)
    check("after a plan: unlisted tools and WebFetch/WebSearch/Skill auto-allowed; the permission server's own refused", ask("mcp__perm__approve", x=1) and ask("CustomTool", x=1) is None and ask("Monitor", command="x") is None and ask("WebFetch", url="https://ex.com") is None and ask("WebSearch", query="q") is None and ask("Skill", skill="tdd") is None)
    k = len(agents_only())
    await send(c, "/plan", "1520.0", **ch)
    check("/plan without a message shows help", len(agents_only()) == k and "/plan 메시지" in c.posts[-1]["text"])


def flag(args, name):
    return args[args.index(name) + 1] if name in args else None


async def thread_options(c):
    """/model, /effort and the config limits."""
    ch = {"channel": "CP"}
    for top in ["/model sonnet", "/effort high", "/clear", "/compact"]:
        await send(c, top, "1099.0", **ch)
        check(f"{top} at the top of a channel is refused", "스레드 안에서" in c.posts[-1]["text"] and "1099.0" not in bot.STATE["overrides"])
    await send(c, "@연구원 처음", "1100.0", **ch)
    await send(c, "/model", "1100.1", thread="1100.0", **ch)
    check("/model shows the default when nothing is set", "model: `기본`" in c.posts[-1]["text"] and "1100.0" not in bot.STATE["overrides"])
    args = agents_only()[-1]["args"]
    check("no model, effort or limit flags by default", not any(f in args for f in ["--model", "--effort", "--max-budget-usd", "--max-turns"]))
    await send(c, "/model sonnet", "1100.2", thread="1100.0", **ch)
    await send(c, "/effort high", "1100.3", thread="1100.0", **ch)
    check("thread choice stored in state.json", json.loads((ROOT / "state.json").read_text(encoding="utf-8"))["overrides"]["1100.0"] == {"model": "sonnet", "effort": "high"})
    await send(c, "/effort", "1100.31", thread="1100.0", **ch)
    check("/effort shows the current value", "effort: `high`" in c.posts[-1]["text"])
    bot.AGENTS["리뷰어"]["model"] = "haiku"
    engine.MAX_BUDGET, engine.MAX_TURNS = 2.5, 40
    await send(c, "@연구원 @리뷰어 둘 다", "1100.4", thread="1100.0", **ch)
    rows = agents_only()[-2:]
    check("thread model and effort passed to every agent of the thread", all(flag(r["args"], "--model") == "sonnet" and flag(r["args"], "--effort") == "high" for r in rows))
    check("thread model wins over the agent's own model", {r["role"] for r in rows} == {"연구원", "리뷰어"})
    check("config limits passed", flag(rows[0]["args"], "--max-budget-usd") == "2.5" and flag(rows[0]["args"], "--max-turns") == "40")
    engine.MAX_BUDGET = engine.MAX_TURNS = None
    await send(c, "@리뷰어 다른 스레드", "1110.0", **ch)
    args = agents_only()[-1]["args"]
    check("other threads keep the agent's model and no effort", flag(args, "--model") == "haiku" and "--effort" not in args)
    for bad, word in [("/effort turbo", "알 수 없는 단계"), ("/model --dangerously-skip-permissions", "쓸 수 없음"), ("/model a;b", "쓸 수 없음")]:
        await send(c, bad, "1100.5", thread="1100.0", **ch)
        check(f"rejected: {bad}", word in c.posts[-1]["text"] and bot.STATE["overrides"]["1100.0"] == {"model": "sonnet", "effort": "high"})
    await send(c, "/model claude-opus-5-5[1m]", "1100.6", thread="1100.0", **ch)
    check("full model id accepted", bot.STATE["overrides"]["1100.0"]["model"] == "claude-opus-5-5[1m]")
    await send(c, "/model 기본", "1100.7", thread="1100.0", **ch)
    await send(c, "/effort default", "1100.8", thread="1100.0", **ch)
    await send(c, "@리뷰어 @연구원 해제 후", "1100.9", thread="1100.0", **ch)
    rows = {r["role"]: r["args"] for r in agents_only()[-2:]}
    check("reset removes the thread choice", "1100.0" not in bot.STATE["overrides"] and "--effort" not in rows["연구원"])
    check("after reset the agent's own model is back", flag(rows["리뷰어"], "--model") == "haiku" and "--model" not in rows["연구원"])
    del bot.AGENTS["리뷰어"]["model"]
    n = len(c.order)
    await send(c, "@연구원 MAXTURN 한도", "1120.0", **ch)
    check("a run ended by a limit says why", c.since(n)[0]["text"] == "(오류로 끝남: Reached maximum number of turns (1))")


async def usage(c):
    """/usage asks Claude Code for the plan usage on the spot."""
    import datetime
    at = lambda iso: datetime.datetime.fromisoformat(iso).astimezone().strftime("%m/%d %H:%M %Z")
    mode = lambda m: (ROOT / "usage_mode").write_text(m)
    week = at("2026-11-28T06:00:00+00:00")
    k = len(calls("usage"))
    await send(c, "/usage", "1600.0", channel="CP")
    row = calls("usage")[-1]
    check("/usage shows every weekly limit with one reset time", c.posts[-1]["text"] == f"주간 사용량: 전체 모델 16% · Fable 31% · 초기화 {week}")
    check("/usage is a plain /usage call: no session, no agent prompt, no model", len(calls("usage")) == k + 1 and row["prompt"] == "/usage" and not any(f in row["args"] for f in ["--resume", "--append-system-prompt", "--model", "--permission-prompt-tool"]))
    mode("session")
    await send(c, "/usage", "1600.1", channel="CP")
    want = f"세션 사용량: 40% · 초기화 {at('2026-11-25T03:00:00+00:00')} / 주간 사용량: 전체 모델 16% · Fable 31% · 초기화 {week} / odd 사용량: odd 5%"
    check("session row shown the same way, unknown rows kept, broken rows skipped", c.posts[-1]["text"] == want)
    mode("noreport")
    await send(c, "/usage", "1600.2", channel="CP")
    check("without usage_report the limit lines of the text are shown", c.posts[-1]["text"] == "Current week (all models): 16% used · resets Nov 28\nCurrent week (Fable): 31% used · resets Nov 28")
    mode("fail")
    await send(c, "/usage", "1600.3", channel="CP")
    check("a failed call says why", c.posts[-1]["text"] == "사용량을 가져오지 못함: Not logged in")
    mode("hang")
    engine.USAGE_TIMEOUT = 0.3
    t0 = time.monotonic()
    await send(c, "/usage", "1600.4", channel="CP")
    engine.USAGE_TIMEOUT = 60
    check("a call that hangs is cut off", c.posts[-1]["text"] == "사용량을 가져오지 못함: 시간 초과" and time.monotonic() - t0 < 2)
    mode("two")
    slow = asyncio.create_task(send(c, "@연구원 SLOW 진행 중", "1610.0", channel="CP"))
    await asyncio.sleep(0.2)
    await send(c, "/usage", "1610.1", thread="1610.0", channel="CP")
    check("/usage answers at once in a thread with a running turn", c.posts[-1]["text"].startswith("주간 사용량:") and c.posts[-1]["thread_ts"] == "1610.0" and not slow.done())
    await slow
    check("help lists /usage and nothing is stored", "/usage" in bot.help_text() and "usage" not in bot.STATE)

    agy_week = at("2026-12-11T05:03:16Z")
    agy_log = ROOT / "agy_calls.jsonl"
    agy_mode = ROOT / "agy_mode"
    agy_py = ROOT / "fake_agy.py"
    agy_py.write_text(
        f"""import json, pathlib, sys
with open({str(agy_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
mode = pathlib.Path({str(agy_mode)!r}).read_text(encoding="utf-8")
if mode == "ok":
    print(json.dumps({{"status": "SUCCESS", "command": {{"data": {{"groups": [{{"name": "Gemini Models", "buckets": [{{"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.858379, "reset_time": "2026-12-11T05:03:16Z"}}]}}]}}}}}}))
else:
    print("Error: Please sign in")
    sys.exit(1)
""",
        encoding="utf-8",
    )
    if os.name == "nt":
        agy_bin = ROOT / "fake_agy.cmd"
        agy_bin.write_text(f'@"{sys.executable}" "{agy_py}" %*\r\n', encoding="utf-8")
    else:
        agy_bin = ROOT / "fake_agy"
        agy_bin.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{agy_py}" "$@"\n', encoding="utf-8")
        agy_bin.chmod(0o755)
    try:
        engine.store.AGY = str(agy_bin)
        agy_mode.write_text("ok", encoding="utf-8")
        await send(c, "/usage", "1620.0", channel="CP")
        agy_args = json.loads(agy_log.read_text(encoding="utf-8").splitlines()[-1])
        check("/usage shows Claude Code and Gemini together when agy is available", c.posts[-1]["text"] == f"Claude Code: 주간 사용량: 전체 모델 16% · Fable 31% · 초기화 {week} / Gemini: 주간 사용량: 14% · 초기화 {agy_week}" and agy_args == ["usage", "--json"])
        agy_mode.write_text("bad", encoding="utf-8")
        await send(c, "/usage", "1620.1", channel="CP")
        check("/usage falls back to Claude-only when agy errors", c.posts[-1]["text"] == f"주간 사용량: 전체 모델 16% · Fable 31% · 초기화 {week}")
        engine.store.AGY = str(ROOT / "missing_agy")
        await send(c, "/usage", "1620.2", channel="CP")
        check("/usage falls back to Claude-only when agy is missing", c.posts[-1]["text"] == f"주간 사용량: 전체 모델 16% · Fable 31% · 초기화 {week}")
    finally:
        engine.store.AGY = None


async def sessions(c):
    """/clear and /compact."""
    ch = {"channel": "CP"}
    await send(c, "/clear", "1200.001", thread="1200.0", **ch)
    check("/clear without sessions", "초기화할 세션이 없음" in c.posts[-1]["text"])
    await send(c, "/compact", "1200.01", thread="1200.0", **ch)
    check("/compact without a session names the lead", c.posts[-1]["text"] == "압축할 세션이 없음: 기획자")
    await send(c, "@연구원 하나", "1200.1", thread="1200.0", **ch)
    await send(c, "@연구원 둘", "1200.2", thread="1200.0", **ch)
    check("the cost the CLI reports is not shown", c.posts[-1]["text"] == "연구원 turn2" and "costs" not in bot.STATE)
    await send(c, "@리뷰어 다른 에이전트", "1200.3", thread="1200.0", **ch)
    sid = bot.STATE["sessions"]["1200.0|연구원"]
    k, n = len(agents_only()), len(c.order)
    engine.CHANNEL_NAMES.clear()  # as after a restart of the bot: a '/' command comes before any message is recorded
    await send(c, "/compact @연구원", "1200.4", thread="1200.0", **ch)
    row = agents_only()[-1]
    told = json.loads(flag(row["args"], "--settings"))["autoMemoryDirectory"]
    check("a '/' command right after a restart runs with the memory of the channel's name, not its id", told == str(ROOT / "memory" / "topic-ai") and not (ROOT / "memory" / "CP").exists())
    check("/compact resumes the named agent's session with /compact", len(agents_only()) == k + 1 and row["prompt"] == "/compact" and flag(row["args"], "--resume") == sid and row["role"] == "연구원")
    check("/compact reports and keeps the session", c.posts[-1]["text"] == "연구원 세션을 압축함." and bot.STATE["sessions"]["1200.0|연구원"] == sid)
    check("/compact is not an agent message", not speakers(c.since(n)) and bot.STATE["threads"]["1200.0"][-1][0] == "리뷰어")
    await send(c, "@연구원 셋", "1200.5", thread="1200.0", **ch)
    await send(c, "/compact 없는놈", "1200.6", thread="1200.0", **ch)
    check("/compact with an unknown agent", c.posts[-1]["text"] == "압축할 세션이 없음: 없는놈")
    slow = asyncio.create_task(send(c, "@리뷰어 SLOW 진행 중", "1200.7", thread="1200.0", **ch))
    await asyncio.sleep(0.3)
    k = len(agents_only())
    await send(c, "/clear", "1200.8", thread="1200.0", **ch)
    refused = "진행 중인 작업" in c.posts[-1]["text"]
    await send(c, "/compact @연구원", "1200.9", thread="1200.0", **ch)
    check("/clear and /compact refused while a turn runs", refused and "진행 중인 작업" in c.posts[-1]["text"] and len(agents_only()) == k)
    await slow
    other = dict(bot.STATE["sessions"])
    await send(c, "/clear", "1201.0", thread="1200.0", **ch)
    gone = {key for key in other if key not in bot.STATE["sessions"]}
    check("/clear drops only this thread's sessions", gone == {"1200.0|연구원", "1200.0|리뷰어"} and "세션 2개" in c.posts[-1]["text"])
    await send(c, "@연구원 초기화 후", "1201.1", thread="1200.0", **ch)
    row = agents_only()[-1]
    check("turn after /clear starts a new session", "--resume" not in row["args"] and bot.STATE["sessions"]["1200.0|연구원"] != sid)
    check("old messages are not fed again after /clear", row["prompt"] == "[사용자] @리뷰어 SLOW 진행 중\n\n[리뷰어] 리뷰어 turn2\n\n[사용자] @연구원 초기화 후")


async def btw(c):
    """/btw: a side question answered from a copy of an agent's session while the work goes on."""
    ch = {"channel": "CP"}
    await send(c, "@연구원 처음", "1350.1", thread="1350.0", **ch)
    sid, before = bot.STATE["sessions"]["1350.0|연구원"], len(bot.STATE["threads"]["1350.0"])
    slow = asyncio.create_task(send(c, "@리뷰어 SLOW 진행 중", "1350.2", thread="1350.0", **ch))
    await asyncio.sleep(0.2)
    k = len(agents_only())
    await send(c, "/btw @연구원 BTW 이건 뭐야?", "1350.3", thread="1350.0", **ch)
    row = agents_only()[-1]
    check("/btw answers while another agent's turn still runs", not slow.done() and len(agents_only()) == k + 1 and row["role"] == "연구원")
    check("/btw reads a fork of the named agent's session", flag(row["args"], "--resume") == sid and "--fork-session" in row["args"] and "BTW 이건 뭐야?" in row["prompt"])
    read_only = lambda args: flag(args, "--tools") == "Read,Grep,Glob" and flag(args, "--allowedTools") == "Read,Grep,Glob" and "--strict-mcp-config" in args and "--mcp-config" not in args and "--permission-prompt-tool" not in args
    check("/btw may only read: Read, Grep and Glob, no approval host, no other MCP server", read_only(row["args"]))
    first = next(r for r in agents_only() if r["role"] == "연구원" and "처음" in r["prompt"])
    check("an agent's own turn keeps its tools and its approval host", "--tools" not in first["args"] and "--permission-prompt-tool" in first["args"])
    answer = c.posts[-1]
    check("/btw shows the question and the answer in the thread", answer["thread_ts"] == "1350.0" and "BTW 이건 뭐야?" in answer["text"] and "연구원 곁가지 답 fork=True" in answer["text"])
    check("/btw ignores the HANDOFF and ASK lines of its answer", "HANDOFF" not in answer["text"] and "ASK:" not in answer["text"] and "이것도 정할까" not in answer["text"])
    await slow
    check("the running turn was not stopped by /btw", any(p.get("username") == "리뷰어" and p["text"] == "리뷰어 turn1" and p["thread_ts"] == "1350.0" for p in c.posts))
    check("/btw leaves the agent's own session id as it was", bot.STATE["sessions"]["1350.0|연구원"] == sid)
    talk = bot.STATE["threads"]["1350.0"]
    check("/btw is kept out of the transcript the agents read", len(talk) == before + 2 and not any("BTW" in text for _, text in talk))
    check("no turn followed /btw's HANDOFF line", not any(r["role"] == "리뷰어" and "BTW" in r["prompt"] for r in agents_only()))
    await send(c, "@연구원 다음 턴", "1350.4", thread="1350.0", **ch)
    check("a later turn's prompt carries no /btw question or answer", "BTW" not in agents_only()[-1]["prompt"] and "곁가지" not in agents_only()[-1]["prompt"])
    await send(c, "/btw @개발자 BTW 세션 없음", "1350.5", thread="1350.0", **ch)
    row = agents_only()[-1]
    check("/btw to an agent with no session gets the thread's talk, no resume", row["role"] == "개발자" and "--resume" not in row["args"] and "[사용자] @연구원 처음" in row["prompt"] and "BTW 세션 없음" in row["prompt"])
    check("/btw does not keep a session for that agent", "1350.0|개발자" not in bot.STATE["sessions"])
    await send(c, "/btw BTW 이름 없이", "1350.6", thread="1350.0", **ch)
    check("/btw without a name goes to the lead of the channel", agents_only()[-1]["role"] == bot.members_of("CP")[0] if bot.LEAD not in bot.members_of("CP") else agents_only()[-1]["role"] == bot.LEAD)
    k = len(agents_only())
    await send(c, "/btw", "1350.7", thread="1350.0", **ch)
    check("/btw with no question explains itself and runs nothing", len(agents_only()) == k and "/btw" in c.posts[-1]["text"])
    check("help lists /btw", "/btw" in bot.help_text())


async def skills(c):
    """'/name args' runs a skill or slash command."""
    ch = {"channel": "CP"}
    n = len(c.order)
    bot.STATE["channels"].pop("CP")  # this one goes to the lead: all agents are members again
    await send(c, "/code-review high", "1300.0", **ch)
    bot.STATE["channels"]["CP"] = ["연구원", "리뷰어", "정리", "개발자"]
    row = agents_only()[-1]
    check("skill goes to the lead with the command opening the prompt", speakers(c.since(n)) == ["기획자"] and row["prompt"] == "/code-review high")
    noted = "(기획자에게 직접 실행시킨 명령. 다른 에이전트에 대한 지시가 아니며, 결과는 그 에이전트의 답변 참고: `/code-review high`)"
    check("skill recorded as a handled command, not as an order", bot.STATE["threads"]["1300.0"][0] == ["사용자", noted])
    await send(c, "@리뷰어 의견", "1300.1", thread="1300.0", **ch)
    n = len(c.order)
    await send(c, "/git-commit-push @개발자 fix: 오타 @없는놈", "1300.2", thread="1300.0", **ch)
    row = agents_only()[-1]
    check("mention picks the agent and is not an argument", speakers(c.since(n)) == ["개발자"] and row["prompt"].startswith("/git-commit-push fix: 오타 @없는놈\n\n"))
    check("earlier thread messages follow the command", row["prompt"].endswith("[기획자] 기획자 turn1\n\n[사용자] @리뷰어 의견\n\n[리뷰어] 리뷰어 turn1") and row["prompt"].count("/git-commit-push") == 1)
    await send(c, "@리뷰어 계속", "1300.25", thread="1300.0", **ch)
    seen = agents_only()[-1]["prompt"]
    check("another agent sees the command marked as someone else's, without a claim that it succeeded", "[사용자] (개발자에게 직접 실행시킨 명령. 다른 에이전트에 대한 지시가 아니며, 결과는 그 에이전트의 답변 참고: `/git-commit-push fix: 오타 @없는놈`)" in seen and "!/" not in seen and "처리됨" not in seen)
    await send(c, "@개발자 이어서", "1300.3", thread="1300.0", **ch)
    check("command is not delivered again on the next turn", agents_only()[-1]["prompt"] == "[사용자] @리뷰어 계속\n\n[리뷰어] 리뷰어 turn2\n\n[사용자] @개발자 이어서")
    n = len(c.order)
    await send(c, "/plugin:skill-name @연구원#1 @연구원#2", "1310.0", **ch)
    rows = agents_only()[-2:]
    check("skill may go to several agents, plugin names allowed", sorted(speakers(c.since(n))) == ["연구원#1", "연구원#2"] and all(r["prompt"] == "/plugin:skill-name" for r in rows))
    n = len(c.order)
    await send(c, "/code-review @리뷰어 개발자가 고친 부분만, @연구원 @개발자 의견 참고", "1330.0", **ch)
    check("mentions inside the argument stay and pick nobody", speakers(c.since(n)) == ["리뷰어"] and agents_only()[-1]["prompt"] == "/code-review 개발자가 고친 부분만, @연구원 @개발자 의견 참고")
    n = len(c.order)
    await send(c, "/git-commit-push @개발자 fix: 목록\n    - 항목\n        - 두  단계", "1331.0", **ch)
    check("argument whitespace kept as typed", agents_only()[-1]["prompt"] == "/git-commit-push fix: 목록\n    - 항목\n        - 두  단계")
    await send(c, "/git-commit-push @개발자 fix: a &amp; b &lt;x&gt; &amp;lt; <https://ex.com/a?b=1&amp;c=2|ex.com> <https://ex.com/p>", "1332.0", **ch)
    check("Slack escaping undone in the argument", agents_only()[-1]["prompt"] == "/git-commit-push fix: a & b <x> &lt; https://ex.com/a?b=1&c=2 https://ex.com/p")
    n = len(c.order)
    await send(c, "/skill-x @모두", "1333.0", channel="C5")
    check("@모두 right after the name runs every member", speakers(c.since(n)) == ["연구원"] and agents_only()[-1]["prompt"] == "/skill-x")
    n, k = len(c.order), len(agents_only())
    for raw in ["/clear @연구원", "/compact", "/model sonnet", "/effort high"]:
        await send(c, raw, "1340.0", **ch)
        check(f"{raw.split()[0]} is the workplace's own command, not a skill", "스레드 안에서" in c.posts[-1]["text"])
    check("those commands run no agent and are not recorded", len(agents_only()) == k and "1340.0" not in bot.STATE["threads"])
    slow = asyncio.create_task(send(c, "@연구원 VERYSLOW 오래", "1350.0", **ch))
    await asyncio.sleep(0.3)
    queued = asyncio.create_task(send(c, "/git-commit-push @개발자 대기 중 취소", "1350.1", thread="1350.0", **ch))
    await asyncio.sleep(0.2)
    k = len(agents_only())
    await send(c, "/stop", "1350.2", thread="1350.0", **ch)
    await slow
    await queued
    check("a skill cancelled while queued is recorded as not run", bot.STATE["threads"]["1350.0"][-1] == ["사용자", "(취소되어 실행되지 않은 명령. 누구에 대한 지시도 아님: `/git-commit-push 대기 중 취소`)"] and len(agents_only()) == k)
    n, k = len(c.order), len(agents_only())
    await send(c, "/", "1320.0", **ch)
    await send(c, "/ 이름없음", "1320.1", **ch)
    check("command without a name shows help and runs nothing", len(agents_only()) == k and all("사용법" in x["text"] for x in c.since(n)))
    check("help lists the new commands", all(w in bot.help_text() for w in ["/스킬이름", "/model", "/effort", "/compact", "/clear"]))


async def failures(c):
    n = len(c.order)
    real = bot.run_chain

    async def broken(*args):
        raise RuntimeError("깨짐")

    bot.run_chain = broken
    await bot.guarded({"user": "UME", "text": "@연구원 안녕", "channel": "CLEAD2", "ts": "990.0"}, c)
    bot.run_chain = real
    check("a crash in handling is reported in the thread", any("봇 오류" in x["text"] for x in c.since(n)))
    os.environ["SLACK_BOT_TOKEN"] = "xoxb-test"
    real_fetch = bot.fetch
    bot.fetch = lambda url: b"PNG" if "ok" in url else real_fetch(url)
    shot = {"id": "F1", "name": "../../shot.png", "url_private_download": "https://files.slack.com/ok"}
    bad = {"id": "F2", "name": "bad.png", "url_private_download": "https://evil.example.com/x"}
    (ROOT / "calls.jsonl").unlink()
    n = len(c.order)
    await send(c, "@연구원 이 화면 봐줘", "996.0", channel="CLEAD2", subtype="file_share", files=[shot, bad])
    row = calls()[-1]
    path = bot.INBOX / "996.0" / "F1_shot.png"
    check("message with an attachment is answered, then the lead gives the last answer", speakers(c.since(n)) == ["연구원", "기획자"])
    check("attachment saved inside the inbox, name sanitized", path.read_bytes() == b"PNG")
    check("agent is told the attachment path and may read the inbox", str(path) in row["prompt"] and row["args"][row["args"].index("--add-dir") + 1] == str(bot.INBOX))
    check("non-Slack file address refused and reported", any("받지 못함: bad.png" in x["text"] for x in c.since(n)))
    n = len(c.order)
    await send(c, "", "997.0", channel="CLEAD2", subtype="file_share", files=[shot])
    check("attachment without text still reaches the lead", speakers(c.since(n))[:1] == ["기획자"])
    n = len(c.order)
    await send(c, "채널 참여", "998.0", channel="CLEAD2", subtype="channel_join")
    check("other subtypes still ignored", not c.since(n))
    bot.fetch = real_fetch
    n = len(c.order)
    engine.HEARTBEAT = 0.3
    slow = asyncio.create_task(send(c, "@연구원 VERYSLOW 오래", "999.0", channel="CLEAD2"))
    await asyncio.sleep(1.0)
    check("silent turn shows elapsed time", any("초 경과" in t for ts in c.order[n:] for t in c.history[ts]))
    waiting = asyncio.create_task(send(c, "@연구원 대기하던 메시지", "999.05", thread="999.0", channel="CLEAD2"))
    await asyncio.sleep(0.2)
    t0 = time.monotonic()
    await send(c, "/stop", "999.1", thread="999.0", channel="CLEAD2")
    await slow
    await waiting
    engine.HEARTBEAT = 30
    check("message queued before the stop is cancelled but kept for context", speakers(c.since(n)).count("연구원") == 1 and bot.STATE["threads"]["999.0"][-1] == ["사용자", "@연구원 대기하던 메시지"])
    new = c.since(n)
    check("/stop kills the running turn at once", time.monotonic() - t0 < 3 and any("작업 1개를 끝냄" in x["text"] for x in new))
    check("killed turn is marked as stopped", any(x["text"] == "(중단됨)" for x in new))
    n = len(c.order)
    first = asyncio.create_task(send(c, "@연구원 SLOW 먼저", "995.0", channel="CLEAD2"))
    await asyncio.sleep(0.3)
    await send(c, "@연구원 다음", "995.1", thread="995.0", channel="CLEAD2")
    await first
    check("a message behind a running turn gets a waiting note", any("앞선 작업" in x["text"] for x in c.since(n)))
    check("queued message still answered", speakers(c.since(n)).count("연구원") == 2)


async def asking(c):
    n = len(c.order)
    await send(c, "@기획자 NEEDUSER", "996.0", channel="CLEAD2")
    text = c.since(n)[-1]["text"]
    check("ASK lines of the lead become notes under the reply", "ASK:" not in text and "_사용자 확인 필요: 색을 정해 주세요_" in text and "_사용자 확인 필요: 크기는?_" in text)
    log = next((ROOT / "logs" / "topic-ai").glob("*_996.0.md")).read_text(encoding="utf-8")
    check("the log keeps the activity type", re.search(r"### 기획자 \(.+\) \[확인 요청\]\n", log) and "### 사용자 (" in log)
    n = len(c.order)
    await send(c, "@연구원 NEEDUSER 다른 에이전트", "996.5", channel="CLEAD2")
    first = next(x for x in c.since(n) if x.get("username") == "연구원")
    check("ASK lines of another agent are no question to the user: the lead gets them", "사용자 확인 필요" not in first["text"] and "ASK:" not in first["text"] and "색을 정해 주세요" in first["text"] and "기획자에게 넘김" in first["text"])
    check("the lead speaks after another agent's ASK", "기획자" in speakers(c.since(n)))
    members = bot.members_of("CLEAD2")
    check("only the lead's prompt tells it to write ASK; others are told to hand the question to the lead", "ASK:" in bot.system_prompt("기획자", members) and "ASK:" not in bot.system_prompt("연구원", members).replace("ASK는 쓰지 않는다", "") and "ASK는 쓰지 않는다" in bot.system_prompt("연구원", members))
    check("a channel without the lead among its members keeps the ASK rule for everyone", "ASK:" in bot.system_prompt("연구원", ["연구원", "개발자"]) and "ASK는 쓰지 않는다" not in bot.system_prompt("연구원", ["연구원", "개발자"]))
    n = len(c.order)
    bot.STATE["channels"]["CNOLEAD"] = ["연구원", "리뷰어"]
    await send(c, "@연구원 NEEDUSER 기획자 없는 채널", "996.6", channel="CNOLEAD")
    check("with no lead in the channel an agent's ASK is still a question", "_사용자 확인 필요: 색을 정해 주세요_" in c.since(n)[-1]["text"])
    n = len(c.order)
    saved = engine.MAX_ROUNDS
    engine.MAX_ROUNDS = 1
    await send(c, "@연구원 NEEDUSER 마지막 단계", "996.7", channel="CLEAD2")
    engine.MAX_ROUNDS = saved
    check("a question passed in the last step still reaches the lead", speakers(c.since(n)) == ["연구원", "기획자"])
    n = len(c.order)
    await send(c, "@연구원 NEEDUSER NUMBERED", "996.8", channel="CLEAD2")
    check("the lead is handed the question once, however its handoffs are spelled", [x.split("#")[0] for x in speakers(c.since(n))].count("기획자") == 1)
    await send(c, "@연구원 그냥", "997.0", channel="CLEAD2")
    await send(c, "@연구원 BOOM", "998.0", channel="CLEAD2")
    kinds = [re.search(r"### 연구원 \(.+\) \[(.+)\]", next((ROOT / "logs" / "topic-ai").glob(f"*_{t}.md")).read_text(encoding="utf-8")).group(1) for t in ("997.0", "998.0")]
    check("replies without ASK are answers, failed runs are errors", kinds == ["최종 응답", "오류"])


async def main():
    c = FakeClient()
    await bot.start_approvals(c)
    for part in (basics, routing, handoffs, long_answers, folders, gui, editing, lead_and_copies, thread_options, usage, sessions, btw, skills, questions, plans, failures, asking):
        await part(c)
    body = next((ROOT / "logs" / "topic-ai").glob("*_400.0.md")).read_text(encoding="utf-8")
    check("log keeps speakers and the handoff note", all(s in body for s in ["### 사용자", "### 연구원", "### 리뷰어", "→ 리뷰어에게 넘김"]))
    state = json.loads((ROOT / "state.json").read_text(encoding="utf-8"))
    check("state persisted", state["channels"]["C1"][0] == "연구원" and "200.0|연구원" in state["sessions"])
    (ROOT / "state.json").write_text(json.dumps({"channels": {}, "sessions": {}, "threads": {}, "cursors": {}}))
    check("old state file gains the newer keys", all(bot.load_state()[k] == {} for k in ("cwd", "overrides")))
    formatting()
    check("no working note left behind", not any(x["text"] == "_작업 중..._" for x in c.posts))
    print("FAILED" if check.failed else "ALL PASSED")
    sys.exit(1 if check.failed else 0)


asyncio.run(main())
