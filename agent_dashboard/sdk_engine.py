"""Claude turns on the Claude Agent SDK: one ClaudeSDKClient per (thread, agent), kept between turns.

engine.run_claude_sdk hands a turn here. The session's worker task is the only one that touches its client (the SDK wants
connect and use in one async context). A turn is an SdkTurn: it looks like the claude process runner.read_stream reads,
so the trace, the live display and the stop paths of the web work unchanged. What the CLI sends between turns (the
notice of a finished background task and the reply that follows it) goes to BACKGROUND instead of to a turn.
"""

import asyncio
import dataclasses
import json
import os
import time
import warnings

from . import approvals, runner, store
from .i18n import t

try:
    from claude_agent_sdk import (
        AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, PermissionResultAllow, PermissionResultDeny, ResultMessage,
        CanUseToolShadowedWarning, StreamEvent, SystemMessage, TaskNotificationMessage, TaskStartedMessage, UserMessage,
    )

    # The read-only tools of an agent are pre-approved (allowed_tools) on purpose, as --allowedTools was: the callback asks for the rest.
    warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)
except ImportError:  # the engine stays on `claude -p`
    ClaudeSDKClient = None

IDLE_CLOSE = 30 * 60  # seconds without a message, and no background task running, before a session is closed
POLL = 30  # seconds between the checks of an idle session
STOP_GRACE = 5  # seconds an interrupted turn has to end before its CLI process is killed
SESSIONS: dict[str, "Session"] = {}
BACKGROUND = {"handler": None, "running": None}  # handler: async (thread, agent, channel, text, session_id, events), what to do with a reply that comes between turns; running: engine.RUNNING
NO_KEY = {"ANTHROPIC_API_KEY": ""}  # a key in the environment is used before the subscription login; empty, it is not (checked with a made-up key)


def enabled():
    """Whether Claude turns run on the SDK: the config key claude_engine or the environment variable AGENT_DASHBOARD_CLAUDE_ENGINE
    (sdk by default; cli keeps claude -p), and the package."""
    one_program = len(store.claude_cmd()) == 1  # the SDK starts one program: [interpreter, script] stays on claude -p
    return ClaudeSDKClient is not None and one_program and str(os.environ.get("AGENT_DASHBOARD_CLAUDE_ENGINE") or store.CFG.get("claude_engine") or "sdk").lower() != "cli"


def block_dict(block):
    """One content block of the SDK as the stream-json dict Claude Code writes."""
    name = type(block).__name__
    kind = {"TextBlock": "text", "ThinkingBlock": "thinking", "ToolUseBlock": "tool_use", "ToolResultBlock": "tool_result"}.get(name)
    return {"type": kind or name, **dataclasses.asdict(block)} if dataclasses.is_dataclass(block) else {"type": kind or name}


