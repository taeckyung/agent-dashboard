"""Agent turns, handoff chains and text commands, independent of the chat front (Slack or web).

A front passes a client with the Slack Web API methods the engine calls (chat_postMessage, chat_update,
chat_delete, files_upload_v2, conversations_info); web_engine.WebClient is the web one.
"""

import asyncio
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

from . import agy_engine, approvals, controls, learn, memory, runner, store
from .activity import ANSWER, ERROR, ERROR_RE, QUESTION, ask_note
from .i18n import t
from .slack_format import chunks, to_mrkdwn
from .store import *  # noqa: F403  (configuration and state are used throughout)

GUARDED_TOOLS = {"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"}


HELP_EN = (
    "*How to use*\n"
    "Write a message: {lead} takes it first, proposes how to proceed and hands the work to other agents\n"
    "`@name message` addresses one agent. Several names, or `@all`, work at the same time\n"
    "`@name#1 @name#2` calls several copies of one agent, each working on its own\n"
    "*Text commands*\n"
    "`/agents` the agents and who is assigned here\n"
    "`/assign name1 name2` assign agents here\n"
    "`/cwd path` set the work folder here. `/cwd` shows it, `/cwd reset` clears it\n"
    "`/stop` stop the running work\n"
    "`/skill-name args` run a skill or slash command (e.g. `/code-review`). `@name` picks the agent, else the lead\n"
    "`/model name` the model of this session. `/model` shows it, `/model default` clears it\n"
    "`/effort level` the effort of this session (low, medium, high, xhigh, max). `/effort default` clears it\n"
    "`/compact @name` compact that agent's session. Without a name, the lead's\n"
    "`/clear` reset every agent session of this session\n"
    "`/usage` the plan usage now and when it resets\n"
    "`/btw @name question` a side question, answered without stopping the work. Without a name, the lead answers. Neither enters the talk the agents read\n"
    "`/plan message` run in plan mode. The agent's plan comes back with approve/reject buttons"
)


def help_text():
    if store.LANG == "en":
        return HELP_EN.format(lead=store.LEAD)
    return (
        "*사용법*\n"
        f"메시지를 쓰면 {store.LEAD}가 먼저 받아 진행을 제안하고, 다른 에이전트에게 일을 넘김\n"
        "`@이름 메시지` 특정 에이전트를 직접 지목. 여러 명이나 `@모두`는 동시에 작업함\n"
        "`@이름#1 @이름#2` 같은 에이전트를 여러 명 불러 따로 일하게 함\n"
        "Slack 전용: `/agents` 설정 창 (에이전트 배정, 작업 폴더)\n"
        "*텍스트 명령*\n"
        "`/agents` 에이전트 목록과 이 채널의 배정 현황\n"
        "`/assign 이름1 이름2` 이 채널에 에이전트 배정\n"
        "`/cwd 경로` 이 채널의 작업 폴더 지정. `/cwd`는 현재 값 표시, `/cwd reset`은 해제\n"
        "`/stop` 진행 중인 작업 흐름 중단\n"
        "`/스킬이름 인자` 스킬이나 슬래시 명령 실행 (예: `/code-review`). `@이름`으로 대상 지정, 없으면 진행 담당\n"
        "`/model 이름` 이 스레드의 모델 지정. `/model`은 현재 값 표시, `/model 기본`은 해제\n"
        "`/effort 단계` 이 스레드의 추론 강도 지정 (low, medium, high, xhigh, max). `/effort 기본`은 해제\n"
        "`/compact @이름` 그 에이전트의 세션 압축. 이름을 빼면 진행 담당\n"
        "`/clear` 이 스레드의 세션을 모두 초기화\n"
        "`/usage` 지금의 주간 사용량과 초기화 시각\n"
        "`/btw @이름 질문` 진행 중인 작업을 멈추지 않고 곁가지 질문에만 답함. 이름을 빼면 진행 담당. 문답은 다른 에이전트가 읽는 대화에 들어가지 않음\n"
        "`/plan 메시지` 계획 모드로 실행. 에이전트가 계획을 올리면 승인/거부 버튼으로 답함"
    )


EMPTY = "(빈 응답)"  # what a turn without text gives back; compared, so never translated
LOCKS: dict[str, asyncio.Lock] = {}
STOPPED: set[str] = set()
MESSAGE_START: dict[tuple, int] = {}  # (thread, agent) -> where the last message begins in its reply, when the front joined several (the web)
CONFIRM_TOOLS = "Read"  # the only tool of the harness's question about control lines: it answers, it does no work
STOPS: dict[str, int] = {}  # thread -> number of stops, so queued messages can tell they were cancelled
RUNNING: dict[str, set] = {}  # thread -> claude processes of the turns in progress
TASKS: set[asyncio.Task] = set()
QUESTIONED: set = set()  # threads where an agent passed a question to the lead in the running chain
CHANNEL_NAMES: dict[str, str] = {}


SYSTEM_EN = (
    "You take part in a team workspace as the agent '{name}'.\n\n{lead}{role}\n\n"
    "Other agents here:\n{others}\nMessages come as '[speaker] text'; [user] is the human.\n"
    "Write only the body of your answer, with no name tag in front. Plain Markdown, concise.\n"
    "To hand over files you made, end the answer with one 'UPLOAD: /absolute/path' line per file.\n"
    "When you need another agent's work or opinion, say in the body what you need and end with the line "
    "'HANDOFF: name' (several names separated by commas). That agent speaks next.\n"
    "When several copies of one role are needed at once, number them as in 'HANDOFF: researcher#1, researcher#2' "
    "and split the work by number in the body. Numbered agents work separately.\n"
    "When nothing needs handing over or the work is done, write no HANDOFF.\n"
    "{asking}"
)
ASKING_EN = (
    "Do not hand over what needs the user's decision: ask the user.\n"
    "When the work cannot go on without the user's answer or decision, end with 'ASK: one sentence for the user' "
    "(one line per question). When the answer is one of fixed choices, write 'ASK: question | choice 1 | choice 2'. "
    "Ask the same in the body too. Write no ASK when there is nothing to ask."
)
LEAD_ONLY_EN = (
    "Only {lead} asks the user. When the work cannot go on without the user's answer or decision, say in the body what is needed "
    "and end with 'HANDOFF: {lead}'. Never write an ASK line."
)
LEAD_EN = (
    "You are the lead here. The user's messages always reach you first. "
    "Understand the request, propose briefly how to proceed, and split the actual work among the right agents. "
    "Answer simple questions you can answer at once yourself, without handing them over.\n\n"
)


