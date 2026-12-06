"""The agents behind the web workplace: engine.py's turns and handoffs, driven without Slack.

A stand-in for the Slack client turns what engine.py and approvals.py post into state the pages show:
live text, cards that wait for a click, files, and the log. The process has its own state file and
approval socket, so the running Slack bot is not touched.
"""

import asyncio
import contextvars
import datetime as dt
import hashlib
import json
import re
import shutil
import time
import traceback
from pathlib import Path

from . import approvals
from . import sdk_run
from . import artifacts
from . import memory
from . import board
from . import engine as core
from . import runner
from . import redact
from . import skills
from . import store
from . import summary
from .activity import ERROR, ERROR_RE, HANDOFF_NOTE_RE, NOTICE, ORDER, handoff_names, summary_of
from .i18n import t
from .store import BASE, INBOX, PKG, LOG_DIR, MAX_ATTACHMENT, PLAN_RE, SKILL_RE, STATE, WORK_DIR, record, save_state

USER = "사용자"
TOPIC_RE = re.compile(r"[\w-]{1,40}")  # a topic is a folder of logs
ARCHIVE = "_archive"  # deleted topics are moved here, never removed
STEP_LIMIT = 2000  # characters kept of one thought, tool input or tool result
ASK_TOOLS = ("AskUserQuestion", "ExitPlanMode")
WRITERS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path", "write_file": "Path", "edit_file": "Path"}  # tool -> the input that names its file (the last two: agy's)
SECRET_RE = re.compile(  # file names never offered as artifacts, whatever folder they are in
    r"(^\.?env(\..*)?$|\.(pem|key|p12|pfx|jks|keystore|kdbx|asc|gpg)$|^id_[a-z0-9]+$|credential|secret|passw(or)?d|(^|[._-])tokens?([._-]|$)|wallet|cookies?\.)", re.IGNORECASE
)

# Two processes writing one state.json would overwrite each other: this one has a file of its own.
store.STATE_FILE = BASE / "web_state.json"
STATE.clear()
STATE.update(store.load_state())
G = STATE.setdefault("web", {})
G.setdefault("threads", {})  # thread id -> topic, for the sessions started here
G.setdefault("files", {})  # thread id -> files the agents uploaded: {"path", "entry": index of the reply it came with}
G.setdefault("titles", {})  # thread id -> title the user gave
G.setdefault("auto_titles", {})  # thread id -> title the cheap model gave from the first message; one the user gave wins
G.setdefault("digests", {})  # thread id -> {board.reply_key of a reply: its digest}; the replies before the last are shown by these
G.setdefault("names", {})  # topic (its log folder) -> the name it is shown by, when the user renamed it
G.setdefault("order", [])  # topic names in the order the user dragged them into
G.setdefault("imported", {})  # thread id -> length of its transcript when it was brought in from the Slack bot
G.setdefault("starred", [])  # ids of the sessions marked as favourites
G.setdefault("archived", [])  # ids of the sessions put away
G.setdefault("closed", {})  # thread id -> keys of the questions answered one by one or closed without an answer
G.setdefault("dismissed", {})  # thread id -> the closed keys that were closed without an answer
G.setdefault("targeted", {})  # thread id -> transcript indexes of the answers given to one question
if "read" not in G:  # thread id -> entries the user has seen; the sessions there before this was kept start as seen
    G["read"] = {thread: len(STATE["threads"].get(thread, [])) for thread in G["threads"]}
KEY_RE = re.compile(r"\d{1,6}:(m?\d{1,3}|s|e)")  # a waiting item: entry index, then which question of the entry
LIVE: dict[str, dict] = {}  # thread -> {agent: text written so far}, while its turn runs
STATUS: dict[tuple, str] = {}  # (thread, agent) -> the status line of its running turn ("작성 중..."), kept apart from its text
QUEUED: dict[str, list] = {}  # thread -> messages waiting behind a running turn
ANSWERING: dict[str, list] = {}  # thread -> the waiting messages that answer a question: its card is closed already
LATER: dict[str, list] = {}  # thread -> commands waiting for the work to reach a turn's end (/compact), shown with the queue
COMPACTING: dict[str, str] = {}  # thread -> the agent whose session is being compacted
BEHIND: dict[str, list] = {}  # thread -> the same waiting messages, with whether they can go on with the one before them
CARDS: dict[str, dict] = {}  # message ts -> a question, plan or permission request that waits for a click
ALLOWED: set[str] = set()  # runs the user allowed every tool for
TASKS: set[asyncio.Task] = set()
NAMING: set[asyncio.Task] = set()  # title calls of new sessions; kept apart from the turns
DIGESTING: dict[tuple, asyncio.Task] = {}  # (thread, reply key) -> its running digest call
UNDIGESTED: set[tuple] = set()  # (thread, reply key) whose digest call failed: the first line stays, no new call until a restart
DIGEST_SLOTS = asyncio.Semaphore(2)  # an old session looked at for the first time asks for many digests at once
TURN = contextvars.ContextVar("turn", default=None)  # (topic, thread, agent) of the turn this task runs
COMMAND = contextvars.ContextVar("command", default=False)  # this task runs a "/" command of the workplace: its answers are notes, not transcript
NOTES: dict[str, list] = {}  # thread -> (time, text, entries before it) of the last answers to commands; shown, never fed to the agents
BTW: dict[str, list] = {}  # thread -> its open side questions (/btw), shown in a panel of their own: {"time", "agent", "question", "answer"}, answer None while it is made. Memory only, never transcript
NOTES_KEPT = 5
REPLYING: set[tuple] = set()  # (thread, agent) whose running turn is writing a message with no tool call so far: its answer, shown as written
SINCE: dict[tuple, float] = {}  # (thread, agent) -> wall-clock second its running turn began: the pages count the elapsed time from it
STARTED: dict[tuple, str] = {}  # (thread, agent) -> session id its running turn announced
HALTED: dict[str, dict] = {}  # thread -> {agent: text it had written} for the turns an interruption is stopping
PROCS: dict[tuple, object] = {}  # (thread, agent) -> the claude process of its running turn
SIDE: dict[str, int] = {}  # thread -> lead turns started by an interruption, with what they hand on, still running
LEADING = contextvars.ContextVar("leading", default=False)  # this task runs the lead's turn after an interruption
STOPPED_TEXTS = ("(중단됨)", "(stopped)")  # what engine.run_claude gives back for a killed turn, in either language
HALT_MARK, CUT_MARK = "(끼어들기로 멈춤)", "(끼어들기)"  # written through t()
STOP_LINE_RE = re.compile(r"^STOP:\s*(.+?)\s*$", re.MULTILINE)
HALT_ORDER_EN = (
    "The agents above are still running. The lead decides for each one. Writing nothing leaves it running. "
    "To pass a new instruction after it ends, name it in HANDOFF (it gets it when its current turn ends). "
    "To stop it now and re-instruct it, write a 'STOP: name' line together with HANDOFF. To cancel, write only the 'STOP: name' line. "
    "When re-instructing, include 'first check the state of the work that was stopped midway, then continue' along with the changed instruction. "
    "A HANDOFF to an agent that is not running starts it right away, side by side."
)
HALT_ORDER = (
    "위 에이전트들은 지금도 계속 실행 중임. 진행 담당은 에이전트마다 정할 것. 아무것도 적지 않으면 그대로 둠. "
    "끝난 뒤 새 지시를 전달하려면 HANDOFF에 그 이름을 적을 것(지금 턴이 끝나면 이어서 받음). "
    "지금 멈추고 바뀐 지시로 다시 시키려면 'STOP: 이름' 줄과 HANDOFF를 함께 적을 것. 취소는 'STOP: 이름' 줄만 적을 것. "
    "다시 시킬 때는 '중간에 멈춘 작업의 상태를 먼저 확인한 뒤 이어서 할 것'과 바뀐 지시를 함께 적을 것. "
    "실행 중이 아닌 에이전트에게 HANDOFF하면 지금 바로 나란히 시작함."
)


