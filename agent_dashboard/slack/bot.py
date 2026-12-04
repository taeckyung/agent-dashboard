"""Slack channel <-> Claude Code agents bridge (Socket Mode, no inbound port). Needs the [slack] extra."""

import asyncio
import os
import re
import traceback
import urllib.request
from pathlib import Path

from .. import approvals, store
from ..engine import *  # noqa: F403  (the engine's turns, commands and state, as the Slack front uses them)
from .agent_settings import agent_view, open_settings, settings_view, submit_agent, submit_settings


async def handle(event, client):
    """Entry point for one Slack message event."""
    if event.get("subtype") not in (None, "file_share") or event.get("bot_id") or event.get("user") not in ALLOWED_USERS:
        return
    text = (event.get("text") or "").strip()
    files = event.get("files") or []
    channel = event["channel"]
    thread = event.get("thread_ts") or event["ts"]
    if not text and not files:
        return
    plan = PLAN_RE.fullmatch(text)
    if plan:
        text = plan.group(1).strip()
    skill = SKILL_RE.fullmatch(text)
    if text.startswith("/") and (not skill or skill.group(1)[1:] in COMMANDS):
        await channel_name(client, channel)  # known before any run: memory and instructions are kept by the channel's name (engine.topic_of)
        await command(client, channel, thread, text, bool(event.get("thread_ts")))
        return
    members = members_of(channel)
    print(f"message in {channel} thread {thread}{' (queued behind a running turn)' if busy(thread) else ''}", flush=True)
    if busy(thread) and approvals.waiting(thread):
        await say(client, channel, thread, "_위 버튼에 답해야 작업이 이어짐. 글로는 답할 수 없고, 이 메시지는 그 뒤에 처리함. 그만두려면 `/stop`._")
    elif busy(thread):
        await say(client, channel, thread, "_앞선 작업이 끝나면 이어서 처리함. `/stop`은 진행 중인 작업과 대기 중인 메시지를 모두 취소함._")
    if files:
        saved, failed = await save_files(thread, files)
        if saved:
            text += "\n\n첨부 파일 (Read 도구로 열어 볼 것):\n" + "\n".join(f"- {p}" for p in saved)
        if failed:
            await say(client, channel, thread, f"첨부 파일을 받지 못함: {', '.join(failed)}")
        text = text.strip()
        if not text:
            return
    stops = STOPS.get(thread, 0)
    async with LOCKS.setdefault(thread, asyncio.Lock()):
        if STOPS.get(thread, 0) != stops:  # stopped while waiting: keep the message for context, run nothing
            if skill:
                text = f"(취소되어 실행되지 않은 명령. 누구에 대한 지시도 아님: `{parse_skill(text, members)[0]}`)"
            record(await channel_name(client, channel), thread, "사용자", text)
            return
        everyone = re.search(r"@(모두|all)(?!\w)", text)
        called = list(members) if everyone else called_in(text, members)
        slash = None
        if skill:
            slash, called = parse_skill(text, members)
        if not called and store.LEAD in members:
            called = [store.LEAD]
        elif not called:
            note = await client.chat_postMessage(channel=channel, thread_ts=thread, text="_담당 에이전트 선택 중..._")
            called = await route(thread, text, members)
            await client.chat_delete(channel=channel, ts=note["ts"])
        if slash:  # other agents read the transcript later: it must not look like an order to them
            text = f"({', '.join(called)}에게 직접 실행시킨 명령. 다른 에이전트에 대한 지시가 아니며, 결과는 그 에이전트의 답변 참고: `{slash}`)"
        record(await channel_name(client, channel), thread, "사용자", text)
        await run_chain(client, channel, thread, called, members, slash, bool(plan))


