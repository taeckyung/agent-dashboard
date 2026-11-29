"""Bring the Slack bot's sessions into the web workplace, so they go on here exactly like the ones started here.

The Slack bot's state.json is read, never written. What is copied per thread: the transcript, each agent's
Claude Code session id and its reading position, and the per-thread model and effort. Per channel: the agents
and the work folder. It can be run again: a session the user has gone on with here is never overwritten.
"""

import datetime as dt
import json
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

from .. import board
from .. import engine as core
from .. import web_engine as engine
from ..store import AGENTS, BASE, CFG, DEFAULT_CWD, LOG_DIR, STATE, save_state

SLACK_STATE = BASE / "state.json"


def available():
    """True when the Slack front has run here: only then is there anything to import."""
    return SLACK_STATE.exists()
PROJECTS = Path(CFG.get("claude_projects") or "~/.claude/projects").expanduser()  # where Claude Code keeps sessions, one folder per work folder
QUIET = 120  # seconds a log must have been untouched before its thread is taken: the Slack bot may be writing to it
SKIP_WEB, SKIP_BUSY, SKIP_NO_LOG = "웹에서 이미 이어 쓴 세션", "Slack에서 작업 중인 세션", "기록 파일이 없는 스레드"


def slug(path):
    """The name of the folder Claude Code keeps a work folder's sessions in."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def session_home(session):
    """The slug of the work folder a session was run in, or None when its file is gone."""
    found = next(PROJECTS.glob(f"*/{session}.jsonl"), None) if re.fullmatch(r"[\w-]{1,80}", str(session)) else None
    return found.parent.name if found else None


def read_state():
    state = json.loads(SLACK_STATE.read_text(encoding="utf-8")) if SLACK_STATE.exists() else {}
    return {key: state.get(key) or {} for key in ("channels", "sessions", "threads", "cursors", "cwd", "overrides")}


def log_topics():
    """thread id -> (topic, log file), from where the logs are."""
    return {path.stem[11:]: (path.parent.name, path) for path in LOG_DIR.glob("[!_]*/*.md")}


def journal_pairs():
    """(channel id, thread id) pairs the Slack bot printed when messages came in. Empty where the journal cannot be read."""
    try:
        out = subprocess.run(["journalctl", "-u", CFG.get("slack_service") or "agent-dashboard-slack", "--no-pager", "-o", "cat"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {(m.group(1), m.group(2)) for m in re.finditer(r"^message in (\S+) thread (\S+)", out, re.MULTILINE)}


def channel_topics(state, logs, pairs=None):
    """Slack channel id -> topic. The state knows channels by id only, the logs by name: the two are matched here.

    By the bot's own journal first, then by the work folder the channel's sessions ran in, then by elimination
    when one channel and one topic are left.
    """
    found = {}
    votes = {}
    for channel, thread in journal_pairs() if pairs is None else pairs:
        if thread in logs:
            votes.setdefault(channel, Counter())[logs[thread][0]] += 1
    for channel, count in votes.items():
        found[channel] = count.most_common(1)[0][0]
    homes = {}  # topic -> slugs of the folders its sessions ran in
    for key, session in state["sessions"].items():
        thread = key.split("|", 1)[0]
        if thread in logs:
            homes.setdefault(logs[thread][0], Counter())[session_home(session)] += 1
    for channel, folder in state["cwd"].items():
        fits = [topic for topic, count in homes.items() if count.most_common(1)[0][0] == slug(folder) and topic not in found.values()]
        if channel not in found and len(fits) == 1:
            found[channel] = fits[0]
    left = [c for c in {*state["channels"], *state["cwd"]} if c not in found]
    free = [t for t in {topic for topic, _ in logs.values()} if t not in found.values()]
    if len(left) == 1 and len(free) == 1:
        found[left[0]] = free[0]
    return found


def verdict(thread, state, logs, now):
    """(topic, action) for one Slack thread: action is 'new', 'refresh' or the reason it is skipped."""
    if thread not in logs:
        return None, SKIP_NO_LOG
    topic, path = logs[thread]
    here = STATE["threads"].get(thread, [])
    if thread in engine.G["threads"]:
        untouched = thread in engine.G["imported"] and len(here) == engine.G["imported"][thread]
        if not untouched or len(state["threads"][thread]) <= len(here):
            return topic, SKIP_WEB
    loaded = board.load(path, now, {})
    if time.time() - path.stat().st_mtime < QUIET or (loaded and loaded["status"] == board.RUNNING):
        return topic, SKIP_BUSY
    return topic, "refresh" if thread in engine.G["threads"] else "new"


def plan(now=None, pairs=None):
    """What an import would do, without doing it: per thread (topic, action), and per channel the settings to copy."""
    state, logs, now = read_state(), log_topics(), now or dt.datetime.now()
    threads = {thread: verdict(thread, state, logs, now) for thread in state["threads"]}
    channels = channel_topics(state, logs, pairs)
    settings = {}
    for channel, topic in channels.items():
        members = [a for a in state["channels"].get(channel, []) if a in AGENTS]
        folder = state["cwd"].get(channel)
        settings[topic] = {
            "agents": members if members and members != list(AGENTS) and topic not in STATE["channels"] else None,
            "cwd": folder if folder and folder != DEFAULT_CWD and topic not in STATE["cwd"] and Path(folder).is_dir() else None,
        }
    unmatched = sorted(c for c in {*state["channels"], *state["cwd"]} if c not in channels)
    return {"state": state, "threads": threads, "settings": settings, "unmatched": unmatched}


def summary(planned):
    """Counts for the page: how many sessions would come, how many stay and why, per topic."""
    rows = {}
    for topic, action in planned["threads"].values():
        row = rows.setdefault(topic or "(기록 없음)", Counter())
        row["가져옴" if action in ("new", "refresh") else action] += 1
    return {topic: dict(count) for topic, count in sorted(rows.items())}


async def run(pairs=None):
    """Copy what plan() lists. Returns the result for the page: counts, settings set, sessions that could not be kept."""
    planned = plan(pairs=pairs)
    state, dropped = planned["state"], 0
    for topic, wanted in planned["settings"].items():  # first: a session is resumed from the work folder it ran in
        if wanted["agents"]:
            STATE["channels"][topic] = wanted["agents"]
        if wanted["cwd"]:
            STATE["cwd"][topic] = wanted["cwd"]
    for thread, (topic, action) in planned["threads"].items():
        if action not in ("new", "refresh"):
            continue
        transcript = [list(entry) for entry in state["threads"][thread]]
        STATE["threads"][thread] = transcript
        engine.G["threads"][thread], engine.G["imported"][thread] = topic, len(transcript)
        engine.G["read"][thread] = len(transcript)  # brought in by the user: nothing in it is unseen
        for key in [k for k in state["sessions"] if k.startswith(f"{thread}|")]:
            agent = key.split("|", 1)[1]
            if session_home(state["sessions"][key]) == slug(core.work_dir(topic, agent)):
                STATE["sessions"][key] = state["sessions"][key]
                STATE["cursors"][key] = state["cursors"].get(key, 0)
            else:  # run in another folder, or its file is gone: the agent starts anew and is handed the whole talk
                STATE["sessions"].pop(key, None)
                STATE["cursors"].pop(key, None)
                dropped += 1
        if state["overrides"].get(thread):
            STATE["overrides"][thread] = dict(state["overrides"][thread])
    save_state()
    result = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "topics": summary(planned), "dropped": dropped, "unmatched": planned["unmatched"]}
    result["settings"] = {topic: wanted for topic, wanted in planned["settings"].items() if wanted["agents"] or wanted["cwd"]}
    return result