def system_prompt(name, members):
    """Role file is read on every turn, so edits apply without a restart."""
    role = role_text(base(name))
    if store.LANG == "en":
        others = "\n".join(f"- {m}: {role_summary(m)}" for m in members if m != name) or "none"
        asking = ASKING_EN if store.asks_user(name, members) else LEAD_ONLY_EN.format(lead=store.LEAD)
        return SYSTEM_EN.format(name=name, lead=LEAD_EN if name == store.LEAD else "", role=role, others=others, asking=asking)
    others = "\n".join(f"- {m}: {role_summary(m)}" for m in members if m != name) or "없음"
    lead = (
        "너는 이 채널의 진행 담당이다. 사용자의 메시지는 항상 네가 먼저 받는다. "
        "요청을 파악해 어떻게 진행할지 짧게 제안하고, 실제 작업은 맞는 에이전트에게 할 일을 나눠 넘긴다. "
        "네가 바로 답할 수 있는 간단한 질문은 넘기지 않고 직접 답한다.\n\n"
    )
    return (
        f"너는 Slack 채널에서 '{name}' 역할로 참여한다.\n\n{lead if name == store.LEAD else ''}{role}\n\n"
        f"같은 채널의 다른 에이전트:\n{others}\n메시지는 '[화자] 내용' 형식으로 전달된다.\n"
        "답변 본문만 작성하고 앞에 이름표를 붙이지 않는다. 일반 Markdown으로 간결하게 쓴다.\n"
        "만든 파일을 Slack에 올리려면 답변 마지막에 'UPLOAD: 절대경로' 줄을 파일마다 한 줄씩 적는다.\n"
        "다른 에이전트의 작업이나 의견이 필요하면 무엇을 해달라는지 본문에 적고, 답변 마지막 줄에 "
        "'HANDOFF: 이름'을 적는다 (여러 명은 쉼표로 구분). 그 에이전트가 이어서 발언한다.\n"
        "같은 역할 여러 명이 동시에 필요하면 'HANDOFF: 연구원#1, 연구원#2'처럼 번호를 붙이고, "
        "본문에 번호별로 할 일을 나눠 적는다. 번호가 붙은 에이전트는 각자 따로 일한다.\n"
        "넘길 필요가 없거나 일이 끝났으면 HANDOFF를 쓰지 않는다.\n"
        + (
            "사용자의 결정이 필요한 일은 넘기지 말고 사용자에게 묻는다.\n"
            "사용자의 답이나 결정이 있어야 일이 이어질 때는 답변 마지막에 'ASK: 사용자에게 묻는 내용 한 문장'을 적는다 "
            "(여러 개면 한 줄에 하나씩). 고를 수 있는 답이 정해져 있으면 'ASK: 질문 | 선택지1 | 선택지2'처럼 |로 나눠 적는다. "
            "본문에도 같은 질문을 써 둔다. 묻는 것이 없으면 ASK를 쓰지 않는다."
            if store.asks_user(name, members)
            else f"사용자에게 질문하는 것은 {store.LEAD}만 한다. 사용자의 답이나 결정이 있어야 일이 이어질 때는 "
            f"무엇이 필요한지 본문에 적고 답변 마지막 줄에 'HANDOFF: {store.LEAD}'를 적는다. ASK는 쓰지 않는다."
        )
    )


def work_dir(channel, name):
    path = Path(STATE["cwd"].get(channel) or store.DEFAULT_CWD or WORK_DIR / base(name))
    path.mkdir(parents=True, exist_ok=True)
    return path


USAGE_TIMEOUT = 60  # seconds
AGY_WINDOWS = {"weekly": "주간 사용량", "5h": "5시간 사용량"}  # agy bucket window -> label, shown through t(), in this order
USAGE_GROUPS = {"weekly": "주간 사용량", "session": "세션 사용량"}  # shown through t()


def usage_line(limits):
    """One line from the rows of usage_report.rate_limits.limits, grouped as Claude Code groups them."""
    groups = {}
    for row in limits:
        if not isinstance(row, dict) or not isinstance(row.get("percent"), (int, float)):
            continue
        model = ((row.get("scope") or {}).get("model") or {}).get("display_name")
        name = {"weekly_all": t("전체 모델"), "session": ""}.get(row.get("kind"), model or row.get("kind") or "")
        try:
            reset = dt.datetime.fromisoformat(row["resets_at"]).astimezone().strftime("%m/%d %H:%M %Z")
        except (KeyError, TypeError, ValueError):
            reset = None
        group = groups.setdefault(row.get("group") or row.get("kind") or "", {"rows": [], "reset": reset})
        group["rows"].append(f"{name} {row['percent']:.0f}%".strip())
    parts = []
    for key, group in groups.items():
        reset = f" · {t('초기화')} {group['reset']}" if group["reset"] else ""
        parts.append(f"{t(USAGE_GROUPS[key]) if key in USAGE_GROUPS else key + ' ' + t('사용량')}: {' · '.join(group['rows'])}{reset}")
    return " / ".join(parts)


def agy_bucket_text(bucket, label):
    """'<label>: used% · reset' for one agy quota bucket, "" when its remaining_fraction is unusable."""
    rem = bucket.get("remaining_fraction")
    if isinstance(rem, bool) or not isinstance(rem, (int, float)) or not (0 <= rem <= 1):
        return ""
    try:
        at = dt.datetime.fromisoformat(bucket["reset_time"]).astimezone()
        reset = at.strftime("%m/%d %H:%M %Z") if at > dt.datetime.now(at.tzinfo) else None  # an unused bucket reports the 1970 epoch
    except (KeyError, TypeError, ValueError):
        reset = None
    tail = f" · {t('초기화')} {reset}" if reset else ""
    return f"{t(label)}: {(1 - rem) * 100:.0f}%{tail}"


