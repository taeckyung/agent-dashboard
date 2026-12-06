"""The chat side of the permission prompt: questions as buttons, plans and out-of-scope tools with approve/reject.

permission_server.py and agy_hook.py connect to 127.0.0.1 over TCP once per request and wait for one JSON line back.
Each run gets a random token (register()); a request without a live token is denied, and the run's
context (channel, thread, agent, cwd) comes from the token, never from the request.
AskUserQuestion and ExitPlanMode are always put to the user. Every other tool is allowed automatically (after_plan());
only the permission server's own tools are put to the user.
"""

import asyncio
import hashlib
import json
import secrets

from . import guard, redact, store
from .i18n import t
PENDING = {}  # tool_use_id -> Pending, while its Slack message waits for a click
APPROVED = set()  # run ids whose plan was approved: see after_plan()
REJECTED = set()  # run ids whose plan was rejected: never auto-allowed afterwards
TOKENS = {}  # token -> context of the claude run it was given to, while that run goes on
SERVER = None  # the listening asyncio server
PORT = None  # its port on 127.0.0.1
ASK = None  # async (request) -> answer, set by serve(): what the SDK engine asks instead of the socket
CANCELLED = object()
DENY_OTHER = "이 채널에서는 건별 권한 승인을 받을 수 없음. 허용된 도구만 써서 진행하거나 사용자에게 글로 요청할 것."
LABEL = 75  # Slack limit for button and option text


class Pending:
    def __init__(self, request, ts):
        self.request, self.ts, self.done = request, ts, asyncio.get_running_loop().create_future()
        self.questions = (request.get("input") or {}).get("questions") or []
        self.picked = {}  # question index -> list of labels

    def answers(self):
        return {q["question"]: ", ".join(self.picked[i]) for i, q in enumerate(self.questions)}

    def missing(self):
        return [q.get("header") or q["question"] for i, q in enumerate(self.questions) if not self.picked.get(i)]


def after_plan(request):
    """Reason to withhold auto-allow for a tool request, or None to allow it."""
    return guard.check(request, translate=t)


def waiting(thread):
    """True while a question or plan of this thread waits for a click."""
    return any(p.request.get("thread") == thread and not p.done.done() for p in PENDING.values())


def _text(kind, text):
    return {"type": kind, "text": text}


def _button(action_id, label, value, style=None):
    button = {"type": "button", "action_id": action_id, "text": _text("plain_text", label[:LABEL]), "value": value}
    return {**button, "style": style} if style else button


def question_blocks(tool_use_id, questions, picked=None):
    """One section and one row of controls per question. Multi-select questions add a submit button."""
    blocks, multi = [], False
    for i, q in enumerate(questions):
        options = q.get("options") or []
        lines = [f"*{q.get('header') or t('질문')}*: {q['question']}"]
        lines += [f"• *{o['label']}*: {o['description']}" for o in options if o.get("description")]
        if picked and picked.get(i):
            lines.append(t("_선택: {names}_", names=", ".join(picked[i])))
        blocks.append({"type": "section", "text": _text("mrkdwn", "\n".join(lines)[:3000])})
        if q.get("multiSelect"):
            multi = True
            boxes = [{"text": _text("plain_text", o["label"][:LABEL]), "value": str(n)} for n, o in enumerate(options)]
            element = {"type": "checkboxes", "action_id": "ask_check", "options": boxes}
            checked = [b for b, o in zip(boxes, options) if picked and o["label"] in picked.get(i, [])]
            if checked:  # a re-render would otherwise clear the boxes
                element["initial_options"] = checked
        else:
            element = None
        elements = [element] if element else [_button(f"ask_pick_{n}", o["label"], str(n)) for n, o in enumerate(options)]
        blocks.append({"type": "actions", "block_id": f"{tool_use_id}|{i}", "elements": elements})
    if multi:
        submit = _button("ask_submit", t("제출"), "submit", "primary")
        blocks.append({"type": "actions", "block_id": f"{tool_use_id}|submit", "elements": [submit]})
    return blocks


def plan_blocks(tool_use_id):
    buttons = [_button("plan_approve", t("승인"), "approve", "primary"), _button("plan_reject", t("거부"), "reject", "danger")]
    return [
        {"type": "section", "text": _text("mrkdwn", t("*위 계획대로 진행할까요?*"))},
        {"type": "actions", "block_id": f"{tool_use_id}|plan", "elements": buttons},
    ]