def log_path(topic, thread):
    day = dt.datetime.fromtimestamp(float(thread)).strftime("%Y-%m-%d")
    return LOG_DIR / topic / f"{day}_{thread}.md"


def trace(topic, thread, item):
    """Append one step (thought, tool call, tool result, permission, end of a turn) next to the thread's log."""
    path = log_path(topic, thread)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.trace", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": dt.datetime.now().strftime("%H:%M"), **item}, ensure_ascii=False) + "\n")


def cut(value):
    text = redact.redact(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))  # before it is stored
    return text if len(text) <= STEP_LIMIT else text[:STEP_LIMIT] + "…"


def steps_of(event):
    """Trace items of one stream-json event of the main agent. A subagent's tool calls and results are marked "sub"; its thoughts are left out."""
    sub = bool(event.get("parent_tool_use_id"))
    if event.get("type") not in ("assistant", "user"):
        return []
    content = (event.get("message") or {}).get("content")
    items = []
    for block in content if isinstance(content, list) else []:
        if block.get("type") == "thinking" and block.get("thinking") and not sub:
            items.append({"type": "thought", "text": cut(block["thinking"])})
        elif block.get("type") == "tool_use":
            given = block.get("input") if isinstance(block.get("input"), dict) else {}
            wrote = given.get(WRITERS.get(block.get("name"), "")) or None  # the file a writing tool is about to make or change
            items.append({"type": "tool", "id": block.get("id"), "name": block.get("name"), "input": cut(given), **({"path": wrote} if isinstance(wrote, str) else {})})
        elif block.get("type") == "tool_result":
            items.append({"type": "result", "id": block.get("tool_use_id"), "text": cut(block.get("content") or ""), "error": bool(block.get("is_error"))})
    return [{**item, "sub": True} for item in items] if sub else items


class Traced:
    """A claude process whose output lines are also written to the trace. runner.read_stream reads it as the process."""

    def __init__(self, proc, turn, started=lambda: None):
        self.proc, self.turn, self.started = proc, turn, started  # started: called when the main agent begins a new message

    @property
    def stdout(self):
        return self.lines()

    async def lines(self):
        topic, thread, agent = self.turn
        writing = {}  # tool call id -> the file it writes, until its result says it did
        async for raw in self.proc.stdout:
            try:
                event = json.loads(raw)
                if isinstance(event, dict) and event.get("session_id"):  # known from the first line on: a turn that is
                    STARTED[(thread, agent)] = event["session_id"]  # stopped never reports it at its end
                replying(thread, agent, event)
                if isinstance(event, dict) and not event.get("parent_tool_use_id") and (event.get("event") or {}).get("type") == "message_start":
                    self.started()
                for item in steps_of(event):
                    trace(topic, thread, {"agent": agent, **item})
                    if item.get("sub"):  # shown among the steps, but not summarized and no file offered
                        continue
                    if store.base(agent) in store.SUMMARY_AGENTS:
                        summary.feed(thread, agent, item)
                    if item.get("path"):
                        writing[item["id"]] = item["path"]
                    elif item["type"] == "result" and not item["error"] and item["id"] in writing:  # written: show it at once
                        offer(thread, writing.pop(item["id"]), agent, None, [core.work_dir(topic, agent)])
            except Exception as exc:  # the trace must never fail a turn
                if not isinstance(exc, ValueError):
                    print(f"trace failed: {exc!r}", flush=True)
            yield raw

    async def wait(self):
        return await self.proc.wait()


def replying(thread, agent, event):
    """Follow whether the main agent's current message is text with no tool call yet: a tool call or a new message ends that."""
    if not isinstance(event, dict) or event.get("parent_tool_use_id"):
        return
    inner = (event.get("event") or {}) if event.get("type") == "stream_event" else {}
    tool = (inner.get("content_block") or {}).get("type") == "tool_use" or any(item["type"] == "tool" for item in steps_of(event))
    if inner.get("type") == "message_start" or tool:
        REPLYING.discard((thread, agent))
    elif (inner.get("delta") or {}).get("type") == "text_delta":
        REPLYING.add((thread, agent))


