"""The threads behind the web workplace, read from the logs on each call: types, status, steps and handoffs."""

import datetime as dt
import hashlib
import html
import json
import re
from urllib.parse import quote

from .redact import redact
from .activity import without_halt, ANSWER, ASK_NOTE_RE, ASKING_RE, ERROR, HANDOFF_NOTE_RE, NOTICE, ORDER, QUESTION, activity, handoff_names, one_line, summary_of
from .i18n import t
from .store import AGENTS, LOG_DIR, base

STALE_HOURS = 6  # a thread of the Slack bot left with the agents for longer than this is shown as stalled
OLD_DAYS = 3  # waiting items older than this are folded away
USER, RECORD, STALLED, APPROVAL = "사용자", "결정 기록", "멈춤", "승인"
STOPPED = ("(중단됨)", "(stopped)")  # what the bot records for a turn the user stopped, in either language
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
WAITING, RUNNING, DONE = "입력 대기", "진행 중", "완료"
ENTRY_RE = re.compile(r"^### ([\w#-]{1,22}) \((\d{4}-\d{2}-\d{2} \d{2}:\d{2})\)(?: \[([^\]\n]+)\])?\n\n", re.MULTILINE)
TITLE_LIMIT = 60
GUESS_LIMIT = 5  # questions guessed from one message without ASK lines
SNIPPET = 40  # characters shown after a search hit
LEAD = 12  # and before it: a result is one line, and the hit has to be in view on a narrow screen
LINK_RE = re.compile(r"<(https?://[^|>\s]+)(?:\|([^>]*))?>")  # Slack's own link markup in what the user typed
KEPT = {}  # (kind, path) -> (file stamp, what was read): every page reads every log, most of them unchanged since the last look


def kept(kind, path, read):
    """read(path), done again only when the file's time or size moved. The result is shared: callers do not change it."""
    try:
        info = path.stat()
        stamp = (info.st_mtime_ns, info.st_size)
    except FileNotFoundError:
        stamp = None
    held = KEPT.get((kind, path))
    if held and held[0] == stamp:
        return held[1]
    value = read(path)
    KEPT[(kind, path)] = (stamp, value)
    return value


def parse(text):
    """Entries of one log file. A '###' heading inside a message is not a new entry: the stamp is required."""
    marks = list(ENTRY_RE.finditer(text))
    entries = []
    for mark, following in zip(marks, [*marks[1:], None]):
        body = html.unescape(text[mark.end() : following.start() if following else len(text)].strip())  # Slack sends &amp; &lt; &gt;
        entries.append({"speaker": mark.group(1), "time": mark.group(2), "stored": mark.group(3), "text": body})
    return entries


def is_reply(entry):
    """An agent's answer: not the user's, not the bot's, and neither a stop nor an error."""
    return entry["speaker"] not in (USER, "봇") and entry["kind"] not in (ERROR, NOTICE)


def reply_key(text):
    """What a reply's digest is kept under: its text, so a reply edited away never takes the digest of the one before."""
    return hashlib.md5(text.encode()).hexdigest()[:12]


def final_reply(entries):
    """Index of the reply shown as written: the last reply, while the user has written nothing after it. None otherwise."""
    last = next((i for i in range(len(entries) - 1, -1, -1) if is_reply(entries[i])), None)
    return last if last is not None and not any(e["speaker"] == USER for e in entries[last + 1 :]) else None


def undigested(thread):
    """Texts of the replies other than the one shown as written that have no digest yet."""
    final = final_reply(thread["entries"])
    replies = [e["text"] for i, e in enumerate(thread["entries"]) if is_reply(e) and i != final]
    return [text for text in replies if reply_key(text) not in thread["digests"]]


def classify(entry):
    """Add the activity type, the handoff targets and what the message asks of the user.

    The type the bot stored with the message is used as it is. Older messages have none: rules of thumb apply.
    """
    note = HANDOFF_NOTE_RE.search(entry["text"])
    said = LINK_RE.sub(lambda m: m.group(2) or m.group(1), HANDOFF_NOTE_RE.sub("", without_halt(entry["text"]))).strip()
    entry["targets"] = [name.strip() for name in handoff_names(note).split(",")] if note else []
    entry["summary"] = summary_of(ASK_NOTE_RE.sub("", said))
    if entry["speaker"] == USER:
        entry["kind"] = ORDER
    elif AGENTS.get(base(entry["speaker"]), {}).get("final") and entry["stored"] in (None, ANSWER):
        entry["kind"] = RECORD
    else:
        entry["kind"] = entry["stored"] or activity(said)
    asking = [(line, m) for line in said.splitlines() for m in [*ASKING_RE.finditer(line)][-1:]]
    guess = [one_line(line[: m.end()]) for line, m in asking][-GUESS_LIMIT:]  # each line that asks, up to its question mark
    entry["questions"] = [ask.strip() for ask in ASK_NOTE_RE.findall(said)] if entry["stored"] else guess  # stored: its ASK lines only, "question | choice | choice"; older messages with no stored type: the lines that ask
    return entry