def perm_blocks(tool_use_id, request, reason=None):
    """One section showing the requested tool call (with any secrets masked) and allow/deny buttons."""
    preview = redact.redact(json.dumps(request.get("input") or {}, ensure_ascii=False))
    if len(preview) > 1500:
        preview = preview[:1500] + "…"
    header = t("{agent}: {tool} 실행 허용 요청", agent=request.get("agent") or "", tool=request.get("tool_name") or "")
    body = f"{header}\n{preview}" + (f"\n_{reason}_" if reason else "")
    buttons = [_button("perm_allow", t("허용"), "allow", "primary"), _button("perm_deny", t("거부"), "deny", "danger")]
    return [
        {"type": "section", "text": _text("mrkdwn", body[:3000])},
        {"type": "actions", "block_id": f"{tool_use_id}|perm", "elements": buttons},
    ]


async def decide(client, request, render, look=None, noted=None):
    """Put one request to the user and wait. Returns the JSON-ready answer for Claude Code.

    noted(request, text) is awaited with what the user decided, for the thread transcript.
    """
    tool, uid, run = request.get("tool_name"), request.get("tool_use_id"), request.get("run")
    from . import engine  # a lazy import: engine imports this module

    if refused := engine.lead_only(request):
        return refused
    where = {"channel": request.get("channel"), "thread_ts": request.get("thread"), **(look or {})}
    if tool == "AskUserQuestion" and (request.get("input") or {}).get("questions"):
        blocks = question_blocks(uid, request["input"]["questions"])
        note = await client.chat_postMessage(text=t("에이전트의 질문"), blocks=blocks, **where)
    elif tool == "ExitPlanMode":
        for part in render((request.get("input") or {}).get("plan") or t("(계획 본문 없음)")):
            await client.chat_postMessage(text=part, **where)
        note = await client.chat_postMessage(text=t("계획 승인 요청"), blocks=plan_blocks(uid), **where)
    elif run in REJECTED:
        return {"behavior": "deny", "message": t("사용자가 계획을 거부함. 구현하지 말고, 무엇을 바꿀지 사용자에게 물을 것.")}
    else:
        reason = after_plan(request)
        if reason is None:
            return {"behavior": "allow", "updatedInput": request.get("input") or {}}
        note = await client.chat_postMessage(text=t("권한 요청"), blocks=perm_blocks(uid, request, reason), **where)
    pending = PENDING[uid] = Pending(request, note["ts"])
    try:
        outcome = await pending.done
    finally:
        PENDING.pop(uid, None)
    if outcome is CANCELLED:
        await client.chat_update(channel=where["channel"], ts=pending.ts, text=t("_중단됨_"), blocks=[])
        return {"behavior": "deny", "message": t("사용자가 작업을 중단함.")}
    summary, answer, log = outcome
    await client.chat_update(channel=where["channel"], ts=pending.ts, text=summary, blocks=[])
    if noted:
        await noted(request, log)
    return answer