def to_event(message):
    """A message of the SDK as the dict of the stream-json line it came from; None for what the readers do not use."""
    if isinstance(message, SystemMessage):
        return dict(message.data) if message.subtype == "init" else None
    if isinstance(message, StreamEvent):
        return {"type": "stream_event", "event": message.event, "parent_tool_use_id": message.parent_tool_use_id, "session_id": message.session_id}
    if isinstance(message, AssistantMessage):
        content = [block_dict(b) for b in message.content]
        return {"type": "assistant", "message": {"role": "assistant", "model": message.model, "content": content}, "parent_tool_use_id": message.parent_tool_use_id}
    if isinstance(message, UserMessage):
        content = [block_dict(b) for b in message.content] if isinstance(message.content, list) else message.content
        return {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": message.parent_tool_use_id, "uuid": message.uuid}
    if isinstance(message, ResultMessage):
        return {"type": "result", **dataclasses.asdict(message)}
    return None


class SdkTurn:
    """One turn of a session, shaped like the claude process of runner.read_stream: stdout lines, returncode, wait(), pid."""

    def __init__(self, session, context, want, background=False):
        self.session, self.context, self.want = session, context, want  # want: prompt, model and permission mode of the turn
        self.lines: asyncio.Queue = asyncio.Queue()
        self.returncode = None
        self.stopped = False
        self.background = background  # the reply of a session that went on by itself: nobody reads its stdout
        self.events = []  # the messages of a background reply, for the trace
        self.user_uuid = None  # the first user message of the turn: the point a rewind goes back to
        self.done = asyncio.Event()

    @property
    def pid(self):
        return self.session.pid() or 0

    @property
    def stdout(self):
        return self.read()

    async def read(self):
        while (line := await self.lines.get()) is not None:
            yield line

    async def wait(self):
        await self.done.wait()
        return self.returncode

    def put(self, event):
        self.lines.put_nowait(json.dumps(event, ensure_ascii=False, default=str).encode() + b"\n")

    def finish(self, junk=""):
        """End the stdout; a text that is not JSON ends up in the junk the caller reports."""
        if self.done.is_set():
            return
        if junk:
            self.lines.put_nowait(junk.encode() + b"\n")
        if self.returncode is None:
            self.returncode = 0
        self.lines.put_nowait(None)
        self.done.set()

    def stop(self):
        """Interrupt the turn; the process is killed when it does not end soon. runner.kill calls this."""
        if self.returncode is not None or self.stopped:
            return
        self.stopped = True
        for pending in list(approvals.PENDING.values()):  # a card the turn waits on is closed with it
            if pending.request.get("run") == self.context.get("run") and not pending.done.done():
                pending.done.set_result(approvals.CANCELLED)
        asyncio.get_running_loop().create_task(self.session.interrupt(self))


class Session:
    """The worker of one (thread, agent): its client, its turn queue, and what it needs to keep the session across turns."""

    def __init__(self, key, signature, options_for, once=False):
        self.key, self.signature, self.options_for, self.once = key, signature, options_for, once
        self.queue: asyncio.Queue = asyncio.Queue()
        self.client = None
        self.current: SdkTurn | None = None
        self.held: SdkTurn | None = None  # a turn that came while a background reply was being written: it goes after it
        self.session_id = None
        self.model = self.mode = None  # what the client runs with now: changed in place by set_model and set_permission_mode
        self.tasks: set = set()  # ids of the background tasks running
        self.last = time.monotonic()
        self.dead = False
        self.channel = ""
        self.context = {}
        self.worker = asyncio.get_running_loop().create_task(self.run())

    def pid(self):
        process = getattr(getattr(self.client, "_transport", None), "_process", None)  # not public: when it is gone, the turn is stopped by runner.kill alone
        return getattr(process, "pid", None)

    async def interrupt(self, turn):
        try:
            await self.client.interrupt()
        except Exception as exc:
            print(f"interrupt failed: {exc!r}", flush=True)
        await asyncio.sleep(STOP_GRACE)
        if self.current is turn:  # still not over: the session is dropped with its process
            self.dead = True
            if pid := self.pid():
                runner.kill(type("P", (), {"pid": pid})())
            else:
                print(f"sdk session {self.key}: its process is not reachable, the turn is dropped", flush=True)
            self.end(turn, "stopped")

    def end(self, turn, why):
        """Close a turn the session will not finish itself."""
        if self.current is turn:
            self.current = None
        self.untrack(turn)
        turn.finish(why)

    async def run(self):
        try:
            async with ClaudeSDKClient(self.options_for(self)) as client:
                self.client = client
                await self.serve(client)
        except Exception as exc:
            print(f"sdk session {self.key} failed: {exc!r}", flush=True)
            self.why = f"{type(exc).__name__}: {exc}"
        finally:
            self.dead = True
            if SESSIONS.get(self.key) is self:
                SESSIONS.pop(self.key, None)
            why = getattr(self, "why", "session closed")
            for turn in (self.current, self.held):  # no turn is left waiting for a session that is gone
                if turn:
                    self.end(turn, why)
            while not self.queue.empty():
                if (turn := self.queue.get_nowait()) is not None:
                    turn.finish(why)

    async def serve(self, client):
        stream = client.receive_messages().__aiter__()
        incoming = None  # the pending read of the stream: kept across waits so no message is lost
        try:
            while not self.dead:
                if self.held and self.current is None:
                    turn, self.held = self.held, None
                    await self.begin(client, turn)
                    continue
                incoming = incoming or asyncio.ensure_future(stream.__anext__())
                wanted = asyncio.ensure_future(self.queue.get()) if self.current is None and self.held is None else None
                done, _ = await asyncio.wait({incoming} | ({wanted} if wanted else set()), timeout=POLL, return_when=asyncio.FIRST_COMPLETED)
                if wanted and wanted not in done:
                    wanted.cancel()
                if not done:
                    if self.current is None and self.held is None and not self.tasks and time.monotonic() - self.last > IDLE_CLOSE:
                        return
                    continue
                if incoming in done:
                    message, incoming = incoming.result(), None
                    self.last = time.monotonic()
                    self.track(message)
                    await (self.forward(message) if self.current else self.between(message))
                if wanted and wanted in done and not wanted.cancelled():
                    turn = wanted.result()
                    if turn is None:  # a newer session of the key took over
                        return
                    if self.current:
                        self.held = turn
                    else:
                        await self.begin(client, turn)
        finally:
            self.dead = True
            if incoming is not None:
                incoming.cancel()

    def track(self, message):
        if isinstance(message, TaskStartedMessage):
            self.tasks.add(message.task_id)
        elif isinstance(message, TaskNotificationMessage):
            self.tasks.discard(message.task_id)
        elif isinstance(message, SystemMessage) and message.subtype == "init":
            self.session_id = message.data.get("session_id") or self.session_id

    async def begin(self, client, turn):
        """Start a turn: switch model and permission mode in place when they differ, then send the prompt."""
        want = turn.want
        try:
            if want["model"] != self.model and self.model is not None:
                await client.set_model(want["model"] or None)
            if want["mode"] != self.mode and self.mode is not None:
                await client.set_permission_mode(want["mode"])
            self.model, self.mode = want["model"], want["mode"]
            self.context = turn.context
            self.current = turn
            self.last = time.monotonic()
            await client.query(want["prompt"])
        except Exception as exc:
            self.dead = True
            self.end(turn, f"{type(exc).__name__}: {exc}")

    async def forward(self, message):
        turn = self.current
        event = to_event(message)
        if isinstance(message, UserMessage) and turn.user_uuid is None and message.parent_tool_use_id is None and isinstance(message.content, str):
            turn.user_uuid = message.uuid
        if turn.background and event is not None and event.get("type") in ("assistant", "user"):
            turn.events.append(event)
        if isinstance(message, ResultMessage):
            self.session_id = message.session_id or self.session_id
            self.current = None
            self.untrack(turn)
            if turn.background:
                turn.finish()
                if not turn.stopped:
                    await self.deliver(message, turn.events)
            else:
                if not turn.stopped:  # an interrupted turn has no result: the caller reports it as stopped
                    turn.put(event)
                turn.finish()
            if self.once:
                self.dead = True
        elif event is not None and not turn.background:
            turn.put(event)

    async def between(self, message):
        """A message while no turn runs: the notice of a background task, and the reply the CLI starts for it, which becomes a turn."""
        if to_event(message) is None or isinstance(message, (TaskStartedMessage, TaskNotificationMessage)):
            return
        run = f"{self.key}|background|{time.monotonic_ns()}"
        thread, agent = self.key.split("|", 1)
        turn = SdkTurn(self, {**self.context, "channel": self.channel, "thread": thread, "agent": agent, "run": run}, {}, background=True)
        self.current = turn
        if (running := BACKGROUND["running"]) is not None:
            running.setdefault(thread, set()).add(turn)
        await self.forward(message)

    def untrack(self, turn):
        if turn.background and (running := BACKGROUND["running"]) is not None:
            running.get(self.key.split("|", 1)[0], set()).discard(turn)
            approvals.APPROVED.discard(turn.context.get("run"))
            approvals.REJECTED.discard(turn.context.get("run"))

    async def deliver(self, result, events):
        handler = BACKGROUND["handler"]
        if handler is None or not (result.result or "").strip():
            return
        thread, agent = self.key.split("|", 1)
        try:
            await handler(thread, agent, self.channel, result.result, result.session_id, events)
        except Exception as exc:
            print(f"background reply of {self.key} not recorded: {exc!r}", flush=True)


def signature_of(spec):
    """What cannot change in a running client: a session with another signature is closed and opened again with resume."""
    return json.dumps([spec["system"], spec["add_dirs"], spec["allowed"], spec["tools"], spec["effort"], spec["settings"], spec["cwd"], spec["budget"], spec["turns"]], default=str)


async def start_turn(spec, context, ask):
    """Queue one turn on the session of spec (a new one when there is none or its signature differs). Returns the SdkTurn."""
    key, once = spec["key"], bool(spec["once"])
    want = {"prompt": spec["prompt"], "model": spec["model"] or "", "mode": spec["mode"]}
    session = None if once else SESSIONS.get(key)
    signature = signature_of(spec)
    changed = session and (session.signature != signature and not session.tasks)  # a session with a background task running is not closed for a new setting: the task would be lost
    if session and (session.dead or changed or session.session_id not in (None, spec["session_id"])):
        session.dead = True  # the old one ends by itself; its worker drops it from SESSIONS
        session.queue.put_nowait(None)
        session = None
    if session is None:
        def options_for(owner):
            async def can_use(tool, given, ctx):
                request = {"tool_name": tool, "input": given, "tool_use_id": ctx.tool_use_id, **(owner.current.context if owner.current else context)}
                answer = await ask(request)
                if answer.get("behavior") == "allow":
                    if tool == "ExitPlanMode":  # the CLI leaves plan mode itself: the next /plan has to set it again
                        owner.mode = "default"
                    return PermissionResultAllow(updated_input=answer.get("updatedInput") or given)
                return PermissionResultDeny(message=answer.get("message") or "")

            return ClaudeAgentOptions(
                cli_path=spec["cli"], cwd=spec["cwd"], system_prompt={"type": "preset", "preset": "claude_code", "append": spec["system"]},
                add_dirs=spec["add_dirs"], allowed_tools=spec["allowed"], tools=spec["tools"], model=spec["model"] or None, effort=spec["effort"],
                max_budget_usd=spec["budget"], max_turns=spec["turns"], resume=spec["session_id"], fork_session=spec["fork"], resume_session_at=spec.get("resume_at"),
                settings=spec["settings"], permission_mode=spec["mode"], can_use_tool=None if spec["tools"] else can_use,
                include_partial_messages=True, enable_file_checkpointing=True, extra_args={"replay-user-messages": None},
                strict_mcp_config=bool(spec["tools"]), env=NO_KEY,
            )

        session = Session(key, signature, options_for, once)
        session.model, session.mode = want["model"], want["mode"]
        session.channel, session.context = context["channel"], context
        if not once:
            SESSIONS[key] = session
    turn = SdkTurn(session, context, want)
    session.queue.put_nowait(turn)
    return turn


async def close_all():
    """Close every session (the service stops): each worker leaves its client context."""
    workers = [session.worker for session in SESSIONS.values()]
    for worker in workers:
        worker.cancel()
    await asyncio.gather(*workers, return_exceptions=True)
    SESSIONS.clear()


def live_session(thread, name):
    """The running SDK session of an agent in a thread, or None."""
    session = SESSIONS.get(f"{thread}|{name}")
    return session if session and session.client and not session.dead else None


def table(rows, head):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(str(c) for c in row) + " |" for row in rows)])


def context_table(usage):
    """The /context answer of get_context_usage() as a Markdown table."""
    rows = [(c["name"], f"{c['tokens']:,}") for c in usage.get("categories", []) if c.get("tokens")]
    rows.append((f"**{t('합계')}**", f"**{usage.get('totalTokens', 0):,} / {usage.get('maxTokens', 0):,} ({usage.get('percentage', 0)}%)**"))
    return table(rows, (t("항목"), t("토큰")))


def mcp_table(status):
    """The /mcp answer of get_mcp_status() as a Markdown table."""
    rows = [(m.get("name"), m.get("status"), len(m.get("tools") or []), m.get("scope") or "") for m in status.get("mcpServers", [])]
    return table(rows, (t("서버"), t("상태"), t("도구"), t("범위")))