class WebClient:
    """Stands in for the Slack client: button messages go to CARDS, notices to the log. Live text goes to LIVE by live_updater, not through here."""

    def __init__(self):
        self.n, self.turns = 0, {}  # message ts -> (thread, agent)

    async def chat_postMessage(self, channel, thread_ts, text, username=None, blocks=None, **_):
        self.n += 1
        ts = str(self.n)
        if any(block.get("type") == "actions" for block in blocks or []):
            CARDS[ts] = {"thread": thread_ts, "topic": channel, "text": text, "blocks": blocks, "note": ""}
        elif username:
            self.turns[ts] = (thread_ts, username)
        elif not blocks and not text.startswith("_") and COMMAND.get():
            note(thread_ts, text)
        elif not blocks and not text.startswith("_"):  # a notice from the bot, such as an error
            record(channel, thread_ts, "봇", text, ERROR if ERROR_RE.match(text) else NOTICE)
        return {"ts": ts}

    async def chat_update(self, channel, ts, text, blocks=None, **_):
        if ts in CARDS:
            if blocks:
                CARDS[ts].update(blocks=blocks, note="")
            else:  # answered or cancelled
                del CARDS[ts]
            return
        thread, name = self.turns.get(ts, (None, None))
        if name in LIVE.get(thread, {}):
            LIVE[thread][name] = text
        else:  # the reply is in the log by now
            self.turns.pop(ts, None)

    async def chat_delete(self, channel, ts):
        self.turns.pop(ts, None)

    async def files_upload_v2(self, channel, thread_ts, file, **_):
        """core.upload_files has checked the folder by now. The file goes under the reply of the agent that named it."""
        turn, transcript = TURN.get(), STATE["threads"].get(thread_ts, [])
        entry = max((i for i, (speaker, _) in enumerate(transcript) if turn and speaker == turn[2]), default=None)
        if not offer(thread_ts, file, turn[2] if turn else None, entry):
            record(channel, thread_ts, "봇", t("산출물 등록 거부 (봇 폴더 안이거나 비밀 파일로 보이는 이름): {name}", name=Path(file).name), NOTICE)

    async def conversations_info(self, channel):
        return {"channel": {"name": channel}}  # a topic is named by its log folder


def note(thread, text):
    at = len(STATE["threads"].get(thread, []))  # the entries before it: the page shows it there, not always at the bottom
    NOTES[thread] = [*NOTES.get(thread, []), (dt.datetime.now().strftime("%H:%M"), text, at)][-NOTES_KEPT:]


def hidden(path):
    """A hidden folder other than .claude on the way to path. The data folder (~/.agent-dashboard) itself does not count."""
    work = WORK_DIR.resolve()
    parts = path.relative_to(work).parts if path.is_relative_to(work) else path.parts
    return any(part.startswith(".") and part != ".claude" for part in parts)


def versioned(files):
    """files with a version number on the ones whose path was offered with different content more than once."""
    seen = {}
    for info in files:
        seen[info["source"]] = seen.get(info["source"], 0) + 1
        info["version"] = seen[info["source"]]
    return [{**info, "version": info["version"] if seen[info["source"]] > 1 else 0} for info in files]


def versions_dir(thread):
    return BASE / "versions" / re.sub(r"[^\w.-]", "_", thread)


def snapshot(thread, path, digest):
    """A copy of the file as it is now, under the data folder by thread and content hash, with the file's own name."""
    copy = versions_dir(thread) / digest / path.name
    if not copy.is_file():
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)
    return copy


def offer(thread, file, agent, entry, roots=None):
    """Register a file of a session so the pages can show it. Returns False when it is refused.

    Pages serve registered files only, by number. Refused: the bot's own folder (its tokens live there; work/
    is the agents'), names that look like secrets, hidden folders other than .claude, and, when roots are given
    (a file a tool wrote, which nobody checked yet), anything outside them, the work folder and the upload folders.
    entry is the index of the message it goes under; None while the agent's turn is still running.
    """
    path = Path(file).expanduser().resolve()
    inside = roots is None or any(path.is_relative_to(Path(root).resolve()) for root in (*roots, WORK_DIR, *store.UPLOAD_DIRS))
    own = (path.is_relative_to(BASE) and not path.is_relative_to(WORK_DIR.resolve())) or path.is_relative_to(PKG)
    if not path.is_file() or not inside or hidden(path) or SECRET_RE.search(path.name) or own:
        return False
    files = G["files"].setdefault(thread, [])
    digest, snap = hashlib.sha256(path.read_bytes()).hexdigest()[:16], None
    latest = next((item for item in reversed(files) if isinstance(item, dict) and item["path"] == str(path)), None)
    if latest and latest.get("sha") == digest:  # same content written again: one button, under the latest message that touched it
        latest.update(entry=entry, agent=agent)
    elif latest and latest["entry"] is None and latest["agent"] == agent:  # rewritten inside the turn that made it: one version
        latest.update(sha=digest, snap=str(snapshot(thread, path, digest)))
    else:  # new content under the same name: a version of its own, so the messages before it keep what they came with
        files.append({"path": str(path), "entry": entry, "agent": agent, "sha": digest, "snap": str(snapshot(thread, path, digest))})
    save_state()
    return True


CLIENT = WebClient()
_agent_turn, _read_stream, _decide = core.agent_turn, runner.read_stream, approvals.decide


async def live_turn(client, channel, thread, name, *args, **kwargs):
    """core.agent_turn, with the agent listed as working for as long as its reply is not in the log.

    An agent already running in this session (in another chain) takes the turn once its running turn is over.
    """
    await gone(thread, name)
    LIVE.setdefault(thread, {})[name] = ""
    SINCE[(thread, name)] = time.time()
    TURN.set((channel, thread, name))
    watching = asyncio.create_task(summary.watch(thread, name, lambda: LIVE.get(thread, {}).get(name, ""))) if store.base(name) in store.SUMMARY_AGENTS else None
    try:
        return await _agent_turn(client, channel, thread, name, *args, **kwargs)
    finally:
        if watching:
            watching.cancel()
            summary.clear(thread, name)
        LIVE[thread].pop(name, None)
        STATUS.pop((thread, name), None)
        SINCE.pop((thread, name), None)
        REPLYING.discard((thread, name))
        PROCS.pop((thread, name), None)
        began = STARTED.pop((thread, name), None)
        if began and not STATE["sessions"].get(f"{thread}|{name}"):  # stopped in its first turn: keep the session it had opened
            STATE["sessions"][f"{thread}|{name}"] = began
            save_state()
        ALLOWED.difference_update({run for run in ALLOWED if run.startswith(f"{thread}|{name}|")})  # 'allow all' ends with the turn