def fetch(url):
    """Download a Slack file with the bot token. Slack answers with a login page when files:read is missing."""
    if not url.startswith("https://files.slack.com/"):
        raise ValueError("Slack 파일 주소가 아님")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ['SLACK_BOT_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=60) as res:
        if "text/html" in res.headers.get("Content-Type", ""):
            raise PermissionError("files:read 권한이 없음")
        data = res.read(MAX_ATTACHMENT + 1)
    if len(data) > MAX_ATTACHMENT:
        raise ValueError("20MB 초과")
    return data


async def save_files(thread, files):
    """Save attachments under INBOX/thread. Returns (saved paths, failure notes)."""
    saved, failed = [], []
    for f in files:
        name = Path(f.get("name") or "file").name
        try:
            data = await asyncio.to_thread(fetch, f.get("url_private_download") or f.get("url_private") or "")
            path = INBOX / thread / f"{f.get('id', 'F')}_{name}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            saved.append(path)
        except Exception as exc:
            print(f"attachment {name} failed: {exc!r}", flush=True)
            failed.append(f"{name} ({exc})")
    return saved, failed


async def start_approvals(client):
    """Listen for permission_server.py. Questions and plans are posted under the asking agent's name."""

    def look(request):
        name = request.get("agent") or ""
        return {"username": name, "icon_emoji": AGENTS.get(base(name), {}).get("emoji", ":robot_face:")}

    async def noted(request, text):  # what the user chose belongs to the transcript the other agents read
        record(await channel_name(client, request["channel"]), request["thread"], "사용자", text)

    return await approvals.serve(client, lambda text: chunks(to_mrkdwn(text)), look, noted)


async def approval_click(client, user, body):
    """A click on a question or plan button."""
    if user not in ALLOWED_USERS:
        return
    note = await approvals.click(client, body["actions"][0])
    if note:
        await client.chat_postEphemeral(channel=body["channel"]["id"], user=user, text=note)


async def guarded(event, client):
    """Run handle() so that a failure reaches the journal and the thread instead of vanishing."""
    try:
        await handle(event, client)
    except Exception as exc:
        traceback.print_exc()
        thread = event.get("thread_ts") or event.get("ts")
        try:
            await say(client, event["channel"], thread, f"(봇 오류: {exc!r})")
        except Exception:
            traceback.print_exc()


async def main():
    from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
    from slack_bolt.async_app import AsyncApp

    app = AsyncApp(token=os.environ["SLACK_BOT_TOKEN"])

    @app.event("message")
    async def on_message(event, client):
        task = asyncio.create_task(guarded(event, client))
        TASKS.add(task)
        task.add_done_callback(TASKS.discard)

    @app.command("/agents")
    async def on_command(ack, body, client, respond):
        await ack()
        error = await open_settings(client, body["user_id"], body["channel_id"], body["trigger_id"])
        if error:
            await respond(error)

    @app.view("agents_settings")
    async def on_submit(ack, body, client, view):
        errors = await submit_settings(client, body["user"]["id"], view)
        if errors:
            await ack(response_action="errors", errors=errors)
        else:
            await ack()

    @app.action("edit_agent")
    async def on_edit(ack, body, client):
        await ack()
        if body["user"]["id"] in ALLOWED_USERS:
            name = body["actions"][0]["selected_option"]["value"]
            view = agent_view(name, body["view"]["private_metadata"])
            await client.views_push(trigger_id=body["trigger_id"], view=view)

    @app.view("agent_edit")
    async def on_agent_submit(ack, body, client, view):
        errors = await submit_agent(client, body["user"]["id"], view)
        if errors:
            await ack(response_action="errors", errors=errors)
        else:
            await ack(response_action="clear")

    @app.action("stop_discussion")
    async def on_stop(ack, body):
        await ack()
        if body["user"]["id"] in ALLOWED_USERS:
            stop_thread(body["actions"][0]["value"])

    @app.action(re.compile(r"(ask|plan|perm)_\w+"))
    async def on_approval(ack, body, client):
        await ack()
        await approval_click(client, body["user"]["id"], body)

    await start_approvals(app.client)
    await AsyncSocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start_async()

