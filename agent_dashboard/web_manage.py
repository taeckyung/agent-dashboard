"""Housekeeping of sessions in the web workplace: starring one, and moving one to another topic."""

import asyncio
import json
import shutil
import time

from . import engine as core
from . import web_engine as engine
from .board import ENTRY_RE
from . import store
from .i18n import t
from .store import LOG_DIR, STATE, save_state

SETTLE = 20  # seconds a stopped session is given to finish its turns and record the messages that waited
EDIT_WAIT = SETTLE + 10  # seconds the web waits for an edit: the settling, then the cut and the new message
MISMATCH = "로그와 대화 기록의 메시지 수가 달라 이 세션은 수정하거나 분기할 수 없음."



async def star(thread, on):
    """Mark a session as a favourite, or take the mark away. Kept in the state file."""
    engine.G["starred"] = [t for t in engine.G["starred"] if t != thread] + ([thread] if on else [])
    save_state()


async def move(thread, topic):
    """Move a session of this workplace to another topic. Returns (note, moved): a note when refused or when something changed for the agents.

    The log and the trace are moved; everything else (files, closed questions, title, star, agent sessions)
    is kept by the thread id and follows by itself. From then on the session uses the agents and the
    work folder of its new topic.
    """
    source = engine.G["threads"].get(thread)
    if source is None:
        return t("아직 Slack 쪽에 있는 세션이라 옮길 수 없음. 사이드바 아래 'Slack에서 가져오기'로 먼저 가져올 것."), False
    if topic not in engine.topics() or topic == source:
        return t("옮길 주제가 없거나 지금 주제와 같음."), False
    if core.busy(thread) or any(card["thread"] == thread for card in engine.CARDS.values()):
        return t("작업 중인 세션은 옮길 수 없음. 끝나거나 중단한 뒤 다시 시도할 것."), False
    log = next((LOG_DIR / source).glob(f"*_{thread}.md"), None)  # found by its id: the day in its name is not recomputed
    if log is None:
        return t("이 세션의 기록 파일을 찾지 못해 옮기지 않음."), False
    target = LOG_DIR / topic / log.name
    if target.exists():
        return t("옮길 주제에 같은 이름의 기록이 이미 있음."), False
    target.parent.mkdir(parents=True, exist_ok=True)
    for path in (log, log.with_name(log.name + ".trace")):  # the trace first would leave a log without its steps if the second move failed
        if path.exists():
            shutil.move(str(path), str(target.parent / path.name))
    engine.G["threads"][thread] = topic
    note = None
    if (STATE["cwd"].get(source) or store.DEFAULT_CWD) != (STATE["cwd"].get(topic) or store.DEFAULT_CWD):
        # Claude Code keeps a session with the folder it ran in: in another folder it cannot be resumed.
        for kept in (STATE["sessions"], STATE["cursors"]):
            for key in [k for k in kept if k.startswith(f"{thread}|")]:
                del kept[key]  # without its cursor an agent is handed the whole transcript again on its next turn
        note = t("작업 폴더가 다른 주제라 에이전트 세션을 새로 시작함. 다음 턴에 대화 기록 전체를 다시 전달함.")
    save_state()
    return note, True


LABEL_MAX = 40


def label(topic):
    """The name a topic is shown by. Its log folder keeps the name it was made with."""
    return engine.G["names"].get(topic, topic)


async def rename_topic(topic, name):
    """Give a topic another name on screen. Returns a note when refused.

    Only the shown name changes: the folder of its logs stays, so nothing on disk moves and old links keep working.
    """
    name = " ".join(name.split())
    if topic not in engine.topics():
        return t("없는 주제")
    if len(name) > LABEL_MAX:
        return t("이름은 {n}자까지.", n=LABEL_MAX)
    taken = {other.casefold() for t in engine.topics() if t != topic for other in (t, label(t))}
    if name.casefold() in taken:
        return t("'{name}'은 다른 주제가 쓰는 이름임.", name=name)
    engine.G["names"].pop(topic, None)
    if name and name != topic:
        engine.G["names"][topic] = name
    save_state()
    return None


async def shift_topic(topic, up):
    """Move a topic one place up or down in the sidebar: what dragging does, for screens without a mouse."""
    names = engine.topics()
    at = names.index(topic) if topic in names else -1
    to = at - 1 if up else at + 1
    if at < 0 or not 0 <= to < len(names):
        return
    names[at], names[to] = names[to], names[at]
    await engine.set_order(names)


def log_of(topic, thread):
    """The log of a session, found by its id as move() finds it."""
    return next((LOG_DIR / topic).glob(f"*_{thread}.md"), engine.log_path(topic, thread))