async def traced_stream(proc, progress):
    if TURN.get():
        _, thread, name = TURN.get()
        PROCS[(thread, name)] = proc
        if name in HALTED.get(thread, {}):  # stopped while its process was being created
            runner.kill(proc)
    if not TURN.get():
        return await _read_stream(proc, progress)
    said = {"before": "", "now": ""}  # read_stream starts its text again at each message: the messages before it are kept here

    def started():
        said.update(before="\n\n".join(part for part in (said["before"], said["now"]) if part), now="")

    async def kept(text, tool):
        said["now"] = text
        await progress("\n\n".join(part for part in (said["before"], text) if part), tool)

    result, junk = await _read_stream(Traced(proc, TURN.get(), started), kept)
    if result and not result.get("is_error") and said["before"]:  # the result holds the last message only: the reply keeps the ones before it
        last, before = (result.get("result") or "").strip(), said["before"].strip()
        if not said["now"].strip() and before.endswith(last):  # the last message wrote nothing: the result repeats the end of the text before, kept once with its control lines
            whole = uncontrolled(before[: len(before) - len(last)]) + last
        else:
            whole = "\n\n".join(part for part in (uncontrolled(before).strip(), last) if part)
        result = {**result, "result": whole}
        core.MESSAGE_START[(thread, name)] = len(whole) - len(last)  # the end block of the reply is the last message's (controls)
    return result, junk


def uncontrolled(text):
    """text without its UPLOAD and STOP lines: the ones before the last message are not orders. HANDOFF and ASK lines stay:
    away from the end of the reply, the harness asks the agent about them (engine.confirm_orders)."""
    rules = (store.UPLOAD_RE, STOP_LINE_RE)
    return "\n".join(line for line in text.split("\n") if not any(rule.fullmatch(line) for rule in rules))


