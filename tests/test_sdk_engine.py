"""Claude turns on the Agent SDK, against the real Claude Code CLI and its subscription login (a few cents of haiku).

Run: python3 tests/test_sdk_engine.py   (needs claude-agent-sdk, a logged-in `claude`, no Slack)
"""

import asyncio
import atexit
import json
import os
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
ROOT = Path(__file__).resolve().parent / "run" / f"sdk-{os.getpid()}"
shutil.rmtree(ROOT, ignore_errors=True)
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
(ROOT / "work").mkdir(parents=True)
(ROOT / "yaml.py").write_text("import json\nsafe_load = json.loads\n")
(ROOT / "config.yaml").write_text(
    json.dumps(
        {
            "language": "ko", "lead": "개발자", "log_dir": str(ROOT / "logs"), "work_dir": str(ROOT / "work"), "router": False,
            "agents": {"개발자": {"model": "haiku", "tools": "Read,Edit,Write,Glob,Grep,Bash"}},
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)
os.environ["AGENT_DASHBOARD_HOME"] = str(ROOT)
os.environ["ANTHROPIC_API_KEY"] = "sk-must-be-dropped"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(ROOT))

from agent_dashboard import approvals, engine, sdk_engine, sdk_run, store  # noqa: E402

FAILED = []
WORK = ROOT / "work"


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    if not cond:
        FAILED.append(name)


class FakeClient:
    def __init__(self):
        self.msgs, self.n = {}, 0

    async def chat_postMessage(self, **kw):
        self.n += 1
        self.msgs[str(self.n)] = dict(kw)
        return {"ts": str(self.n)}

    async def chat_update(self, channel, ts, text, **kw):
        self.msgs[ts].update(text=text, **kw)

    async def conversations_info(self, channel):
        return {"channel": {"name": channel}}

    async def files_upload_v2(self, **kw):
        pass


async def until(cond, limit=60.0):
    deadline = asyncio.get_running_loop().time() + limit
    while asyncio.get_running_loop().time() < deadline:
        if cond():
            return
        await asyncio.sleep(0.05)
    raise TimeoutError("timed out waiting for condition")


async def quiet(_text, _tool):
    pass


def run(prompt, thread, session=None, **kw):
    return engine.run_claude("개발자", prompt, ["개발자"], session, WORK, kw.pop("progress", quiet), thread, "C1", **kw)


async def main():
    check("the SDK engine is on by default", sdk_engine.enabled())
    store.CFG["claude_bin"] = ["python3", "cli.js"]
    check("a claude_bin of an interpreter and a script stays on claude -p", not sdk_engine.enabled())
    store.CFG.pop("claude_bin")
    client = FakeClient()
    noted = []

    async def note(request, text):
        noted.append(text)

    await approvals.serve(client, lambda text: [text], noted=note)
    key = "T1|개발자"

    seen = []

    async def watch(text, tool):
        seen.append(tool)

    reply, session = await run("정확히 'OK-1' 이라고만 답할 것.", "T1", progress=watch)
    first = sdk_engine.SESSIONS.get(key)
    check("a turn returns its text and a session id, with an API key in the environment that must not be used", "OK-1" in reply and bool(session) and os.environ.get("ANTHROPIC_API_KEY") == "sk-must-be-dropped")
    check("the live progress callback saw the text of the turn", len(seen) > 0)
    reply2, session2 = await run("정확히 'OK-2' 이라고만 답할 것.", "T1", session)
    check("the next turn runs in the same client, process and session", "OK-2" in reply2 and sdk_engine.SESSIONS.get(key) is first and session2 == session)

    # a model change is made in place: same process
    pid = first.pid()
    reply3, _ = await run("정확히 'OK-3' 이라고만 답할 것.", "T1", session)
    engine.STATE["overrides"].setdefault("T1", {})["model"] = "sonnet"
    reply4, _ = await run("정확히 'OK-4' 이라고만 답할 것.", "T1", session)
    check("/model changes the model of the running session without a new process", "OK-4" in reply4 and sdk_engine.SESSIONS.get(key) is first and first.pid() == pid and first.model == "sonnet")
    engine.STATE["overrides"]["T1"].pop("model")
    await run("정확히 'OK-5' 이라고만 답할 것.", "T1", session)

    # a stopped turn ends as stopped, and the same session goes on
    stop_turn = asyncio.create_task(run("Bash 도구로 `python3 -c 'import time; time.sleep(60)'` 을 포그라운드로 실행한 뒤 done 이라고 답할 것. 백그라운드 실행 금지.", "T2"))
    await until(lambda: engine.RUNNING.get("T2"))
    await asyncio.sleep(6)
    engine.stop_thread("T2")
    stopped_client = sdk_engine.SESSIONS.get("T2|개발자")
    stopped, stopped_session = await stop_turn
    engine.STOPPED.discard("T2")
    print("stopped ->", repr(stopped))
    check("a stopped turn answers as stopped and hands back the session it opened", stopped == "(중단됨)" and bool(stopped_session))
    after, _ = await run("정확히 'AFTER-STOP' 이라고만 답할 것.", "T2", stopped_session)
    check("the session goes on after a stop, in the same client", "AFTER-STOP" in after and sdk_engine.SESSIONS.get("T2|개발자") is stopped_client)

    # a question card: asked in the thread, answered by a click
    before = len(client.msgs)
    ask_turn = asyncio.create_task(run("AskUserQuestion 도구로 '색?' 이라고 묻고(선택지 빨강, 파랑), 고른 색을 'COLOR=<색>' 형식으로 답할 것.", "T3"))
    await until(lambda: any(uid for uid in approvals.PENDING) and len(client.msgs) > before)
    uid = next(iter(approvals.PENDING))
    await approvals.click(client, {"block_id": f"{uid}|0", "action_id": "ask_pick_0", "value": "0"})
    asked, _ = await ask_turn
    check("a question of the agent reaches the approval host and its answer comes back", "COLOR=빨강" in asked.replace(" ", ""))

    # a reply that comes between turns is recorded and posted, its steps traced, and a turn that comes while it is written still runs
    steps = []
    sdk_run.install(client, lambda channel, thread, agent, events: steps.extend(events))
    engine.STATE["threads"]["1004.0"] = []
    bg, _ = await run("Bash 도구를 run_in_background=true 로 써서 `sleep 5 && echo BGDONE` 을 실행하고, 'started' 라고만 답하고 끝낼 것. 기다리지 말 것.", "1004.0")
    check("the turn ends before the background task does", "started" in bg.lower() and not engine.STATE["threads"]["1004.0"])
    bgsession = sdk_engine.SESSIONS["1004.0|개발자"]
    await asyncio.sleep(5)  # about when the notice comes: the next turn arrives while the reply to it is written
    again, _ = await run("정확히 'AFTER-BG' 라고만 답할 것.", "1004.0", bgsession.session_id)
    check("a turn that comes while a background reply is written still ends, in the same session", "AFTER-BG" in again and sdk_engine.SESSIONS.get("1004.0|개발자") is bgsession)
    await until(lambda: engine.STATE["threads"].get("1004.0"), 90)
    speaker, recorded = engine.STATE["threads"]["1004.0"][0]
    check("the reply after a background task finished is recorded under its agent, with steps in the trace", speaker == "개발자" and bool(recorded) and bool(steps))

    # a card that waits for 30 minutes does not close the session under its turn (the idle time is made short here)
    sdk_engine.IDLE_CLOSE, sdk_engine.POLL = 1, 1
    before = len(client.msgs)
    wait_turn = asyncio.create_task(run("AskUserQuestion 도구로 '숫자?' 라고 묻고(선택지 1, 2), 고른 값을 'N=<값>' 형식으로 답할 것.", "T6"))
    await until(lambda: any(k.startswith("") for k in approvals.PENDING) and len(client.msgs) > before)
    await asyncio.sleep(4)
    check("a turn waiting for a card is not closed as idle", not wait_turn.done())
    uid = next(iter(approvals.PENDING))
    await approvals.click(client, {"block_id": f"{uid}|0", "action_id": "ask_pick_0", "value": "1"})
    waited, wsession = await wait_turn
    check("and it ends when the card is answered", "N=2" in waited.replace(" ", ""))
    # an idle session is closed, and the next turn opens one again with resume
    idle = sdk_engine.SESSIONS.get("T6|개발자")
    await until(lambda: idle.dead, 20)
    resumed, rsession = await run("정확히 'AFTER-IDLE' 라고만 답할 것.", "T6", wsession)
    check("an idle session is closed and the next turn goes on in the same conversation", "AFTER-IDLE" in resumed and rsession == wsession and sdk_engine.SESSIONS.get("T6|개발자") is not idle)
    sdk_engine.IDLE_CLOSE, sdk_engine.POLL = 30 * 60, 30

    # plan mode twice in a row: the second /plan is a plan again
    plans = 0
    for n in range(2):
        before = len(approvals.PENDING)
        plan_turn = asyncio.create_task(run("계획 모드다. 계획을 한 줄로 세워 ExitPlanMode 도구로 제출할 것.", "T7", **({"session": None} if False else {}), plan=True))
        await until(lambda: any(p.request.get("tool_name") == "ExitPlanMode" for p in approvals.PENDING.values()) or plan_turn.done(), 90)
        asked_plan = [uid for uid, p in approvals.PENDING.items() if p.request.get("tool_name") == "ExitPlanMode"]
        plans += bool(asked_plan)
        if asked_plan:
            await approvals.click(client, {"block_id": f"{asked_plan[0]}|plan", "action_id": "plan_approve", "value": "approve"})
        await plan_turn
    check("a second /plan in the same session asks for approval again", plans == 2)

    # structured queries and rewind, as the user reaches them
    target = WORK / "r.txt"
    target.write_text("BEFORE\n")
    _, rsession = await run("정확히 'READY' 라고만 답할 것.", "T5")
    engine.STATE["sessions"]["T5|개발자"] = rsession  # what agent_turn keeps
    await run("Edit 도구로 r.txt (작업 폴더 안) 의 BEFORE 를 AFTER 로 바꾸고 'edited' 라고만 답할 것.", "T5", rsession)
    check("the agent changed the file", target.read_text() == "AFTER\n")
    context_note = await sdk_run.slash_answer("T5", "개발자", "/context")
    check("/context answers from the open session with a table of its token use", "합계" in context_note and "|" in context_note)
    check("/mcp answers with a table", "| 서버 |" in await sdk_run.slash_answer("T5", "개발자", "/mcp"))
    check("/context with no open session is left to Claude Code", await sdk_run.slash_answer("없는스레드", "개발자", "/context") is None and await sdk_run.slash_answer("T5", "개발자", "/review") is None)
    await engine.command(client, "C1", "T5", "/rewind")
    check("/rewind puts the file back to before the last turn, in the open session", target.read_text() == "BEFORE\n")
    await engine.command(client, "C1", "T5", "/rewind @없는이름")
    check("/rewind with nothing to go back to says so", "되돌릴 지점이 없음" in client.msgs[str(len(client.msgs))]["text"])

    # after a restart (no open session) the point is still there: a session is opened for it
    engine.STATE["threads"]["T8"] = [["사용자", "a"]]  # the message the turns work on: a turn starts from the talk as it is then
    _, s8 = await run("정확히 'READY' 라고만 답할 것.", "T8")
    engine.STATE["sessions"]["T8|개발자"] = s8
    await run("Edit 도구로 r.txt (작업 폴더 안) 의 BEFORE 를 AFTER 로 바꾸고 'edited' 라고만 답할 것.", "T8", s8)
    await sdk_engine.close_all()
    note = await sdk_run.rewind_files("T8", "C1", 0)
    check("after a restart, files go back to before a message of the thread", target.read_text() == "BEFORE\n" and "개발자" in note)
    check("what lies after the point is dropped from the points kept", sdk_run.points_of("T8", "개발자") == [])

    # the one-off paths (a fixed tool list, a fork) end with their session
    once, once_session = await run("정확히 'ONCE' 라고만 답할 것.", "T9", None, tools="Read,Grep,Glob")
    check("a run with a fixed tool list answers and keeps no session open", "ONCE" in once and "T9|개발자" not in sdk_engine.SESSIONS)
    base_reply, base_session = await run("정확히 'BASE' 라고만 답할 것.", "T9")
    forked, fork_session = await run("앞서 답한 한 단어를 그대로 다시 말할 것.", "T9", base_session, fork=True)
    check("a fork answers from a copy of the session, and the session itself is unchanged", "BASE" in forked and fork_session != base_session and sdk_engine.SESSIONS["T9|개발자"].session_id == base_session)

    from agent_dashboard import web_engine  # noqa: E402
    from claude_agent_sdk import AssistantMessage, ToolUseBlock  # noqa: E402
    seen_steps = web_engine.steps_of(sdk_engine.to_event(AssistantMessage(content=[ToolUseBlock(id="t1", name="Read", input={"file_path": "/x"})], model="m")))
    check("the events of the SDK give the trace the same steps as stream-json lines", [(i["type"], i["name"]) for i in seen_steps] == [("tool", "Read")])

    text, kind, handoff = engine.compose_reply("T6", "개발자", ["개발자", "리뷰어"], "본문\nHANDOFF: 리뷰어", "본문\nHANDOFF: 리뷰어", "")
    check("a reply composed for the log drops its control lines and names the handoff", handoff == ["리뷰어"] and "HANDOFF:" not in text and "리뷰어" in text)

    await sdk_engine.close_all()


asyncio.run(main())
print("\nFAILED: " + "; ".join(FAILED) if FAILED else "\nALL PASSED")
sys.exit(1 if FAILED else 0)