def agy_usage_line(payload):
    """The weekly and, when agy reports it, the 5-hour usage line from 'agy usage --json' for the Gemini group.

    The weekly bucket is required: without it the line is empty, whatever else is there.
    """
    if not isinstance(payload, dict) or ("status" in payload and payload.get("status") != "SUCCESS"):
        return ""
    command = payload.get("command")
    data = command.get("data") if isinstance(command, dict) else None
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return ""
    for group in groups:
        if not isinstance(group, dict):
            continue
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        is_gemini = "gemini" in str(group.get("name") or "").lower() or any(
            isinstance(b, dict) and str(b.get("id") or "").lower().startswith("gemini") for b in buckets
        )
        if not is_gemini:
            continue
        found = {}
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            window = str(bucket.get("window") or "").lower()
            if not window and "weekly" in str(bucket.get("name") or "").lower():
                window = "weekly"
            for key, label in AGY_WINDOWS.items():
                text = agy_bucket_text(bucket, label) if window == key and key not in found else ""
                if text:
                    found[key] = text
        if "weekly" in found:
            return " / ".join(found[key] for key in AGY_WINDOWS if key in found)
    return ""


async def claude_usage():
    """Ask Claude Code for the plan usage right now. It answers '/usage' itself: no model call, no cost."""
    cmd = [*store.claude_cmd(), "-p", "--output-format", "stream-json", "--verbose"]
    try:
        out = await runner.call(cmd, WORK_DIR, b"/usage", USAGE_TIMEOUT, errors=True)
    except Exception as exc:
        return t("사용량을 가져오지 못함: {why}", why=t("시간 초과") if isinstance(exc, asyncio.TimeoutError) else repr(exc))
    events = []
    for raw in out.splitlines():
        try:
            events.append(json.loads(raw))
        except ValueError:
            continue
    events = [ev for ev in events if isinstance(ev, dict)]
    for ev in events:
        report = ev.get("usage_report") if ev.get("type") == "assistant" else None
        limits = ((report or {}).get("rate_limits") or {}).get("limits") if isinstance(report, dict) else None
        if isinstance(limits, list) and usage_line(limits):
            return usage_line(limits)
    text = next((ev.get("result") for ev in events if ev.get("type") == "result" and isinstance(ev.get("result"), str)), "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines:  # no structured report with this kind of login: show what Claude Code says about the limits
        return "\n".join([line for line in lines if "%" in line][:4] or lines[:3])
    return t("사용량을 가져오지 못함: {why}", why=out.decode(errors="replace").strip()[-300:] or t("출력 없음"))


async def agy_usage():
    """Ask Antigravity CLI (agy) for Gemini quota right now: no model call, no cost."""
    if not store.AGY:
        return ""
    try:
        out = await runner.call([store.AGY, "usage", "--json"], WORK_DIR, b"", USAGE_TIMEOUT)
    except Exception:
        return ""
    try:
        payload = json.loads(out)
    except ValueError:
        return ""
    return agy_usage_line(payload)


async def cmd_usage():
    """Plan usage across active subscriptions: Claude Code, plus Gemini when agy is installed and signed in."""
    claude, agy = await asyncio.gather(claude_usage(), agy_usage())
    return f"Claude Code: {claude} / Gemini: {agy}" if agy else claude


def stop_thread(thread):
    """Stop the handoff chain and kill the turns still running. Returns how many were killed."""
    STOPPED.add(thread)
    STOPS[thread] = STOPS.get(thread, 0) + 1
    HELD.pop(thread, None)
    approvals.cancel(thread)  # buttons still waiting for a click turn into a 'stopped' note
    procs = [p for p in RUNNING.get(thread, ()) if p.returncode is None]
    for proc in procs:
        runner.kill(proc)
    return len(procs)


def model_of(thread, name):
    """The model of an agent's turns in a thread: the thread's /model, else the agent's, else "" (Claude Code's default)."""
    return STATE["overrides"].get(thread, {}).get("model") or AGENTS[base(name)].get("model") or ""


def gemini_session(thread, name):
    """Whether the agent's session in the thread is agy's, or would be resumed by agy (the model was just changed to a
    Gemini one): agy can neither fork nor compact it."""
    key = f"{thread}|{name}"
    engines = (STATE["engines"].get(key, "claude"), store.engine_of(model_of(thread, name)))
    return bool(STATE["sessions"].get(key)) and "agy" in engines


async def run_claude(name, prompt, members, session_id, cwd, progress, thread="", channel="", plan=False, fork=False, tools=None):
    """Run one headless Claude Code turn, streaming partial text to progress(). Returns (text, session_id).

    fork: resume a copy of the session, so the original one is left as it was.
    tools: the only tools of this run instead of the agent's, with no approval host (no token) and no MCP server:
    what is not on the list is refused without asking.
    """
    model = model_of(thread, name)
    if store.engine_of(model) == "agy":  # fork never reaches here: /btw and /compact refuse a Gemini session
        return await agy_engine.run_agy(name, prompt, members, session_id, cwd, progress, thread, channel, plan, tools, model)
    cmd = [*store.claude_cmd(), "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    topic = topic_of(channel)  # memory and instructions are kept by the topic's log folder: Slack passes the channel's id
    told = memory.instructions(topic) if topic else ""  # the topic's instructions, after the role
    told = f"\n\n{t('이 주제의 지시문:')}\n{told}" if told else ""
    cmd += ["--append-system-prompt", system_prompt(name, members) + told, "--add-dir", str(INBOX)]
    agent = AGENTS[base(name)]
    if tools:
        cmd += ["--tools", tools, "--allowedTools", tools, "--strict-mcp-config"]
    elif agent.get("tools"):
        kept = ",".join(item.strip() for item in agent["tools"].split(",") if item.strip() and item.strip() not in GUARDED_TOOLS)
        if kept:
            cmd += ["--allowedTools", kept]
    chosen = STATE["overrides"].get(thread, {})
    if model:
        cmd += ["--model", model]
    if chosen.get("effort"):
        cmd += ["--effort", chosen["effort"]]
    if MAX_BUDGET:
        cmd += ["--max-budget-usd", str(MAX_BUDGET)]
    if MAX_TURNS:
        cmd += ["--max-turns", str(MAX_TURNS)]
    if session_id:
        cmd += ["--resume", session_id] + (["--fork-session"] if fork else [])
    # A permission host is what makes AskUserQuestion and ExitPlanMode available with -p.
    run = f"{thread}|{name}|{time.monotonic_ns()}"
    context = {"channel": channel, "thread": thread, "agent": name, "run": run, "cwd": str(cwd)}
    token = None if tools else approvals.register(context)
    try:
        merged = {}
        if topic:  # the topic's own memory, shared by its sessions
            merged.update(json.loads(memory.settings(topic, STATE["cwd"].get(channel) or store.DEFAULT_CWD)))
        if merged:
            cmd += ["--settings", json.dumps(merged, ensure_ascii=False)]
        if token:
            env = {"PERM_PORT": str(approvals.PORT), "PERM_TOKEN_FILE": str(approvals.token_path(token)), "PERM_CONTEXT": json.dumps(context, ensure_ascii=False)}
            server = {"command": sys.executable, "args": [str(PKG / "permission_server.py")], "env": env}
            cmd += ["--mcp-config", json.dumps({"mcpServers": {"perm": server}}, ensure_ascii=False)]
            cmd += ["--permission-prompt-tool", "mcp__perm__approve"]
            cmd += ["--permission-mode", "plan" if plan else "default"]
        elif plan:
            cmd += ["--permission-mode", "plan"]
        proc = await runner.start(cmd, cwd)
    except BaseException:
        if token:
            approvals.release(token)
        raise
    RUNNING.setdefault(thread, set()).add(proc)
    if thread in STOPPED:  # stopped while this process was being created: it was not on the list to kill
        runner.kill(proc)
    await runner.feed(proc, prompt)
    try:
        result, junk = await runner.read_stream(proc, progress)  # no time limit: /stop ends a turn
    finally:
        RUNNING[thread].discard(proc)
        approvals.APPROVED.discard(run)
        approvals.REJECTED.discard(run)
        if token:
            approvals.release(token)
    if result is None and thread in STOPPED:
        return t("(중단됨)"), session_id
    if result is None:
        return t("(실행 오류: {why})", why=junk.strip() or t("결과 없음")), session_id
    text = result.get("result") or EMPTY
    if result.get("is_error") and not result.get("result"):  # e.g. max_turns or max_budget_usd reached
        text = t("(오류로 끝남: {why})", why="; ".join(result.get("errors") or []) or result.get("subtype"))
    return text, result.get("session_id") or session_id


def live_updater(client, channel, thread, ts, look):
    """Progress callback that streams into Slack, at most once per STREAM_INTERVAL.

    A long answer rolls over into new replies, so earlier text stays visible.
    Returns the callback, the list of live message timestamps and a heartbeat coroutine
    that shows elapsed time while the agent produces no visible output.
    """
    last, sent, shown, began = 0.0, [ts], "", time.monotonic()

    async def heartbeat():
        while True:
            await asyncio.sleep(HEARTBEAT)
            if time.monotonic() - last < HEARTBEAT:
                continue
            note = t("_작업 중... {m}분 {s}초 경과_", m=int(time.monotonic() - began) // 60, s=int(time.monotonic() - began) % 60)
            try:
                await client.chat_update(channel=channel, ts=sent[-1], text=(shown + "\n" + note).strip())
            except Exception as exc:
                print(f"heartbeat update failed: {exc!r}", flush=True)

    async def progress(text, tool, status=None):
        nonlocal last, shown
        if time.monotonic() - last < STREAM_INTERVAL and not status:  # a status of its own is shown at once
            return
        last = time.monotonic()
        status = status or (t("_{tool} 사용 중..._", tool=tool) if tool else t("_작성 중..._"))
        try:
            parts = chunks(to_mrkdwn(text), LIVE_CHUNK)
            while len(sent) < len(parts):
                await client.chat_update(channel=channel, ts=sent[-1], text=parts[len(sent) - 1])
                more = await client.chat_postMessage(channel=channel, thread_ts=thread, text=t("_작성 중..._"), **look)
                sent.append(more["ts"])
            shown = parts[-1]
            await client.chat_update(channel=channel, ts=sent[-1], text=(shown + "\n" + status).strip())
        except Exception as exc:  # a missed progress update (e.g. rate limit) must not fail the turn
            print(f"progress update failed: {exc!r}", flush=True)

    return progress, sent, heartbeat


async def upload_files(client, channel, thread, paths, cwd):
    """Upload files the agent named, only from the work folders and the configured upload_dirs."""
    roots = [d.resolve() for d in (cwd, WORK_DIR, *UPLOAD_DIRS)]
    for raw in paths:
        path = Path(raw).expanduser().resolve()
        if not path.is_file() or not any(path.is_relative_to(root) for root in roots):
            await say(client, channel, thread, t("업로드 거부 (허용된 폴더 밖이거나 없는 파일): `{path}`", path=raw))
            continue
        await client.files_upload_v2(channel=channel, thread_ts=thread, file=str(path), title=path.name)


async def deliver(client, channel, thread, live, parts, look):
    """Replace the live messages with the final answer; long answers are posted fresh instead."""
    updated = False
    if len(live) == 1 and len(parts[0].encode()) <= UPDATE_LIMIT:
        try:
            await client.chat_update(channel=channel, ts=live[0], text=parts[0])
            updated = True
        except Exception as exc:
            print(f"final update failed, posting instead: {exc!r}", flush=True)
    if not updated:
        for ts in live:
            await client.chat_delete(channel=channel, ts=ts)
    for part in parts[1 if updated else 0 :]:
        await client.chat_postMessage(channel=channel, thread_ts=thread, text=part, **look)


async def agent_turn(client, channel, thread, name, members, slash=None, plan=False):
    """Run one agent turn: post and record its reply. Returns the agents it hands off to.

    slash is a '/skill args' command from the user. It has to open the prompt for Claude Code to expand it.
    plan runs the turn in plan mode: the agent's plan comes back as an approval request.
    """
    key = f"{thread}|{name}"
    cwd = work_dir(channel, name)
    transcript = STATE["threads"].get(thread, [])
    now = store.engine_of(model_of(thread, name))
    if plan and now == "agy":  # refused before anything changes: the session, its CLI and what the agent has read stay
        await say(client, channel, thread, agy_engine.plan_refused())
        return []
    if STATE["sessions"].get(key) and STATE["engines"].get(key, "claude") != now:  # a session of one CLI cannot go on in the other: a new one gets the whole talk (with no session, as after /clear, the cursor stays)
        STATE["sessions"].pop(key, None)
        STATE["cursors"].pop(key, None)
    STATE["engines"][key] = now  # before the run: a turn stopped early keeps the session it opened (web_engine.live_turn)
    fresh = key not in STATE["cursors"]  # a new agent session handed the whole talk: its own earlier replies are part of it
    unseen = [m for m in transcript[STATE["cursors"].get(key, 0) :] if m[0] != name or fresh]
    STATE["cursors"][key] = len(transcript)
    speaker_tag = lambda speaker: "user" if speaker == "사용자" and store.LANG == "en" else speaker
    prompt = "\n\n".join(f"[{speaker_tag(speaker)}] {text}" for speaker, text in unseen) or t("(새 메시지 없음. 이어서 발언할 것.)")
    if slash:  # the last unseen message is the command itself
        earlier = "\n\n".join(f"[{speaker_tag(speaker)}] {text}" for speaker, text in unseen[:-1])
        prompt = slash + (f"\n\n{t('(이 명령 전에 스레드에 올라온 메시지)')}\n{earlier}" if earlier else "")
    look = {"username": name, "icon_emoji": AGENTS[base(name)].get("emoji", ":robot_face:")}
    live = await client.chat_postMessage(channel=channel, thread_ts=thread, text=t("_작업 중..._"), **look)
    progress, sent, heartbeat = live_updater(client, channel, thread, live["ts"], look)
    beat, began = asyncio.create_task(heartbeat()), time.monotonic()
    print(f"turn start {name} thread {thread}", flush=True)
    MESSAGE_START.pop((thread, name), None)  # left by a run that failed before its reply was settled: never read for this one
    try:
        session = STATE["sessions"].get(key)
        reply, session_id = await run_claude(name, prompt, members, session, cwd, progress, thread, channel, plan)
    except Exception as exc:
        await client.chat_update(channel=channel, ts=sent[-1], text=t("(오류: {why})", why=exc))
        raise
    finally:
        beat.cancel()
        print(f"turn end {name} thread {thread} after {time.monotonic() - began:.0f}s", flush=True)
    orders, note, session_id, sending = await settle_orders(name, members, session_id, cwd, progress, thread, channel, reply)
    uploads = UPLOAD_RE.findall(reply) if sending else []
    wanted = [n for line in HANDOFF_RE.findall(orders) for n in re.split(r"[,\s@]+", line)]
    handoff = list(dict.fromkeys(n for n in wanted if INSTANCE_RE.fullmatch(n) and base(n) in members and n != name))
    asks = ASK_RE.findall(orders)
    passed = [] if store.asks_user(name, members) else asks  # another agent's questions go to the lead, which asks the user
    if passed:
        asks = []
        QUESTIONED.add(thread)
        if store.LEAD not in {base(n) for n in handoff}:
            handoff.append(store.LEAD)
    text = (controls.without_orders(reply) if note else HANDOFF_RE.sub("", UPLOAD_RE.sub("", ASK_RE.sub("", reply))).strip()) or t("(본문 없음)")
    kind = ERROR if ERROR_RE.match(text) else QUESTION if asks else ANSWER
    if note:
        text += "\n\n" + note
    text += "".join("\n\n" + ask_note(ask) for ask in asks)
    text += "".join("\n\n" + t("_질문은 {lead}에게 넘김: {ask}_", lead=store.LEAD, ask=ask) for ask in passed)
    if handoff:
        text += "\n\n" + t("_→ {names}에게 넘김_", names=", ".join(handoff))
    STATE["sessions"][key] = session_id
    record(await channel_name(client, channel), thread, name, text, kind)
    await deliver(client, channel, thread, sent, chunks(to_mrkdwn(text)), look)
    await upload_files(client, channel, thread, uploads, cwd)
    return handoff


def stopped(thread, name):
    """Whether the user stopped this agent's turn. The web stops one agent too (web_engine.halt)."""
    return thread in STOPPED


async def settle_orders(name, members, session_id, cwd, progress, thread, channel, reply):
    """What the HANDOFF and ASK lines of a reply come to. Returns (orders, note, session id, whether its uploads go).

    orders: the text whose control lines count. note: the line put under the reply, "" when nothing was asked.
    HANDOFF or ASK lines away from the end of the last message, outside code blocks: the agent is asked once, in its
    session and with Read only, what it meant. Then only the end of its answer counts; of the reply itself when the
    question failed; nothing at all when the user stopped the turn meanwhile.
    """
    start = MESSAGE_START.pop((thread, name), 0)
    stray = controls.stray(reply, start)
    if not stray:
        return reply, "", session_id, True
    await progress(reply, None, t("_제어 줄 확인 중..._"))

    async def quiet(text, tool):  # the answer is not shown while it is written: the reply stays in view
        pass

    try:
        answer, session_id = await run_claude(name, controls.question(stray), members, session_id, cwd, quiet, thread, channel, tools=CONFIRM_TOOLS)
    except Exception as exc:
        print(f"control line question failed: {exc!r}", flush=True)
        answer = None
    again = MESSAGE_START.pop((thread, name), 0)  # the answer's own last message
    if stopped(thread, name):
        return "", t("_제어 줄 확인 중 멈춤: 넘김과 질문 없음_"), session_id, False
    if answer is None or ERROR_RE.match(answer):  # the run failed
        return controls.end_block(reply, start), controls.note(None), session_id, True
    return controls.end_block(answer, again), controls.note(answer), session_id, True


def lead_only(request):
    """The refusal for a question card (AskUserQuestion) of an agent that is not the lead: only the lead asks the user."""
    agent = request.get("agent") or ""
    if request.get("tool_name") != "AskUserQuestion" or store.asks_user(agent, members_of(request.get("channel"))):
        return None
    return {"behavior": "deny", "message": t("사용자에게 질문하는 것은 {lead}만 함. 필요한 것을 본문에 적고 HANDOFF: {lead}로 넘길 것.", lead=store.LEAD)}


def called_in(text, members):
    """Agents mentioned as @이름 or as numbered copies (@이름#1 @이름#2)."""
    found = [m.group(1) for m in MENTION_RE.finditer(text)]
    return list(dict.fromkeys(n for n in found if base(n) in members))


def members_of(channel):
    """Agents of a channel. A channel with no explicit selection gets every agent."""
    return [m for m in STATE["channels"].get(channel, []) if m in AGENTS] or list(AGENTS)


def topic_of(channel):
    """The log folder of a channel: its name, once channel_name looked it up (the web passes the folder itself)."""
    return CHANNEL_NAMES.get(channel, channel) if channel else ""


async def channel_name(client, channel):
    if channel not in CHANNEL_NAMES:
        info = await client.conversations_info(channel=channel)
        CHANNEL_NAMES[channel] = info["channel"]["name"]
    return CHANNEL_NAMES[channel]


async def say(client, channel, thread, text):
    await client.chat_postMessage(channel=channel, thread_ts=thread, text=text)


def cmd_assign(channel, args):
    unknown = [a for a in args if a not in AGENTS]
    if unknown or not args:
        return t("알 수 없는 에이전트: {names}", names=", ".join(unknown) or t("(이름 없음)"))
    STATE["channels"][channel] = args
    save_state()
    return t("배정 완료: {names}", names=", ".join(args))


def cmd_cwd(channel, args):
    if not args:
        return t("작업 폴더: `{path}`", path=STATE["cwd"].get(channel) or store.DEFAULT_CWD or t("(역할별 기본 폴더)"))
    if args[0] == "reset":
        STATE["cwd"].pop(channel, None)
        save_state()
        return t("작업 폴더 지정을 해제함.")
    path = Path(" ".join(args)).expanduser()
    if not path.is_dir():
        return t("폴더가 없음: `{path}`", path=path)
    STATE["cwd"][channel] = str(path.resolve())
    save_state()
    return t("작업 폴더: `{path}`", path=path.resolve())


def busy(thread):
    return bool(LOCKS.get(thread) and LOCKS[thread].locked())


def cmd_option(thread, key, args):
    """/model / /effort: a per-thread choice that wins over the agent's own setting."""
    chosen = STATE["overrides"].setdefault(thread, {})
    if not args:
        reply = f"{key}: `{chosen.get(key) or t('기본')}`"
    elif args[0] in RESET:
        chosen.pop(key, None)
        reply = t("{key} 지정을 해제함.", key=key)
    elif key == "effort" and args[0] not in EFFORTS:
        reply = t("알 수 없는 단계: `{value}`. 가능한 값: {values}, 기본", value=args[0], values=", ".join(EFFORTS))
    elif key == "model" and not MODEL_RE.fullmatch(args[0]):
        reply = t("모델 이름으로 쓸 수 없음: `{value}`", value=args[0])
    else:
        chosen[key] = args[0]
        reply = t("{key}: `{value}` (이 스레드의 다음 턴부터 적용)", key=key, value=args[0])
    if not chosen:
        del STATE["overrides"][thread]
    save_state()
    return reply


def cmd_clear(thread):
    """Forget the sessions of a thread. The transcript stays, but agents are not fed the old messages again."""
    if busy(thread):
        return t("진행 중인 작업이 있음. `/stop`으로 끝낸 뒤 다시 시도할 것.")
    keys = [k for k in STATE["sessions"] if k.startswith(f"{thread}|")]
    if not keys:
        return t("초기화할 세션이 없음.")
    for key in keys:
        del STATE["sessions"][key]
    save_state()
    return t("세션 {n}개를 초기화함. 에이전트는 다음 메시지부터 이전 대화를 기억하지 못함.", n=len(keys))


def compact_target(channel, thread, args):
    """(agent, problem) of '/compact [@이름]': the lead when no name is given; problem when it has no session here."""
    name = args[0].lstrip("@") if args else store.LEAD
    if base(name) not in AGENTS or not STATE["sessions"].get(f"{thread}|{name}"):
        return name, t("압축할 세션이 없음: {name}", name=name)
    return name, None


async def compact_session(client, channel, thread, name):
    """Run /compact in one agent's session. The caller holds the thread's lock. Returns the report."""

    async def quiet(text, tool):
        pass

    key = f"{thread}|{name}"
    if gemini_session(thread, name):
        return t("Gemini 세션에서는 지원하지 않음: {command}", command="/compact")
    STOPPED.discard(thread)
    await say(client, channel, thread, t("_{name} 세션 압축 중..._", name=name))
    reply, session_id = await run_claude(name, "/compact", members_of(channel), STATE["sessions"][key], work_dir(channel, name), quiet, thread, channel)
    STATE["sessions"][key] = session_id
    save_state()
    return t("{name} 세션을 압축함.", name=name) if reply == EMPTY else t("{name} 세션 압축 결과: {reply}", name=name, reply=reply)


async def cmd_compact(client, channel, thread, args):
    """Run /compact in one agent's session of this thread. Refused while a turn runs (the web waits instead)."""
    name, problem = compact_target(channel, thread, args)
    if problem:
        return problem
    if busy(thread):
        return t("진행 중인 작업이 있음. 끝난 뒤 다시 시도할 것.")
    async with LOCKS.setdefault(thread, asyncio.Lock()):
        return await compact_session(client, channel, thread, name)


BTW_TOOLS = "Read,Grep,Glob"  # a side question may look at files, never change them or run anything
BTW_EN = "(A side question, apart from the running work: answer only this, briefly. Write no HANDOFF, ASK or UPLOAD lines.)\n"
BTW_KO = "(곁가지 질문. 진행 중인 작업과 별개로 이 질문에만 짧게 답할 것. HANDOFF, ASK, UPLOAD 줄은 쓰지 말 것.)\n"


def btw_usage():
    return t("`/btw 질문` 또는 `/btw @이름 질문`으로 쓸 것.")


def btw_target(channel, text):
    """(agent, question) of '/btw [@name] question': the lead when no name is given. The question is "" when there is none."""
    members = members_of(channel)
    rest = text[len("/btw") :].strip()
    target = TARGET_RE.match(rest)
    name = target.group(1) if target and base(target.group(1)) in members else None
    question = rest[target.end() :].strip() if name else rest
    return name or (store.LEAD if store.LEAD in members else members[0]), question


async def btw_reply(channel, thread, name, question, progress=None):
    """One agent's answer to a side question, from a copy of its session; with no session yet, from the thread's talk.

    The running work goes on, and neither the question nor the answer enters the transcript: the others never read it,
    and the answer's HANDOFF, ASK and UPLOAD lines are dropped. The run may only read (BTW_TOOLS) and asks no approval.
    progress(text, tool) gets the answer as it is written.
    """
    members = members_of(channel)
    if gemini_session(thread, name):
        return t("Gemini 세션에서는 지원하지 않음: {command}", command="/btw")
    session = STATE["sessions"].get(f"{thread}|{name}")
    talk = "" if session else "\n\n".join(f"[{speaker}] {said}" for speaker, said in STATE["threads"].get(thread, []))
    intro = t("(지금까지의 스레드 대화)")
    prompt = (f"{intro}\n{talk}\n\n" if talk else "") + (BTW_EN if store.LANG == "en" else BTW_KO) + question

    async def quiet(text, tool):
        pass

    if not busy(thread):  # a /stop of earlier work would kill this run as it starts
        STOPPED.discard(thread)
    reply, _ = await run_claude(name, prompt, members, session, work_dir(channel, name), progress or quiet, thread, channel, fork=bool(session), tools=BTW_TOOLS)
    return HANDOFF_RE.sub("", UPLOAD_RE.sub("", ASK_RE.sub("", reply))).strip() or t("(본문 없음)")


async def cmd_btw(channel, thread, text):
    """/btw [@name] question as a text command (Slack): btw_target and btw_reply. The web shows it in a panel of its own."""
    name, question = btw_target(channel, text)
    if not question:
        return btw_usage()
    answer = await btw_reply(channel, thread, name, question)
    return f"`/btw` {question}\n\n*{name}*: {answer}"  # not in _..._: the web takes that for a working note


def parse_skill(text, members):
    """'/name @a @b args' -> ('/name args', [a, b]).

    Only the mentions right after the name pick agents. The rest is the argument, passed on as typed
    except for Slack's own escaping (&amp; and <url|label>).
    """
    match = SKILL_RE.fullmatch(text)
    rest, called = match.group(2), []
    while target := TARGET_RE.match(rest):
        name = target.group(1)
        if name not in ("모두", "all") and base(name) not in members:
            break
        called += members if name in ("모두", "all") else [name]
        rest = rest[target.end() :]
    rest = re.sub(r"<(https?://[^|>\s]+)(?:\|[^>]*)?>", r"\1", rest.strip())
    rest = rest.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return f"{match.group(1)} {rest}".strip(), list(dict.fromkeys(called))


async def command(client, channel, thread, text, in_thread=True):
    """Handle a '/' text command. in_thread is False for a message at the top of a channel."""
    parts = text.split()
    cmd, args = parts[0], parts[1:]
    if cmd in THREAD_ONLY and not in_thread:  # a top-level message is a thread of its own
        reply = t("`{cmd}`는 대화 스레드 안에서 쓸 것. 채널에 바로 쓰면 적용할 대화가 없음.", cmd=cmd)
    elif cmd == "/agents":
        reply = t("전체: {all}\n이 채널: {here}", all=", ".join(AGENTS), here=", ".join(members_of(channel)))
    elif cmd == "/assign":
        reply = cmd_assign(channel, args)
    elif cmd == "/cwd":
        reply = cmd_cwd(channel, args)
    elif cmd == "/stop":
        reply = t("중단함. 실행 중이던 작업 {n}개를 끝냄.", n=stop_thread(thread))
    elif cmd in ("/model", "/effort"):
        reply = cmd_option(thread, cmd[1:], args)
    elif cmd == "/btw":
        reply = await cmd_btw(channel, thread, text)
    elif cmd == "/usage":
        reply = await cmd_usage()
    elif cmd == "/clear":
        reply = cmd_clear(thread)
    elif cmd == "/compact":
        reply = await cmd_compact(client, channel, thread, args)
    else:
        reply = help_text()
    await say(client, channel, thread, reply)


def role_summary(name):
    return (role_text(name).splitlines() or [name])[0]


ROUTER_EN = (
    "Pick the agent that should handle the message below. Use no tools; answer at once.\n"
    "Usually one. Several only when independent views are needed at the same time. Follow-up work is handed over by the agent itself, so pick only who starts.\n"
    "Last speaker: {last} (a follow-up to an earlier answer goes to the same agent)\n\n"
    "Agents:\n{roster}\n\nMessage:\n{text}"
)


async def route(thread, text, members):
    """Pick who should answer an unaddressed message. Falls back to the last speaker or the first member."""
    spoken = [s for s, _ in STATE["threads"].get(thread, []) if s in members]
    fallback = [spoken[-1] if spoken else members[0]]
    if not ROUTER or len(members) == 1:
        return fallback
    roster = "\n".join(f"- {m}: {role_summary(m)}" for m in members)
    prompt = ROUTER_EN.format(last=spoken[-1] if spoken else "none", roster=roster, text=text) if store.LANG == "en" else (
        "아래 메시지를 처리할 에이전트를 고른다. 도구를 쓰지 말고 바로 답한다.\n"
        "보통 한 명. 서로 독립적인 관점이 동시에 필요할 때만 여러 명. 후속 작업은 맡은 에이전트가 직접 넘기므로 첫 담당만 고른다.\n"
        f"직전 발언자: {spoken[-1] if spoken else '없음'} (앞선 답에 대한 후속 질문이면 같은 에이전트)\n\n"
        f"에이전트 목록:\n{roster}\n\n메시지:\n{text}"
    )
    items = {"type": "string", "enum": members}
    schema = {"type": "object", "properties": {"agents": {"type": "array", "items": items}}, "required": ["agents"]}
    cmd = [*store.claude_cmd(), "-p", "--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False)]
    if ROUTER_MODEL:
        cmd += ["--model", ROUTER_MODEL]
    cwd = WORK_DIR / "router"
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        out = await runner.call(cmd, cwd, prompt.encode(), 90)
        chosen = json.loads(out)["structured_output"]["agents"]
        picked = list(dict.fromkeys(n for n in chosen if n in members))
    except Exception as exc:
        print(f"router failed, using {fallback}: {exc!r}", flush=True)
        return fallback
    return picked or fallback


async def run_step(client, channel, thread, names, members, slash=None, plan=False):
    """Run agents in parallel. Returns the de-duplicated agents they hand off to."""
    turns = [agent_turn(client, channel, thread, name, members, slash, plan) for name in names]
    following = []
    for result in await asyncio.gather(*turns, return_exceptions=True):
        if isinstance(result, Exception):
            await say(client, channel, thread, t("(오류: {why})", why=result))
        else:
            following += [n for n in result if n not in following]
    return following


HELD: dict[str, dict] = {}  # thread -> {agent: transcript length when its handoff was held back for a waiting message of the user}


def users_waiting(thread):
    """True when a message of the user waits behind the chain: it goes before the handoffs left. The web sets this; Slack keeps its order."""
    return False


def hold(thread, names):
    """Keep handoffs for after the user's waiting message."""
    at, held = len(STATE["threads"].get(thread, [])), HELD.setdefault(thread, {})
    for name in names:
        held.setdefault(name, at)


def resume(thread):
    """The handoffs held back, without the agents that spoke since: their turn already came."""
    transcript = STATE["threads"].get(thread, [])
    return [name for name, at in HELD.pop(thread, {}).items() if all(speaker != name for speaker, _ in transcript[at:])]


async def run_chain(client, channel, thread, starters, members, slash=None, plan=False):
    """Run agents, following their handoffs, for at most MAX_ROUNDS steps. slash and plan apply to the starters only.

    Between steps a waiting message of the user goes first: the handoffs left are held, and run as a chain of their own
    once the chain of that message is over.
    """
    STOPPED.discard(thread)
    QUESTIONED.discard(thread)
    begin = len(STATE["threads"].get(thread, []))
    step, status, current, yielded = 0, None, starters, False
    while thread not in STOPPED and step < MAX_ROUNDS:
        if not current:  # the chain ran out with no handoff: the lead gives the last answer, unless it was the one who spoke last (or a command ran)
            if not (step and store.LEAD in members and slash is None and store.LEAD not in {base(n) for n in last}):
                break
            current = [store.LEAD]
        if step and users_waiting(thread):
            hold(thread, current)
            current, yielded = [], True
            break
        step += 1
        if step == 2:
            status = await client.chat_postMessage(
                channel=channel, thread_ts=thread, text=t("에이전트 협업 진행 중"), blocks=stop_blocks(thread, step)
            )
        elif status:
            await client.chat_update(channel=channel, ts=status["ts"], text=t("에이전트 협업 진행 중"), blocks=stop_blocks(thread, step))
        last = current
        current = await run_step(client, channel, thread, current, members, slash if step == 1 else None, plan and step == 1)
    lead_turn = [n for n in current if base(n) == store.LEAD] if step >= MAX_ROUNDS and thread in QUESTIONED and thread not in STOPPED else []
    if lead_turn:  # a question passed in the last step: the lead still gets its turn to ask the user
        current = [n for n in current if n not in lead_turn]
        await run_step(client, channel, thread, lead_turn, members)
    elif step >= MAX_ROUNDS and slash is None and thread not in STOPPED and not yielded and store.LEAD in members and store.LEAD not in {base(n) for n in last}:
        current += await run_step(client, channel, thread, [store.LEAD], members)  # the step limit: the lead still gives the last answer; its handoffs are not followed, and show as work left
    if status:
        done = t("중단됨.") if thread in STOPPED else t("협업 종료 ({n}단계).", n=step)
        if current and step >= MAX_ROUNDS and thread not in STOPPED:
            done = t("최대 단계({n})에 도달해 멈춤. 이어가려면 메시지를 보낼 것.", n=MAX_ROUNDS)
        await client.chat_update(channel=channel, ts=status["ts"], text=done, blocks=[])
    if step and thread not in STOPPED:  # the chain's talk, from the user's message that started it
        talk = STATE["threads"].get(thread, [])
        begin = next((i for i in range(begin - 1, -1, -1) if talk[i][0] == "사용자"), begin)
        learn.start(topic_of(channel), list(talk[begin:]), STATE["cwd"].get(channel) or store.DEFAULT_CWD)
    held = [] if yielded or thread in STOPPED or users_waiting(thread) else resume(thread)
    if held:  # the handoffs that waited for this chain: a chain of their own, with its own steps
        await run_chain(client, channel, thread, held, members)


def stop_blocks(thread, step):
    button = {"type": "button", "action_id": "stop_discussion", "value": thread, "style": "danger"}
    button["text"] = {"type": "plain_text", "text": t("중단")}
    text = {"type": "mrkdwn", "text": t("에이전트 협업 진행 중 ({step}/{n}단계)", step=step, n=MAX_ROUNDS)}
    return [{"type": "section", "text": text, "accessory": button}]
