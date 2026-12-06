"""The Claude turns of engine.run_claude on the Agent SDK, and what only the SDK gives: /context, /mcp, rewinding files, replies between turns.

sdk_engine holds the sessions; this module turns an agent's turn into the spec of a session and its answer into what the engine records.
"""

import asyncio
import json
import re
import time

from . import approvals, memory, runner, sdk_engine, store
from . import engine as core  # engine imports this module: its names are read when a function runs
from .i18n import t

CHECKPOINTS_KEPT = 200  # turns per agent session whose start can be gone back to


async def run(name, prompt, members, session_id, cwd, progress, thread, channel, plan, fork, tools, model):
    """run_claude on the SDK: the same inputs as the flags of claude -p, kept in a session between turns. Returns (text, session id)."""
    topic = core.topic_of(channel)
    told = memory.instructions(topic) if topic else ""
    told = f"\n\n{t('이 주제의 지시문:')}\n{told}" if told else ""
    agent = core.AGENTS[store.base(name)]
    kept = [item.strip() for item in (agent.get("tools") or "").split(",") if item.strip() and item.strip() not in core.GUARDED_TOOLS]
    settings = memory.settings(topic, core.STATE["cwd"].get(channel) or store.DEFAULT_CWD) if topic else None
    key = f"{thread}|{name}"
    run_id = f"{key}|{time.monotonic_ns()}"
    context = {"channel": channel, "thread": thread, "agent": name, "run": run_id, "cwd": str(cwd)}
    wanted = [item.strip() for item in tools.split(",") if item.strip()] if tools else None
    spec = {
        "key": key, "once": bool(tools or fork), "prompt": prompt, "model": model, "mode": "plan" if plan else "default",
        "system": core.system_prompt(name, members) + told, "add_dirs": [str(core.INBOX)], "allowed": wanted or kept, "tools": wanted,
        "effort": core.STATE["overrides"].get(thread, {}).get("effort") or None, "budget": core.MAX_BUDGET or None, "turns": core.MAX_TURNS or None,
        "settings": settings, "cwd": str(cwd), "session_id": session_id, "fork": fork, "cli": store.claude_cmd()[0],
    }
    at = len(core.STATE["threads"].get(thread, []))  # the talk this turn starts from: a rewind to a message of it goes back to this turn's start
    turn = await sdk_engine.start_turn(spec, context, approvals.ASK)
    core.RUNNING.setdefault(thread, set()).add(turn)
    if thread in core.STOPPED:
        runner.kill(turn)
    try:
        result, junk = await runner.read_stream(turn, progress)  # no time limit: /stop ends a turn
    finally:
        core.RUNNING[thread].discard(turn)
        approvals.APPROVED.discard(run_id)
        approvals.REJECTED.discard(run_id)
    live = turn.session.session_id or session_id  # a stopped first turn has opened its session: the next turn goes on in it
    if not spec["once"] and turn.user_uuid and live:
        remember(key, live, turn.user_uuid, at, str(cwd))
    return core.turn_result(result, junk, thread, live)


def remember(key, session_id, uuid, at, cwd):
    """Keep the point a turn started from, with the session and the folder it belongs to, so it can be gone back to after a restart too."""
    kept = core.STATE.setdefault("checkpoints", {})
    entry = kept.get(key)
    if not entry or entry.get("session") != session_id:
        entry = kept[key] = {"session": session_id, "points": []}
    entry["cwd"] = cwd  # a session is found by the folder it ran in
    entry["points"] = [*entry["points"], {"uuid": uuid, "at": at}][-CHECKPOINTS_KEPT:]
    store.save_state()


def points_of(thread, name):
    """The turn starts that can be gone back to in the agent's session of a thread, oldest first."""
    entry = core.STATE.get("checkpoints", {}).get(f"{thread}|{name}")
    if not entry or entry.get("session") != core.STATE["sessions"].get(f"{thread}|{name}"):
        return []
    return entry["points"]


async def restore(thread, name, uuids):
    """Put the files an agent's session changed back to what they were at the oldest of uuids (newest first): in its open session,
    else in one opened for it. Turn by turn, newest first: a file first changed in a later turn has no copy at an older point."""
    session = sdk_engine.live_session(thread, name)
    if session:
        for uuid in uuids:
            await session.client.rewind_files(uuid)
        return
    async with sdk_engine.ClaudeSDKClient(sdk_engine.ClaudeAgentOptions(
        cli_path=store.claude_cmd()[0], cwd=core.STATE["checkpoints"][f"{thread}|{name}"]["cwd"], resume=core.STATE["sessions"][f"{thread}|{name}"],
        enable_file_checkpointing=True, extra_args={"replay-user-messages": None}, env=sdk_engine.NO_KEY, strict_mcp_config=True,
    )) as client:
        for uuid in uuids:
            await client.rewind_files(uuid)