def live_updater(client, channel, thread, ts, look):
    """core.live_updater for the page: the text goes to LIVE whole and as written, the status line to STATUS apart from it.

    Slack's version splits the text into messages and appends the status line to it; neither is wanted here.
    """
    name, began, last = client.turns.get(ts, (None, None))[1], time.monotonic(), [time.monotonic()]

    async def heartbeat():
        while True:
            await asyncio.sleep(core.HEARTBEAT)
            if time.monotonic() - last[0] >= core.HEARTBEAT and name in LIVE.get(thread, {}):
                took = int(time.monotonic() - began)
                STATUS[(thread, name)] = t("_작업 중... {m}분 {s}초 경과_", m=took // 60, s=took % 60).strip("_")

    async def progress(text, tool, status=None):
        last[0] = time.monotonic()
        if name in LIVE.get(thread, {}):
            LIVE[thread][name] = text
            STATUS[(thread, name)] = (status or (t("_{tool} 사용 중..._", tool=tool) if tool else t("_작성 중..._"))).strip("_")

    return progress, [ts], heartbeat


def recorded(channel_name, thread, speaker, text, kind=None):
    """store.record, closing the live text of the speaker and marking in the trace which entry its steps led to."""
    LIVE.get(thread, {}).pop(speaker, None)
    if speaker in HALTED.get(thread, {}):
        written = HALTED[thread].pop(speaker)
        if not HALTED[thread]:
            del HALTED[thread]
        if text in STOPPED_TEXTS or text.startswith(("(실행 오류", "(run error")):  # its process was killed: keep what it had written, if anything yet
            text, kind = f"{t(HALT_MARK)}\n\n{written}".strip(), NOTICE
    elif LEADING.get() and STOP_LINE_RE.search(text):  # the lead's answer to an interruption: whom to stop now
        for name in [n for line in STOP_LINE_RE.findall(text) for n in re.split(r"[,\s@]+", line) if n]:
            if name != speaker:
                halt(thread, name)
        text = re.sub(r"\n{3,}", "\n\n", STOP_LINE_RE.sub("", text)).strip()
    if speaker not in (USER, "봇"):
        index = len(STATE["threads"].get(thread, []))
        trace(channel_name, thread, {"agent": speaker, "type": "reply", "entry": index})
        for item in G["files"].get(thread, []):  # what the agent wrote during the turn goes under this reply
            if isinstance(item, dict) and item.get("agent") == speaker and item["entry"] is None:
                item["entry"] = index
    record(channel_name, thread, speaker, text, kind)
    if speaker not in (USER, "봇"):  # made now, so it is there once the next reply comes; read back as the board reads it, so the keys agree
        entry = board.classify(board.parse(log_path(channel_name, thread).read_text(encoding="utf-8"))[-1])
        if board.is_reply(entry):
            digest_replies(thread, [entry["text"]])


def digest_replies(thread, texts):
    """Ask the cheap model for the digests of these replies, beside the turns. Runs on the event loop."""
    for text in texts:
        key = board.reply_key(text)
        if key in G["digests"].get(thread, {}) or (thread, key) in DIGESTING or (thread, key) in UNDIGESTED:
            continue
        DIGESTING[(thread, key)] = asyncio.create_task(make_digest(thread, key, text))


async def make_digest(thread, key, text):
    """One reply's digest, kept with the web state. A failed call leaves the reply's first line."""
    try:
        async with DIGEST_SLOTS:
            made = await summary.reply(text)
    finally:
        DIGESTING.pop((thread, key), None)
    if not made:
        UNDIGESTED.add((thread, key))
        return
    G["digests"].setdefault(thread, {})[key] = made
    save_state()


async def decide(client, request, render, look=None, noted=None):
    """approvals.decide for questions/plans, auto-allow inside the work folder, and a permission card for the rest."""
    tool, run, uid = request.get("tool_name"), request.get("run"), request.get("tool_use_id")
    if refused := core.lead_only(request):
        return refused
    if tool in ASK_TOOLS:
        return await _decide(client, request, render, look, noted)
    if run in approvals.REJECTED:
        return {"behavior": "deny", "message": t("사용자가 계획을 거부함. 구현하지 말고, 무엇을 바꿀지 사용자에게 물을 것.")}
    allow = {"behavior": "allow", "updatedInput": request.get("input") or {}}
    if run in ALLOWED or approvals.after_plan(request) is None:
        return allow
    topic, thread, agent = request.get("channel"), request.get("thread"), request.get("agent")
    section = {"type": "section", "text": {"type": "mrkdwn", "text": t("{agent}: {tool} 실행 허용 요청", agent=agent, tool=tool) + f"\n{cut(request.get('input') or {})}"}}
    buttons = [approvals._button("perm_allow", t("허용"), "allow", "primary"), approvals._button("perm_all", t("이 작업 동안 모두 허용"), "all"), approvals._button("perm_deny", t("거부"), "deny", "danger")]
    note = await client.chat_postMessage(channel=topic, thread_ts=thread, text=t("권한 요청"), blocks=[section, {"type": "actions", "block_id": f"{uid}|perm", "elements": buttons}])
    pending = approvals.PENDING[uid] = approvals.Pending(request, note["ts"])
    try:
        outcome = await pending.done
    finally:
        approvals.PENDING.pop(uid, None)
        await client.chat_update(channel=topic, ts=pending.ts, text="", blocks=[])
    if outcome is approvals.CANCELLED:
        return {"behavior": "deny", "message": t("사용자가 작업을 중단함.")}
    if outcome == "all":
        ALLOWED.add(run)
    trace(topic, thread, {"agent": agent, "type": "permission", "name": tool, "text": t({"allow": "허용", "all": "이 작업 동안 모두 허용", "deny": "거부"}[outcome])})
    return allow if outcome != "deny" else {"behavior": "deny", "message": t("사용자가 이 도구 실행을 거부함. 다른 방법을 쓰거나 사용자에게 글로 물을 것.")}


core.agent_turn, runner.read_stream, core.record, approvals.decide = live_turn, traced_stream, recorded, decide
core.live_updater = live_updater
core.stopped = lambda thread, name: thread in core.STOPPED or name in HALTED.get(thread, {})  # one agent stopped by an interruption too
core.users_waiting = lambda thread: bool(QUEUED.get(thread) or LATER.get(thread))  # a message sent while a chain runs goes after the running turn, before the handoffs left


async def press(thread, ts, pressed, checks):
    """A click on a card of a session. pressed: 'block_id|action_id|value'; checks: block_id -> ticked values of its checkboxes."""
    card = CARDS.get(ts)
    if card is None or card["thread"] != thread:
        return
    try:
        block_id, action_id, value = pressed.rsplit("|", 2)
        uid = block_id.split("|")[0]
        pending = approvals.PENDING.get(uid)
        if card is None or pending is None or pending.ts != ts or pending.done.done():
            return
        if action_id.startswith("perm_"):
            return pending.done.set_result(value if value in ("allow", "all", "deny") else "deny")
        for checked_block, values in checks.items():
            if checked_block.split("|")[0] == uid:
                await approvals.click(CLIENT, {"block_id": checked_block, "action_id": "ask_check", "selected_options": [{"value": v} for v in values]})
        note = await approvals.click(CLIENT, {"block_id": block_id, "action_id": action_id, "value": value})
        if note and ts in CARDS:
            CARDS[ts]["note"] = note
    except (ValueError, IndexError, KeyError) as exc:  # a form that does not match the card
        print(f"card click ignored: {exc!r}", flush=True)


def save_attachments(thread, files):
    """Save uploaded files under INBOX/thread. files: (name, bytes). Returns (paths, notes)."""
    saved, failed = [], []
    for name, data in files:
        name = Path(name or "file").name
        if len(data) > MAX_ATTACHMENT:
            failed.append(t("{name} (20MB 초과)", name=name))
            continue
        path = INBOX / thread / f"{time.time_ns()}_{name}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        saved.append(path)
    return saved, failed


def addressed(body, members):
    """Who a message of the user calls: @모두, the agents it names, or else the lead."""
    if re.search(r"@(모두|all)(?!\w)", body):
        return list(members)
    return core.called_in(body, members) or [store.LEAD if store.LEAD in members else members[0]]


def followers(thread, stops):
    """Take the plain messages waiting right behind the one that runs now, so they all go in one turn.

    Only those sent before the same stop as that one: a message sent after a stop is not cancelled with the batch.
    """
    queue, taken = BEHIND.get(thread, []), []
    while queue and queue[0]["plain"] and queue[0]["stops"] == stops:
        entry = queue.pop(0)
        entry["taken"] = True
        QUEUED[thread].remove(entry["text"])
        taken.append(entry["text"])
    return taken


async def say(thread, topic, text, answers=None, attached=()):
    """One message of the user."""
    try:
        plan = PLAN_RE.fullmatch(text)
        body = plan.group(1).strip() if plan else text
        found = skills.kind(body)  # "/name" as typed after the menu
        body = body.strip() if found else body
        skill = SKILL_RE.fullmatch(body) if found == "skill" else None
        if found == "command":
            COMMAND.set(True)  # neither the command nor its answer belongs to what the agents read
            words = body.split()
            if words[0] == "/cwd" and len(words) > 1 and words[1] != "reset":  # the same limits as in the topic's settings
                problem = refused_folder(" ".join(words[1:]))
                if problem:
                    return note(thread, problem)
            if words[0] == "/compact":
                return await compact_later(thread, topic, body, words[1:])
            return await core.command(CLIENT, topic, thread, body, True)
        members, stops, waiting = core.members_of(topic), core.STOPS.get(thread, 0), working(thread)
        if waiting:
            QUEUED.setdefault(thread, []).append(text)
            if answers:  # the card closes now, not when the queue reaches it: else the user answers it again
                for key in answers:
                    close(thread, key)
                ANSWERING.setdefault(thread, []).append(text)
            mine = {"text": text, "plain": not (plan or skill or answers or attached), "taken": False, "stops": stops}
            BEHIND.setdefault(thread, []).append(mine)
        async with core.LOCKS.setdefault(thread, asyncio.Lock()):
            while SIDE.get(thread):  # what an interruption started runs outside the lock: wait for it as well
                await asyncio.sleep(0.1)
            if waiting:
                if mine["taken"]:  # already passed on together with an earlier waiting message
                    if text in ANSWERING.get(thread, []):
                        ANSWERING[thread].remove(text)
                    return
                QUEUED[thread].remove(text)
                BEHIND[thread].remove(mine)
                if text in ANSWERING.get(thread, []):
                    ANSWERING[thread].remove(text)
            more = followers(thread, stops) if waiting and mine["plain"] else []
            called, slash = addressed(body, members), None
            if skill:
                slash, called = core.parse_skill(body, members)
                called = called or addressed("", members)
            for later in more:
                called += [name for name in addressed(later, members) if name not in called]
            if slash:  # kept as it was typed; the note keeps the other agents from reading it as an order to them
                text = f"{slash}\n\n" + t("({names}에게 직접 실행시킨 명령. 다른 에이전트에 대한 지시가 아님)", names=", ".join(called))
            if answers:  # answers to some questions (their keys): the others of that message stay open
                G["targeted"].setdefault(thread, []).append(len(STATE["threads"].get(thread, [])))
                for key in answers:
                    close(thread, key)
            for path in attached:  # what the user attached goes under this message
                offer(thread, path, USER, len(STATE["threads"].get(thread, [])))
            record(topic, thread, USER, text, ORDER)
            for later in more:
                record(topic, thread, USER, later, ORDER)
            if core.STOPS.get(thread, 0) != stops:  # stopped while waiting: kept for context, nothing runs
                return
            await core.run_chain(CLIENT, topic, thread, called, members, slash, bool(plan))
    except Exception as exc:
        traceback.print_exc()
        record(topic, thread, "봇", t("(봇 오류: {why})", why=repr(exc)), ERROR)
        held = core.HELD.pop(thread, {})  # the chain they waited for never ended: else the next message, maybe hours later, would wake them
        if held:
            record(topic, thread, "봇", t("(보관한 넘김 취소: {names})", names=", ".join(held)), NOTICE)


async def submit(thread, topic, text, files=(), answers=None, attached=()):
    """Register the session and start the work. Returns once the message is in the log or in the queue.

    attached: paths of files the user attached before, already saved: an edited message keeps its files.
    """
    if text.split(maxsplit=1)[:1] == ["/btw"] and not files:  # a side question: the panel opens now, beside the work and its queue
        return ask_btw(thread, topic, text.strip())
    if thread not in G["threads"]:
        G["threads"][thread] = topic
        save_state()
        named = asyncio.create_task(name_session(thread, text))  # beside the turn: the turn does not wait for it
        NAMING.add(named)
        named.add_done_callback(NAMING.discard)
    saved, failed = save_attachments(thread, files)
    saved = [*attached, *saved]
    if saved:
        text += "\n\n" + t("첨부 파일 (Read 도구로 열어 볼 것):") + "\n" + "\n".join(f"- {p}" for p in saved)
    if failed:
        text += "\n\n" + t("(받지 못한 첨부: {names})", names=", ".join(failed))
    task = asyncio.create_task(say(thread, topic, text.strip(), answers, saved))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)
    await asyncio.sleep(0)