def asked(text, choices):
    """A pending question and the choices the agent gave with it. Only stored ASK lines carry choices."""
    parts = [one_line(part) for part in re.split(r"\s*\|\s*", text)] if choices else [text]
    return {"question": parts[0], "options": [part for part in parts[1:] if part]}


def open_items(entries, closed, targeted):
    """What the entries ask of the user and nobody has answered or closed. Each item has a key: 'entry:question'.

    A plain message of the user answers everything asked before it. An answer given to one question
    (targeted: the indexes of such messages) closes that question only, so the others stay open.
    """
    plain = max((i for i, e in enumerate(entries) if e["speaker"] == USER and i not in targeted), default=-1)
    items = []
    for i, e in enumerate(entries):
        if i <= plain or e["speaker"] == USER:
            continue
        if e["kind"] == QUESTION:
            items += [{**e, **asked(q, bool(e["stored"])), "key": f"{i}:{n}"} for n, q in enumerate(e["questions"] or [e["summary"]])]
    latest = {item["question"]: item["key"] for item in items}  # an agent that asks again replaces its earlier asking
    answered = {item["question"] for item in items if item["key"] in closed}  # asked again in the same words: already answered
    return [item for item in items if item["key"] not in closed and latest[item["question"]] == item["key"] and item["question"] not in answered]


def status_of(entries, now, busy=None, closed=(), targeted=()):
    """(status, items that wait for the user).

    busy is what web.py knows about its own threads. None is a thread of the Slack bot, whose live state
    cannot be read from here: whether it still runs is guessed from the time of the last message.
    closed: keys of the items the user answered one by one or closed without an answer.
    """
    last, at = entries[-1], len(entries) - 1
    if busy:  # a question asked with a handoff waits for the user while the next agent runs
        asked = [item for item in open_items(entries, closed, targeted) if item["kind"] == QUESTION]
        return (WAITING, asked) if asked else (RUNNING, [])
    pending = open_items(entries, closed, targeted)
    behind = next((i for i in range(at, -1, -1) if entries[i]["speaker"] != USER), None)  # a stop cancels the queue: messages kept behind its record were not run, and the user knows
    if last["speaker"] == USER and behind is not None and entries[behind]["text"].startswith(STOPPED):
        last, at = entries[behind], behind
    if last["speaker"] == USER or last["targets"]:  # the next move is an agent's
        age = now - dt.datetime.strptime(last["time"], "%Y-%m-%d %H:%M")
        if busy is None and age < dt.timedelta(hours=STALE_HOURS):
            return RUNNING, []
        pending.append({**last, "kind": STALLED, "question": t("응답 없이 멈춤: {summary}", summary=last["summary"]), "key": f"{at}:s"})
    elif last["kind"] == ERROR and not last["text"].startswith(STOPPED):  # a stop is the user's own act: nothing to answer
        pending.append({**last, "question": last["summary"], "key": f"{at}:e"})
    pending = [item for item in pending if item["key"] not in closed]
    return (WAITING, pending) if pending else (DONE, [])


def steps_by_entry(path):
    """Trace steps of a thread's log: ({entry index: steps that led to it}, {agent: steps of its running turn})."""
    done, open_steps = {}, {}
    trace = path.with_name(path.name + ".trace")
    for line in trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        for key in ("text", "input"):  # steps stored before secrets were masked are masked when they are shown
            if isinstance(item.get(key), str):
                item[key] = redact(item[key])
        if item.get("type") == "reply":
            done[item.get("entry")] = open_steps.pop(item.get("agent"), [])
        elif item.get("type") == "result":  # belongs to the tool call it answers
            for step in open_steps.get(item.get("agent"), []):
                if step.get("id") == item.get("id"):
                    step["result"], step["failed"] = item.get("text"), item.get("error")
        else:
            open_steps.setdefault(item.get("agent"), []).append(item)
    return done, open_steps


def plain_title(summary):
    """A title taken from a first message: whom it named at its head is left out."""
    return re.sub(r"^(?:@[^\s,]+[\s,]+)+", "", summary)


