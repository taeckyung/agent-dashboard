"""Agent turns of the Gemini models, on the Antigravity CLI (agy). engine.run_claude hands them here.

agy's stream-json events are turned into the ones Claude Code writes (Translated), so runner.read_stream and what the web
wraps around it (the trace, stopping one agent, the session id of a stopped turn) read an agy turn as a claude one.
agy has no system prompt option: the role goes in front of the prompt on every turn, never into a file of the work folder.
Approvals go through agy_hook.py, registered once in agy's hooks of this account (agy_hook.ensure_hook).
Not on agy: forking a session (/btw and /compact refuse a Gemini session), plan mode (/plan is refused), --max-turns, --max-budget-usd, --effort
(the model id holds the effort), Claude Code's slash commands.
"""

import json
import time

from . import agy_hook, approvals, engine as core, memory, runner, store
from .i18n import t


def plan_refused():
    return t("Gemini 세션에서는 지원하지 않음: {command}", command="/plan")


RUN_MARK = agy_hook.RUN_MARK  # the hook's sign that the dashboard started the run


def stream_event(inner, tag):
    return {"type": "stream_event", "event": inner, **tag}


class Translated:
    """An agy process read as a claude one: its stdout gives Claude Code's stream-json lines, pid and wait() are the process's."""

    def __init__(self, proc):
        self.proc, self.pid = proc, proc.pid
        self.session, self.step, self.text, self.tools = None, None, "", set()

    @property
    def returncode(self):
        return self.proc.returncode

    @property
    def stdout(self):
        return self.lines()

    async def wait(self):
        return await self.proc.wait()

    async def lines(self):
        async for raw in self.proc.stdout:
            try:
                event = json.loads(raw)
            except ValueError:
                yield raw  # agy's notices and errors: read_stream keeps the tail of them
                continue
            for out in self.translate(event) if isinstance(event, dict) else []:
                yield (json.dumps(out, ensure_ascii=False) + "\n").encode()

    def translate(self, event):
        kind = event.get("event")
        body = event.get(kind) if isinstance(event.get(kind), dict) else {}
        self.session = event.get("conversation_id") or body.get("conversation_id") or self.session
        tag = {"session_id": self.session} if self.session else {}
        if kind == "init":
            return [{"type": "system", "subtype": "init", **tag}]
        if kind == "result":
            failed = body.get("status") != "SUCCESS"  # the result holds the last message, as Claude Code's does
            return [{"type": "result", "result": "" if failed else self.text, "is_error": failed, "errors": [body["error"]] if body.get("error") else [], "subtype": body.get("finished_reason"), **tag}]
        if kind != "step_update":
            return []
        if body.get("step_type") == "agent_response":
            return self.response(body, tag)
        if body.get("step_type") == "tool":
            return self.tool(body, tag)
        return []

    def response(self, step, tag):
        out = []
        if step.get("step_index") != self.step:  # a new message: read_stream starts its text again
            self.step, self.text = step.get("step_index"), ""
            out.append(stream_event({"type": "message_start"}, tag))
        if step.get("text_delta"):
            self.text += step["text_delta"]
            out.append(stream_event({"type": "content_block_delta", "delta": {"type": "text_delta", "text": step["text_delta"]}}, tag))
        return out

    def tool(self, step, tag):
        uid, info, state = f"agy-{self.session}-{step.get('step_index')}", step.get("tool_info") or {}, step.get("state")
        if state == "ACTIVE" and uid not in self.tools:
            self.tools.add(uid)
            block = {"type": "tool_use", "id": uid, "name": step.get("tool_name"), "input": info.get("parameters") or {}}
            return [stream_event({"type": "content_block_start", "content_block": block}, tag), {"type": "assistant", "message": {"content": [block]}, **tag}]
        if state in ("DONE", "ERROR"):
            said = (info.get("error") or {}).get("message") if state == "ERROR" else info.get("output")
            done = {"type": "tool_result", "tool_use_id": uid, "content": said or "", "is_error": state == "ERROR"}
            return [{"type": "user", "message": {"content": [done]}, **tag}]
        return []


def role_of(name, members, channel):
    """The system prompt of a claude run, with the topic's instructions after it."""
    topic = core.topic_of(channel)
    told = memory.instructions(topic) if topic else ""
    return core.system_prompt(name, members) + (f"\n\n{t('이 주제의 지시문:')}\n{told}" if told else "")


async def run_agy(name, prompt, members, session_id, cwd, progress, thread="", channel="", plan=False, tools=None, model=""):
    """One agy turn, as engine.run_claude runs a claude one. Returns (text, conversation id).

    tools: the only tools of this run, with no approval host: what is not on the list is refused without asking.
    """
    if plan:  # agy has no plan approval (ExitPlanMode), and --mode plan does not stop the changes the hook approves
        return plan_refused(), session_id
    if not store.AGY:
        return t("(실행 오류: {why})", why=t("agy를 찾지 못함")), session_id
    if not agy_hook.ensure_hook():
        return t("(실행 오류: {why})", why=t("agy 훅 파일을 읽지 못함: {path}", path=agy_hook.HOOKS_FILE)), session_id
    cmd = [store.AGY, "--input-format", "stream-json", "--output-format", "stream-json", "--model", model, "--add-dir", str(store.INBOX)]
    if session_id:
        cmd += ["--conversation", session_id]
    cmd.append("-p=")  # the prompt comes on stdin: an argument is cut off at 128 KB
    run = f"{thread}|{name}|{time.monotonic_ns()}"
    context = {"channel": channel, "thread": thread, "agent": name, "run": run, "cwd": str(cwd)}
    token = None if tools else approvals.register(context)
    env = {RUN_MARK: run, "AGY_TOOLS": tools or store.AGENTS[store.base(name)].get("tools") or ""}
    if token:
        env.update(PERM_PORT=str(approvals.PORT), PERM_TOKEN_FILE=str(approvals.token_path(token)), PERM_CONTEXT=json.dumps(context, ensure_ascii=False))
    try:
        proc = Translated(await runner.start(cmd, cwd, env))
    except BaseException:
        if token:
            approvals.release(token)
        raise
    core.RUNNING.setdefault(thread, set()).add(proc)
    if thread in core.STOPPED:
        runner.kill(proc)
    message = {"event": "user", "message": {"role": "user", "content": f"{role_of(name, members, channel)}\n\n---\n\n{prompt}"}}
    await runner.feed(proc.proc, json.dumps(message, ensure_ascii=False) + "\n")
    try:
        result, junk = await runner.read_stream(proc, progress)
    finally:
        core.RUNNING[thread].discard(proc)
        approvals.APPROVED.discard(run)
        approvals.REJECTED.discard(run)
        if token:
            approvals.release(token)
    if result is None and thread in core.STOPPED:
        return t("(중단됨)"), session_id
    if result is None:
        return t("(실행 오류: {why})", why=junk.strip() or t("결과 없음")), session_id
    if result["is_error"]:
        return t("(오류로 끝남: {why})", why="; ".join(result["errors"]) or result.get("subtype")), result.get("session_id") or session_id
    return result["result"] or core.EMPTY, result.get("session_id") or session_id