def first_part(topic, thread, keep):
    """(log text, trace text) of the first keep entries of a session, with the steps that led to them."""
    log = log_of(topic, thread)
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    marks = list(ENTRY_RE.finditer(text))
    text = text[: marks[keep].start()] if keep < len(marks) else text
    trace = log.with_name(log.name + ".trace")
    lines = trace.read_text(encoding="utf-8").splitlines(keepends=True) if trace.exists() else []
    end = 0  # steps after the last reply kept led to replies that are gone, or to a turn that was stopped
    for n, line in enumerate(lines):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if item.get("type") == "reply" and isinstance(item.get("entry"), int) and item["entry"] < keep:
            end = n + 1
    return text, "".join(lines[:end])


def aligned(topic, thread):
    """True when the log has one mark per message of the transcript, so a cut by index cuts both at the same message.

    A reply that quotes a log line ('### 사용자 (...)') adds a mark; cutting such a session would hand the agents a dropped message.
    """
    log = log_of(topic, thread)
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    return len(ENTRY_RE.findall(text)) == len(STATE["threads"].get(thread, []))


def kept_marks(thread, keep):
    """What the workplace holds about the first keep entries of a session: files, closed questions, answers to one question.

    A file of the old form (a bare path) has no message it goes under: it is dropped, as it may come after the cut.
    """
    early = lambda key: key.split(":")[0].isdigit() and int(key.split(":")[0]) < keep
    return {
        "files": [dict(f) for f in engine.G["files"].get(thread, []) if isinstance(f, dict) and f["entry"] is not None and f["entry"] < keep],
        "closed": [k for k in engine.G["closed"].get(thread, []) if early(k)],
        "dismissed": [k for k in engine.G["dismissed"].get(thread, []) if early(k)],
        "targeted": [i for i in engine.G["targeted"].get(thread, []) if i < keep],
    }


def forget_agents(thread):
    """Drop the agent sessions and cursors of a session: each agent is handed the talk as it stands now on its next turn."""
    for kept in (STATE["sessions"], STATE["cursors"]):
        for key in [k for k in kept if k.startswith(f"{thread}|")]:
            del kept[key]


async def branch(thread, topic, index):
    """A new session holding the talk of a session up to entry index. The session it came from is not changed. Returns the new id.

    The new session has no agent sessions of its own yet: each agent starts afresh with the copied talk.
    None when the log and the transcript disagree on the messages (see aligned).
    """
    if not aligned(topic, thread):
        return None
    new = f"{time.time():.6f}"
    text, steps = first_part(topic, thread, index + 1)
    log = engine.log_path(topic, new)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    if steps:
        log.with_name(log.name + ".trace").write_text(steps, encoding="utf-8")
    STATE["threads"][new] = [list(m) for m in STATE["threads"].get(thread, [])[: index + 1]]
    for key, value in kept_marks(thread, index + 1).items():
        if value:
            engine.G[key][new] = value
    if STATE["overrides"].get(thread):
        STATE["overrides"][new] = dict(STATE["overrides"][thread])
    engine.G["threads"][new] = topic
    engine.G["read"][new] = index + 1
    save_state()
    return new


async def settled(thread):
    """Wait until nothing runs or waits in a session. False when it is still busy after SETTLE seconds."""
    end = time.monotonic() + SETTLE
    while engine.working(thread) or engine.QUEUED.get(thread) or engine.LIVE.get(thread):
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.1)
    return True


def cut(thread, topic, keep):
    """Keep the first keep entries of a session: log, trace, transcript and what the workplace holds about them."""
    text, steps = first_part(topic, thread, keep)
    log = log_of(topic, thread)
    log.write_text(text, encoding="utf-8")
    trace = log.with_name(log.name + ".trace")
    if trace.exists():
        trace.write_text(steps, encoding="utf-8")
    STATE["threads"][thread] = STATE["threads"].get(thread, [])[:keep]
    for key, value in kept_marks(thread, keep).items():
        engine.G[key][thread] = value
    engine.G["read"][thread] = min(engine.G["read"].get(thread, 0), keep)
    engine.NOTES[thread] = [n for n in engine.NOTES.get(thread, []) if n[2] <= keep]
    forget_agents(thread)
    save_state()


async def edit(thread, topic, index, text):
    """Put text in place of entry index, a message of the user, drop everything after it, and go on from it. Returns a note when refused.

    Work still running in the session is stopped first. The agents start afresh with the kept talk: nothing dropped reaches them.
    """
    if not aligned(topic, thread):  # refused before anything is stopped
        return t(MISMATCH)
    if engine.working(thread) or engine.QUEUED.get(thread):
        await engine.stop(thread)
    if not await settled(thread):
        return t("작업이 아직 멈추지 않음. 잠시 뒤 다시 시도할 것.")
    if not aligned(topic, thread):
        return t(MISMATCH)
    attached = [f["path"] for f in engine.G["files"].get(thread, []) if isinstance(f, dict) and f["entry"] == index and f["agent"] == engine.USER]
    cut(thread, topic, index)
    await engine.submit(thread, topic, text, attached=attached)
    return None