NOTHING = "되돌릴 지점이 없음: {name}"
RANGE = "Write, Edit, NotebookEdit로 바꾼 파일만 해당하고, Bash로 바꾼 파일과 서브에이전트가 고친 파일, 대화 내용은 그대로임."


async def cmd_rewind(thread, channel, args):
    """/rewind [@이름]: the files go back to what they were before the agent's last turn. The talk stays as it is."""
    name = args[0].lstrip("@") if args else store.LEAD
    points = points_of(thread, name)
    if not points:
        return t(NOTHING, name=name)
    if core.RUNNING.get(thread):
        return t("진행 중인 작업이 있음. 끝난 뒤 다시 시도할 것.")
    try:
        await restore(thread, name, [points[-1]["uuid"]])
    except Exception as exc:
        return t("되돌리지 못함: {why}", why=f"{type(exc).__name__}: {exc}")
    core.STATE["checkpoints"][f"{thread}|{name}"]["points"].pop()
    store.save_state()
    return t("{name}의 마지막 턴 이전으로 파일을 되돌림. ", name=name) + t(RANGE)


async def rewind_files(thread, channel, index):
    """The files back to before message index of the thread, for every agent that worked after it. Returns the note to show."""
    done, failed = [], []
    for key in [k for k in core.STATE.get("checkpoints", {}) if k.startswith(f"{thread}|")]:
        name = key.split("|", 1)[1]
        after = [p for p in points_of(thread, name) if p["at"] > index]
        if not after:
            continue
        try:
            await restore(thread, name, [p["uuid"] for p in reversed(after)])
        except Exception as exc:
            failed.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        entry = core.STATE["checkpoints"][key]
        entry["points"] = [p for p in entry["points"] if p["at"] <= index]  # what lies after is no longer there to go back to
        done.append(name)
    store.save_state()
    if not done and not failed:
        return t("이 메시지 뒤에 파일을 바꾼 에이전트가 없음.")
    return " ".join([t("파일을 이 메시지 이전으로 되돌림: {names}. ", names=", ".join(done)) + t(RANGE) if done else "", *(t("되돌리지 못함: {why}", why=f) for f in failed)]).strip()


def target(thread, args):
    """(live SDK session, agent name) of '/context [@이름]' and the like: the lead when no name is given."""
    name = args[0].lstrip("@") if args else store.LEAD
    return sdk_engine.live_session(thread, name), name


async def cmd_context(thread, args):
    """/context: the token use of an agent's running session, as a table. None when there is none: Claude Code's own command runs."""
    session, name = target(thread, args)
    return None if session is None else f"*{name}*\n" + sdk_engine.context_table(await session.client.get_context_usage())


async def cmd_mcp(thread, args):
    """/mcp: the MCP servers of an agent's running session and their state, as a table. None when there is no session."""
    session, name = target(thread, args)
    return None if session is None else f"*{name}*\n" + sdk_engine.mcp_table(await session.client.get_mcp_status())


async def record_background(client, channel, thread, name, session_id, reply, events=()):
    """A reply that came between turns (the session went on by itself after a background task finished): recorded like a turn's,
    with its steps in the trace, its uploads sent, and the agents it hands off to started once the thread is free."""
    members = core.members_of(channel)
    text, kind, handoff = core.compose_reply(thread, name, members, reply, reply, "")
    core.STATE["sessions"][f"{thread}|{name}"] = session_id
    core.record(await core.channel_name(client, channel), thread, name, text, kind)
    await core.upload_files(client, channel, thread, core.UPLOAD_RE.findall(reply), core.work_dir(channel, name))
    if handoff:
        async def follow():
            async with core.LOCKS.setdefault(thread, asyncio.Lock()):  # after the turn that runs now
                if thread not in core.STOPPED:
                    await core.run_chain(client, channel, thread, handoff, members)

        core.TASKS.add(task := asyncio.create_task(follow()))
        task.add_done_callback(core.TASKS.discard)
    return handoff


async def slash_answer(thread, name, slash):
    """The answer to '/context' or '/mcp' of the user from the agent's open session; None for any other command or no open session."""
    command = slash.split()[0]
    if command not in ("/context", "/mcp"):
        return None
    return await (cmd_context if command == "/context" else cmd_mcp)(thread, [name])


def install(client, steps=None):
    """Connect the sessions to the front: a reply between turns is recorded through client; steps(channel, thread, agent, events) writes its trace."""
    async def background(thread, agent, channel, text, session_id, events):
        if steps:
            steps(channel, thread, agent, events)
        await record_background(client, channel, thread, agent, session_id, text)

    sdk_engine.BACKGROUND.update(handler=background, running=core.RUNNING)