async def name_session(thread, text):
    """Ask the cheap model for a short title of a new session. A failed call leaves the first message as the title."""
    named = await summary.title(text)
    if named:
        G["auto_titles"][thread] = named
        save_state()


def halt_note(thread, names):
    """Who is running, and what each had been given to do: what the lead needs to decide about each."""
    transcript, lines = STATE["threads"].get(thread, []), []
    for name in names:
        giver, task = USER, next((text for speaker, text in reversed(transcript) if speaker == USER), "")
        for speaker, text in reversed(transcript):
            handed = HANDOFF_NOTE_RE.search(text)
            if handed and name in [target.strip() for target in handoff_names(handed).split(",")]:
                giver, task = speaker, HANDOFF_NOTE_RE.sub("", text)
                break
        lines.append("- " + t('{name}: {giver}에게서 받은 일("{task}")을 하는 중', name=name, giver=giver, task=summary_of(task)))
    return t("끼어들기 시점에 실행 중인 작업:") + "\n" + "\n".join(lines)


def halt(thread, name):
    """Stop the running turn of one agent. What it had written is kept in the log as a notice."""
    if name not in LIVE.get(thread, {}):
        return False
    HALTED.setdefault(thread, {})[name] = LIVE[thread][name].strip()  # the status line is kept apart, in STATUS
    if (thread, name) in PROCS:
        runner.kill(PROCS[(thread, name)])
    return True


async def rewind_files(thread, topic, index):
    """The files of the thread back to before message index of the user: what came of it is a note on the page."""
    note(thread, t("진행 중인 작업이 있음. 끝난 뒤 다시 시도할 것.") if working(thread) else await sdk_run.rewind_files(thread, topic, index))


async def gone(thread, name):
    """Wait until the running turn of an agent is over."""
    while name in LIVE.get(thread, {}):
        await asyncio.sleep(0.1)


def working(thread):
    return core.busy(thread) or bool(SIDE.get(thread))


async def side_chain(thread, topic, lead, members, plan):
    """The lead's turn after an interruption, beside whatever runs, then what it hands on.

    An agent it hands to that is running gets the order once its turn is over; the others start now.
    Messages sent meanwhile wait for this too (say).
    """
    SIDE[thread] = SIDE.get(thread, 0) + 1
    stops = core.STOPS.get(thread, 0)
    try:
        while COMPACTING.get(thread):  # a compaction holds the session: two runs must never resume it at once
            await asyncio.sleep(0.1)
        if core.STOPS.get(thread, 0) != stops:
            return
        LEADING.set(True)
        handed = await live_turn(CLIENT, topic, thread, lead, members, None, plan)
        LEADING.set(False)
        if core.STOPS.get(thread, 0) != stops:
            return
        if handed:  # an agent that still runs takes its turn once the running one is over (live_turn)
            await core.run_chain(CLIENT, topic, thread, handed, members)
    except Exception as exc:
        traceback.print_exc()
        record(topic, thread, "봇", t("(봇 오류: {why})", why=repr(exc)), ERROR)
    finally:
        SIDE[thread] -= 1