def load(path, now, web, asking=None, meta=None):
    """One thread from its log file, or None for an empty log.

    web: thread id -> True while a turn runs (web.py's sessions). asking: thread id -> titles of cards waiting for a click.
    """
    entries = kept("log", path, lambda p: [classify(e) for e in parse(p.read_text(encoding="utf-8"))])
    if not entries:
        return None
    thread = {"channel": path.parent.name, "stem": path.stem, "id": path.stem[11:], "entries": entries}
    thread["web"] = thread["id"] in web
    meta = meta or {}
    closed, targeted = meta.get("closed", {}).get(thread["id"], ()), meta.get("targeted", {}).get(thread["id"], ())
    thread["status"], thread["pending"] = status_of(entries, now, web.get(thread["id"]), closed, targeted)
    dropped = meta.get("dismissed", {}).get(thread["id"], ())  # closed without an answer: shown struck through, with an undo
    thread["dismissed"] = [item for item in open_items(entries, (), targeted) if item["key"] in dropped]
    cards = (asking or {}).get(thread["id"])
    if cards:  # the agent is blocked on a click: that is the user's move, whatever else runs
        ask = {"speaker": "에이전트", "time": now.strftime("%Y-%m-%d %H:%M"), "text": "", "kind": APPROVAL}
        thread["status"], thread["pending"] = WAITING, [{**ask, "question": title, "key": ""} for title in cards] + thread["pending"]
    thread["steps"], thread["running"] = kept("trace", path.with_name(path.name + ".trace"), lambda _: steps_by_entry(path))
    agents = [e for e in entries if e["speaker"] not in (USER, "봇")]
    title = plain_title(next(e for e in [*[e for e in entries if e["speaker"] == USER], entries[0]])["summary"])
    thread["title"] = meta.get("titles", {}).get(thread["id"]) or meta.get("auto_titles", {}).get(thread["id"]) or (title if len(title) <= TITLE_LIMIT else title[: TITLE_LIMIT - 1] + "…")
    thread["digests"] = meta.get("digests", {}).get(thread["id"], {})
    thread["archived"] = thread["id"] in meta.get("archived", ())
    thread["starred"] = thread["id"] in meta.get("starred", ())
    thread["unread"] = thread["web"] and any(e["speaker"] not in (USER, "봇") for e in entries[meta.get("read", {}).get(thread["id"], 0):])  # a reply not yet seen
    thread["summary"] = agents[-1]["summary"] if agents else ""
    thread["last"] = entries[-1]["time"]
    thread["url"] = f"/t/{quote(thread['channel'])}/{quote(thread['stem'])}"
    return thread


def scan(now=None, web=None, asking=None, meta=None):
    """Every thread in the logs, newest activity first. Archived topics (folders starting with '_') are left out.

    meta: {"titles": thread id -> title the user gave, "auto_titles": thread id -> title the model gave (the user's wins), "archived": ids of the sessions put away,
    "closed": thread id -> keys of the questions answered one by one or closed, "targeted": thread id -> indexes of such answers}.
    """
    now = now or dt.datetime.now()
    threads = [load(path, now, web or {}, asking, meta) for path in LOG_DIR.glob("[!_]*/*.md")]
    return sorted((t for t in threads if t), key=lambda t: t["last"], reverse=True)


def find(channel, stem, web=None, asking=None, meta=None):
    """The thread of one log file. The file is looked up in the folder listing, never opened by the name given."""
    path = next((p for p in LOG_DIR.glob("[!_]*/*.md") if p.parent.name == channel and p.stem == stem), None)
    return load(path, dt.datetime.now(), web or {}, asking, meta) if path else None


def app_badge(threads):
    """What the app icon shows: the number of sessions waiting for the user; "dot" when nothing runs and a reply is not yet seen; else 0."""
    waiting = sum(1 for t in threads if t["status"] == WAITING and not t.get("archived"))
    if waiting:
        return waiting
    if any(t["status"] == RUNNING for t in threads):
        return 0
    return "dot" if any(t.get("unread") for t in threads) else 0


def search(threads, query):
    """(thread, snippet) for the threads whose title or text holds the query, whatever the case."""
    needle, found = query.lower(), []
    for thread in threads:
        hit = next((text for text in (without_halt(e["text"]) if e["speaker"] == USER else e["text"] for e in thread["entries"]) if needle in text.lower()), None)
        if hit is not None:
            at = hit.lower().index(needle)
            found.append((thread, ("…" if at > LEAD else "") + " ".join(hit[max(at - LEAD, 0) : at + len(needle) + SNIPPET].split())))
        elif needle in thread["title"].lower():
            found.append((thread, thread["summary"]))
    return found


def channels():
    return sorted(p.name for p in LOG_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")) if LOG_DIR.is_dir() else []


def flow(thread):
    """Who handed what to whom in a thread, as data for a picture."""
    entries = thread["entries"]
    nodes = list(dict.fromkeys([e["speaker"] for e in entries] + [t for e in entries for t in e["targets"]]))
    edges = {}
    for i, e in enumerate(entries):
        targets = e["targets"] or ([entries[i + 1]["speaker"]] if e["speaker"] == USER and i + 1 < len(entries) else [])
        for target in targets:
            edge = edges.setdefault((e["speaker"], target), {"from": e["speaker"], "to": target, "count": 0, "entries": []})
            edge["count"] += 1
            edge["entries"].append(i)
    steps = [{"entry": i, "time": e["time"], "speaker": e["speaker"], "targets": e["targets"], "kind": e["kind"], "summary": e["summary"]} for i, e in enumerate(entries)]
    return {"title": thread["title"], "status": thread["status"], "nodes": nodes, "edges": list(edges.values()), "steps": steps}