async def click(client, action):
    """Apply one Slack block action. Returns a note for the clicking user, or None."""
    uid, _, part = action.get("block_id", "").partition("|")
    pending, name = PENDING.get(uid), action.get("action_id", "")
    if pending is None or pending.done.done():
        return t("이미 끝난 요청임.")
    request, agent = pending.request.get("input") or {}, pending.request.get("agent")
    if name in ("plan_approve", "plan_reject"):
        plan = request.get("plan") or t("(계획 본문 없음)")
        if name == "plan_approve":
            REJECTED.discard(pending.request.get("run"))
            APPROVED.add(pending.request.get("run"))
            log = t("({agent}의 아래 계획을 버튼으로 승인함)", agent=agent) + f"\n\n{plan}"
            pending.done.set_result((t("*계획 승인됨.* 구현을 진행함."), {"behavior": "allow", "updatedInput": request}, log))
        else:
            REJECTED.add(pending.request.get("run"))
            message = t("사용자가 계획을 거부함. 구현하지 말고, 무엇을 바꿀지 사용자에게 물을 것.")
            log = t("({agent}의 아래 계획을 버튼으로 거부함)", agent=agent) + f"\n\n{plan}"
            pending.done.set_result((t("*계획 거부됨.* 바꿀 점을 메시지로 알려 줄 것."), {"behavior": "deny", "message": message}, log))
        return None
    if name in ("perm_allow", "perm_deny"):
        tool = pending.request.get("tool_name")
        if name == "perm_allow":
            log = t("({agent}의 {tool} 실행을 버튼으로 허용함)", agent=agent, tool=tool)
            pending.done.set_result((t("*{tool} 허용됨.*", tool=tool), {"behavior": "allow", "updatedInput": request}, log))
        else:
            message = t("사용자가 이 도구 실행을 거부함. 다른 방법을 쓰거나 사용자에게 글로 물을 것.")
            log = t("({agent}의 {tool} 실행을 버튼으로 거부함)", agent=agent, tool=tool)
            pending.done.set_result((t("*{tool} 거부됨.*", tool=tool), {"behavior": "deny", "message": message}, log))
        return None
    if name == "ask_submit":
        if pending.missing():
            return t("아직 고르지 않은 질문: {names}", names=", ".join(pending.missing()))
    else:
        options = pending.questions[int(part)].get("options") or []
        chosen = action.get("selected_options") if name == "ask_check" else [action]
        pending.picked[int(part)] = [options[int(o["value"])]["label"] for o in chosen or []]
        if pending.missing() or any(q.get("multiSelect") for q in pending.questions):
            # More to answer, or the submit button closes it. Buttons keep no state, so show what was picked.
            blocks = question_blocks(uid, pending.questions, pending.picked)
            await client.chat_update(channel=pending.request.get("channel"), ts=pending.ts, text=t("에이전트의 질문"), blocks=blocks)
            return None
    answers = pending.answers()
    summary = "\n".join(f"*{q.get('header') or t('질문')}*: {q['question']} → *{answers[q['question']]}*" for q in pending.questions)
    log = t("({agent}의 질문에 버튼으로 답함)", agent=agent) + "\n" + "\n".join(f"- {q}: {a}" for q, a in answers.items())
    pending.done.set_result((summary, {"behavior": "allow", "updatedInput": {**request, "answers": answers}}, log))
    return None


def cancel(thread):
    """Close the requests still waiting in a thread (the user stopped it). Returns how many."""
    waiting = [p for p in PENDING.values() if p.request.get("thread") == thread and not p.done.done()]
    for pending in waiting:
        pending.done.set_result(CANCELLED)
    return len(waiting)


REQUEST_LIMIT = 16 * 1024 * 1024  # bytes of one request line: a Write tool call carries the whole file


def token_path(token):
    """The owner-only file a run's token is handed over in: never on a command line, where any account can read it."""
    return store.private_dir("run") / f"{hashlib.sha256(token.encode()).hexdigest()[:24]}.token"


def register(context):
    """A token for one claude run, written to token_path(). The run's permission server sends it with every request."""
    token = secrets.token_urlsafe(32)
    TOKENS[token] = dict(context)
    store.write_private(token_path(token), token)
    return token


def release(token):
    TOKENS.pop(token, None)
    token_path(token).unlink(missing_ok=True)


async def serve(client, render, look=None, noted=None):
    """Listen on 127.0.0.1, on a free port. look(request) gives the Slack username and icon to post with."""
    global SERVER, PORT, ASK

    async def ask(request):
        """One request of a run on the SDK (no socket): the same decision as for the permission server's."""
        return await decide(client, request, render, look(request) if look else None, noted)

    ASK = ask

    async def connection(reader, writer):
        try:
            request = json.loads(await reader.readline())
            context = TOKENS.get(str(request.pop("token", "")))
            if context is None:  # not one of our runs: nothing is asked, nothing runs
                writer.write(json.dumps({"behavior": "deny", "message": t("승인 요청의 토큰이 맞지 않음.")}).encode() + b"\n")
                await writer.drain()
                return
            request = {**request, **context}
            asking = asyncio.ensure_future(decide(client, request, render, look(request) if look else None, noted))
            gone = asyncio.ensure_future(reader.read())  # returns when the server process dies with its claude
            await asyncio.wait([asking, gone], return_when=asyncio.FIRST_COMPLETED)
            gone.cancel()
            if not asking.done():
                pending = PENDING.get(request.get("tool_use_id"))
                if pending is None:  # still posting the question: nothing to close yet
                    asking.cancel()
                    return
                if not pending.done.done():
                    pending.done.set_result(CANCELLED)
            writer.write(json.dumps(await asking, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        except Exception as exc:
            print(f"approval request failed: {exc!r}", flush=True)
        finally:
            writer.close()

    SERVER = await asyncio.start_server(connection, "127.0.0.1", 0, limit=REQUEST_LIMIT)
    PORT = SERVER.sockets[0].getsockname()[1]
    return SERVER