async def interrupt(thread, topic, text, files=()):
    """Hand the user's new order to the lead at once. The other agents go on until the lead decides otherwise.

    Only a running turn of the lead is stopped. The lead is told who runs and what each was given to do, and
    can stop one now, give it the order after its turn, or leave it. With nothing running it is a plain message.
    """
    if not working(thread):
        return await submit(thread, topic, text, files)
    plan, text = PLAN_RE.fullmatch(text), text.removeprefix("/plan ")  # 'plan first' applies to the lead's turn
    members = core.members_of(topic)
    lead = store.LEAD if store.LEAD in members else members[0]
    if halt(thread, lead):  # the lead was running: its turn is the one the interruption stops, and its notice comes first
        await gone(thread, lead)
    others = [name for name in LIVE.get(thread, {}) if name != lead]
    halt_order = HALT_ORDER_EN if store.LANG == "en" else HALT_ORDER
    order = f"{t(CUT_MARK)} {text}\n\n{halt_note(thread, others)}\n\n{halt_order}" if others else f"{t(CUT_MARK)} {text}"
    saved, failed = save_attachments(thread, files)
    if saved:
        order += "\n\n" + t("첨부 파일 (Read 도구로 열어 볼 것):") + "\n" + "\n".join(f"- {p}" for p in saved)
    if failed:
        order += "\n\n" + t("(받지 못한 첨부: {names})", names=", ".join(failed))
    for path in saved:
        offer(thread, path, USER, len(STATE["threads"].get(thread, [])))
    record(topic, thread, USER, order, ORDER)
    print(f"interrupt in {thread}: lead {lead} runs beside {others}", flush=True)
    task = asyncio.create_task(side_chain(thread, topic, lead, members, bool(plan)))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)
    await asyncio.sleep(0)


async def stop(thread):
    return core.stop_thread(thread)


async def set_options(thread, model, effort):
    """Per-session model and effort. An empty value drops the choice. Returns what core.cmd_option answered."""
    return [core.cmd_option(thread, key, [value or store.RESET[0]]) for key, value in (("model", model), ("effort", effort))]


async def compact(thread, topic, name):
    task = asyncio.create_task(say(thread, topic, f"/compact {name}"))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)


def topics():
    """Topics in the order the user gave them; the ones never placed follow by name."""
    names = sorted(p.name for p in LOG_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")) if LOG_DIR.is_dir() else []
    placed = {name: n for n, name in enumerate(G["order"])}
    return sorted(names, key=lambda name: (placed.get(name, len(placed)), name))


async def set_order(names):
    """Keep the order of the topics. Names that are no topic are dropped; topics left out keep their place after the rest."""
    known = topics()
    G["order"] = list(dict.fromkeys(name for name in names if name in known))
    save_state()


async def set_topic(topic, agents, cwd):
    """Agents and work folder of a topic. Returns the notes of what was refused."""
    notes = []
    chosen = [a for a in agents if a in store.AGENTS]
    if chosen:
        core.cmd_assign(topic, chosen)
    else:
        STATE["channels"].pop(topic, None)  # no choice: every agent
        save_state()
    problem = refused_folder(cwd) if cwd else None
    answer = problem or core.cmd_cwd(topic, [cwd] if cwd else ["reset"])
    if problem or answer.startswith((t("폴더가 없음: `{path}`", path="").split("`")[0])):
        notes.append(answer)
    return notes


def refused_folder(folder):
    """Why a folder may not be a topic's work folder, or None. A work folder is also where files may be shown from.

    Refused: a folder that holds the home folder or the bot's own folder (so "/" and the home folder itself),
    the bot's folder apart from work/, and hidden folders: together these keep tokens and keys out of reach.
    """
    path, home, own = Path(folder).expanduser().resolve(), Path.home().resolve(), BASE.resolve()
    if home.is_relative_to(path) or own.is_relative_to(path) or PKG.is_relative_to(path):
        return t("작업 폴더로 쓸 수 없음 (홈 폴더나 봇 폴더를 통째로 포함함): `{path}`", path=path)
    if (path.is_relative_to(own) and not path.is_relative_to(WORK_DIR.resolve())) or path.is_relative_to(PKG):
        return t("작업 폴더로 쓸 수 없음 (봇 폴더 안): `{path}`", path=path)
    if hidden(path):
        return t("작업 폴더로 쓸 수 없음 (숨김 폴더): `{path}`", path=path)
    return None


async def create_topic(name):
    shown = {other.casefold() for t in topics() for other in (t, G["names"].get(t, t))}
    if not TOPIC_RE.fullmatch(name) or name.startswith("_") or name.casefold() in shown:
        return False
    (LOG_DIR / name).mkdir(parents=True, exist_ok=True)
    return True


async def delete_topic(name):
    """Move the topic's logs to the archive folder. Returns a note when it cannot be done."""
    if name not in topics():
        return t("없는 주제")
    if any(core.busy(thread) for thread, topic in G["threads"].items() if topic == name):
        return t("진행 중인 세션이 있음. 중단한 뒤 다시 시도할 것.")
    target = LOG_DIR / ARCHIVE / f"{name}_{dt.datetime.now():%Y%m%d-%H%M%S}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(LOG_DIR / name), str(target))
    memory.archive(name)
    for thread in [key for key, topic in G["threads"].items() if topic == name]:
        del G["threads"][thread]
        G["files"].pop(thread, None)
        shutil.rmtree(versions_dir(thread), ignore_errors=True)
        G["digests"].pop(thread, None)
    STATE["channels"].pop(name, None)
    STATE["cwd"].pop(name, None)
    G["names"].pop(name, None)
    save_state()
    return None


def view(thread):
    """What the pages need about a session beyond its log. Called from HTTP threads: copies only."""
    cards = [(ts, dict(card)) for ts, card in list(CARDS.items()) if card["thread"] == thread]
    sessions = [key.split("|", 1)[1] for key in list(STATE["sessions"]) if key.startswith(f"{thread}|")]
    return {
        "live": dict(LIVE.get(thread, {})), "status": {agent: line for (t, agent), line in list(STATUS.items()) if t == thread}, "since": {agent: at for (t, agent), at in list(SINCE.items()) if t == thread}, "summary": {agent: text for (t, agent), text in list(summary.SUMMARY.items()) if t == thread}, "queued": list(QUEUED.get(thread, [])) + list(LATER.get(thread, [])), "compacting": COMPACTING.get(thread), "answering": list(ANSWERING.get(thread, [])), "replying": [agent for (t, agent) in list(REPLYING) if t == thread], "cards": cards,
        "imported": thread in G.get("imported", {}), "notes": list(NOTES.get(thread, [])), "btw": [dict(item) for item in BTW.get(thread, [])], "files": versioned([artifacts.describe(n, item) for n, item in enumerate(list(G["files"].get(thread, [])))]), "options": dict(STATE["overrides"].get(thread, {})), "sessions": sessions,
    }


def is_command(text):
    """True for a command of the workplace that is not a plan request: those have no place to answer in a new session."""
    return skills.kind(text) == "command" and not PLAN_RE.fullmatch(text.strip())


def meta():
    closed = {thread: set(keys) for thread, keys in list(G["closed"].items())}
    targeted = {thread: set(indexes) for thread, indexes in list(G["targeted"].items())}
    dismissed = {thread: set(keys) for thread, keys in list(G["dismissed"].items())}
    return {"titles": dict(G["titles"]), "auto_titles": dict(G["auto_titles"]), "digests": {thread: dict(made) for thread, made in list(G["digests"].items())}, "archived": set(G["archived"]), "starred": set(G["starred"]), "closed": closed, "targeted": targeted, "dismissed": dismissed, "read": dict(G["read"])}


async def mark_seen(thread, count):
    """seen() run on the event loop, for the HTTP threads."""
    seen(thread, count)


def seen(thread, count):
    """The user has looked at the first count entries of a session. Kept in the state file."""
    if count > G["read"].get(thread, 0):
        G["read"][thread] = count
        save_state()


def close(thread, key):
    if KEY_RE.fullmatch(key) and key not in G["closed"].setdefault(thread, []):
        G["closed"][thread].append(key)
        save_state()


async def compact_later(thread, topic, body, args):
    """/compact: not refused while agents work. It waits, shown as waiting, takes the next turn's end (core.users_waiting),
    and the handoffs held for it go on afterwards."""
    name, problem = core.compact_target(topic, thread, args)
    if problem:
        return await core.say(CLIENT, topic, thread, problem)
    stops = core.STOPS.get(thread, 0)
    LATER.setdefault(thread, []).append(body)
    try:
        async with core.LOCKS.setdefault(thread, asyncio.Lock()):
            while SIDE.get(thread):  # a chain started by an interruption runs outside the lock: wait for it as well
                await asyncio.sleep(0.1)
            LATER[thread].remove(body)
            if core.STOPS.get(thread, 0) != stops:  # stopped while waiting: nothing runs
                return
            COMPACTING[thread] = name
            try:
                await core.say(CLIENT, topic, thread, await core.compact_session(CLIENT, topic, thread, name))
            finally:
                COMPACTING.pop(thread, None)
            held = core.resume(thread)
            if held:
                COMMAND.set(False)  # the handoffs are agents' turns again: their answers go to the transcript
                await core.run_chain(CLIENT, topic, thread, held, core.members_of(topic))
    finally:
        if body in LATER.get(thread, []):
            LATER[thread].remove(body)


def ask_btw(thread, topic, text):
    """Open the side panel with the question at once; the answer fills it when it comes."""
    name, question = core.btw_target(topic, text)
    item = {"time": dt.datetime.now().strftime("%H:%M"), "started": time.time(), "agent": name, "question": question or text, "answer": None if question else core.btw_usage(), "partial": ""}
    BTW[thread] = [*BTW.get(thread, []), item]
    if question:
        task = asyncio.create_task(answer_btw(thread, topic, item))
        TASKS.add(task)
        task.add_done_callback(TASKS.discard)


async def answer_btw(thread, topic, item):
    async def written(text, tool):  # what is written so far shows in the panel while the answer is made
        item["partial"] = text

    try:
        item["answer"] = await core.btw_reply(topic, thread, item["agent"], item["question"], written)
    except Exception as exc:
        traceback.print_exc()
        item["answer"] = t("(봇 오류: {why})", why=repr(exc))


async def close_btw(thread):
    """The side panel's x: its questions go. An answer still on its way lands nowhere."""
    BTW.pop(thread, None)


async def dismiss(thread, key):
    """Close a waiting item without an answer. Kept in the state file, so it stays closed after a restart."""
    if KEY_RE.fullmatch(key) and key not in G["dismissed"].setdefault(thread, []):
        G["dismissed"][thread].append(key)
    close(thread, key)


async def reopen(thread, key):
    """Undo closing a question."""
    for kept in (G["closed"], G["dismissed"]):
        if key in kept.get(thread, []):
            kept[thread].remove(key)
    save_state()


async def set_title(thread, title):
    G["titles"].pop(thread, None)
    if title:
        G["titles"][thread] = title[:80]
    save_state()


async def set_archived(thread, keep):
    G["archived"] = [t for t in G["archived"] if t != thread] + ([thread] if keep else [])
    save_state()


def web_threads():
    """thread id -> True while a turn runs, for the sessions started here."""
    return {thread: working(thread) for thread in list(G["threads"])}


def asking():
    """thread id -> titles of the cards that wait for a click."""
    waiting = {}
    for card in list(CARDS.values()):
        waiting.setdefault(card["thread"], []).append(card["text"])
    return waiting


async def start():
    """Listen for permission_server.py on the web's own socket, and read the command list for the '/' menu."""
    task = asyncio.create_task(skills.refresh())
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)

    async def noted(request, text):  # what the user chose belongs to the transcript the other agents read
        record(request["channel"], request["thread"], USER, text, ORDER)

    def steps(channel, thread, agent, events):  # the tool calls of a reply written between turns
        for event in events:
            for item in steps_of(event):
                trace(channel, thread, {"agent": agent, **item})

    sdk_run.install(CLIENT, steps)
    return await approvals.serve(CLIENT, lambda text: [text], None, noted)
