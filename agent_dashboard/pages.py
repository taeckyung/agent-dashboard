"""The pages of the web workplace: a dark sidebar of topics and sessions, the talk, and a panel for one message.

Pure rendering: board.py reads the logs, web_engine.py knows what runs, web.py serves what this module draws.
styles.py holds the CSS, flowchart.py the picture of the handoffs.
"""

import datetime as dt
import functools
import hashlib
import html
import re
import time
from pathlib import Path
from urllib.parse import quote

from . import artifacts
from . import auth
from .i18n import html_lang, js_words, t as tr
from . import mdhtml
from .activity import ADDED_HEADS, ASK_NOTE_RE, QUESTION, ask_note, one_line, typed, without_halt
from .board import DONE, OLD_DAYS, RECORD, RUNNING, STALLED, USER, WAITING, app_badge, asked
from .flowchart import flow_list, flow_svg
from . import store
from . import summary
from .store import base
from .styles import CSS, THEMES

MARKUP_RE = re.compile(r"(?<![\w*_])[*_]([^*_\n]+)[*_](?![\w*_])")  # Slack's *bold* and _italic_ in what approvals.py posts
WEEKDAYS = "월화수목금토일"
JS_VERSION = hashlib.sha256((Path(__file__).resolve().parent / "app.js").read_bytes()).hexdigest()[:12]  # a tab that runs another app.js loads itself again (app.js)
GRIP = lambda: f'<div class="grip" title="{tr("끌어서 폭 조절, 더블클릭하면 기본 폭")}"></div>'  # the edge between the talk and the panel: app.js drags it
LABELS = {}  # topic (log folder) -> shown name; web.py sets it before a page is drawn
SLACK_IMPORT = False  # web.py sets it: the import page is offered only where a Slack bot's state exists
USAGE = ""  # the plan usage, as /usage words it; web.py refreshes it on its own clock
USAGE_ROW = re.compile(r"^(.*?)\s*(\d{1,3})%$")


def usage_rows(text):
    """[(label, percent, reset)] from the usage line (engine.cmd_usage); [] when any part is not in that shape."""
    rows, provider = [], ""
    for segment in text.split(" / "):
        for name in ("Claude Code", "Gemini"):
            if segment.startswith(name + ": "):
                provider, segment = ("" if name == "Claude Code" else name + " "), segment[len(name) + 2:]
        group, colon, body = segment.partition(": ")
        if not colon:
            return []
        reset, found = "", []
        for item in body.split(" · "):
            match = USAGE_ROW.match(item)
            if match:
                model = {tr("전체 모델"): tr("전체")}.get(match[1], match[1])  # a weekly row of Claude: "Claude 주간 사용량 (전체)"
                name = f"Claude {group} ({model})" if match[1] and not provider else f"{provider}{group} {match[1]}".strip()
                found.append((name, min(int(match[2]), 100)))
            elif item.startswith(tr("초기화") + " "):
                reset = item
            else:
                return []
        rows += [(label, percent, reset) for label, percent in found]
    return rows


def usage_html(text):
    """The usage corner: one bar per row, filled to the used share; the text as it is when it cannot be read as rows."""
    rows = usage_rows(text) if text else []
    if not rows:
        return f'<div class="usage">{esc(text or tr("사용량 확인 중"))}</div>'
    bars = "".join(
        f'<div class="ub{" hot" if percent >= 90 else " warn" if percent >= 70 else ""}"><span class="un">{esc(label)}</span><b>{percent}%</b>'
        f'<i style="--used:{percent}%"></i>' + (f'<small>{esc(reset)}</small>' if reset else "") + "</div>"
        for label, percent, reset in rows
    )
    return f'<div class="usage bars">{bars}</div>'


def label(topic):
    return LABELS.get(topic, topic)


render_md = functools.lru_cache(maxsize=512)(mdhtml.render)  # a message is drawn again on every look at its panel


def esc(text):
    return html.escape(str(text), quote=True)


def digest(text):
    return hashlib.md5(text.encode()).hexdigest()[:12]


def part_hash(key, part):
    """Hash of one part of a talk. The key is in it: two messages that read the same are still two parts."""
    return digest(f"{key}\n{part}")


def avatar(name):
    """A square with the first letter of the speaker. The user is 나, in black."""
    return f'<span class="av{" me" if name == USER else ""}">{esc(tr("나") if name == USER else tr(base(name))[:1])}</span>'


def shown(name):
    return tr("나") if name == USER else tr(name)


def page(title, kind, columns):
    """One page. kind says which column a narrow screen shows: main or pane; home opens the inbox with the sidebar drawer out."""
    return (
        f'<!doctype html><html lang="{html_lang()}" data-t="{esc(js_words())}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,interactive-widget=resizes-content"><link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials"><meta name="theme-color" content="#2563eb">'
        f'<title>{esc(title)}</title><style>{CSS}</style></head><body class="page-{kind}" style="--drop-text:&quot;{esc(tr("여기에 놓아 첨부"))}&quot;"><div class="app{" panel" if len(columns) == 3 else ""}">{"".join(columns)}</div>'
        f'<script src="/app.js" data-v="{JS_VERSION}"></script></body></html>'
    )


FIRST_TOPIC = "general"  # made by the new-session button while there is no topic
LATEST = 5  # sessions an open topic shows before its "show all" button


def visible(threads):
    return [t for t in threads if not t["archived"]]


def waiting_items(threads, now=None):
    """(recent, old) lists of (thread, pending item): everything that waits for the user, across topics."""
    limit = ((now or dt.datetime.now()) - dt.timedelta(days=OLD_DAYS)).strftime("%Y-%m-%d %H:%M")
    items = [(t, e) for t in visible(threads) if t["status"] == WAITING for e in t["pending"]]
    return [i for i in items if i[1]["time"] >= limit], [i for i in items if i[1]["time"] < limit]


def tab_title(thread):
    """The title of the browser tab of a session: always the same words, with ! when the user is needed and * when the work is done."""
    return {WAITING: "! ", DONE: "* "}.get(thread["status"], "") + tr("에이전트 작업")


def status_label(thread):
    """A session that only stopped is 멈춤: what waits for an answer is counted without it."""
    if thread["status"] != WAITING:
        return tr(thread["status"])
    asked = sum(item["kind"] != STALLED for item in thread["pending"])
    return f"{tr(WAITING)} {asked}" if asked else tr(STALLED)


def stalled_text(item):
    """Whose turn stopped without an answer, then the last message: a stopped session, not a question."""
    who = tr("내 메시지에 응답 없이 멈춤") if item["speaker"] == USER or not item.get("targets") else f"{', '.join(item['targets'])} {tr('차례에서 멈춤')}"
    return f"{who} {tr('· 마지막 메시지:')} {item['summary']}"


def new_session(topic):
    """The sidebar's button: the topic's input box. With no topic yet it makes the first one, which opens with that box."""
    if topic:
        return f'<a class="new" href="/?topic={quote(topic)}#say">{tr("새 세션")}</a>'
    return f'<form method="post" action="/topic"><input type="hidden" name="name" value="{FIRST_TOPIC}"><button class="new">{tr("새 세션")}</button></form>'


def settings_head(current):
    """The heading of the settings pane: its parts as tabs, the current one marked."""
    parts = [("/settings", "일반"), ("/roles", "역할"), ("/skills", "스킬"), *([("/import", "Slack에서 가져오기")] if SLACK_IMPORT else [])]
    close = f'<a class="x close" href="/" title="{tr("닫기")}" aria-label="{tr("닫기")}">×</a>'
    return head("", tr("설정"), pill=close, tabs="".join(f'<a class="tab{" on" if path == current else ""}" href="{path}">{esc(tr(name))}</a>' for path, name in parts))


def browser_settings(push_ready):
    """What this browser keeps for itself: notifications (app.js shows the button where push works) and the colour theme."""
    themes = "".join(f'<option value="{key}">{esc(tr(name))}</option>' for key, name in THEMES)
    notify = f'<button class="btn" id="push" type="button" hidden>{tr("알림 켜기")}</button>' + ("" if push_ready else f'<p class="warn">{esc(tr("알림 키를 만들지 못함 (pywebpush 없음)."))}</p>')
    return f'<h2>{esc(tr("알림"))}</h2>{notify}<h2>{esc(tr("색 테마"))}</h2><select id="theme" aria-label="{esc(tr("색 테마"))}">{themes}</select>'


def logout_form():
    return f'<form class="skillform" method="post" action="/logout"><button class="btn">{esc(tr("로그아웃"))}</button></form>' if auth.required() else ""


def side(threads, topics, chosen=None, current=None, now=None, query=""):
    """The sidebar: search, the inbox, then the topics. Only what waits for the user is bright and carries a number.

    Each topic folds its sessions: the chosen one starts open, the others shut, and app.js keeps what the user folded.
    current is the id of the open session. The chosen topic and the open session are marked, softly.
    """
    fresh, _ = waiting_items(threads, now)
    twins = twin_times(visible(threads))
    rows = [
        f'<div class="ws"><a href="/?home=1">{tr("에이전트 작업")}</a>{new_session(chosen or (topics[0] if topics else ""))}</div>'
        f'<form class="search" method="get" action="/"><input name="q" value="{esc(query)}" placeholder="{tr("검색")}"></form>'
        f'<a class="it unread{"" if chosen or query else " on"}" href="/"><span class="nm">{tr("입력 대기")}</span>{f"<span class=badge>{len(fresh)}</span>" if fresh else ""}</a>'
    ]
    starred = [t for t in threads if t["starred"]]  # favourites of every topic, archived ones too
    if starred:
        rows += [f'<div class="sec"><span>{tr("즐겨찾기")}</span></div>', *(session_item(t, current, twins.get(t["id"], "")).replace('class="it sub', 'class="it sub fav', 1) for t in starred)]
    rows.append(f'<div class="sec"><span>{tr("주제")}</span></div>')
    for name in topics:
        need = sum(t["channel"] == name for t, _ in fresh)
        new = any(t["channel"] == name and t.get("unread") for t in threads)  # a reply not yet seen: bold, no number
        on = " on" if name == chosen else ""
        more = f'<a class="more" href="/c/{quote(name)}" title="{tr("주제 설정")}">···</a>' if name == chosen else ""
        mine = [t for t in visible(threads) if t["channel"] == name]  # latest first
        subs = [session_item(t, current, twins.get(t["id"], "")) for t in mine[:LATEST]]
        if len(mine) > LATEST:  # the rest behind a button; app.js keeps what the user chose, as with the folds
            subs.append(
                f'<div class="rest">{"".join(session_item(t, current, twins.get(t["id"], "")) for t in mine[LATEST:])}</div><button class="it sub bulk showall" type="button">'
                f'<span class="less">{tr("전체 보기")} {len(mine)}</span><span class="fewer">{tr("접기")}</span></button>'
            )
        whole = any(t["id"] == current for t in mine[LATEST:])  # the open session is never hidden
        kept = sum(t["archived"] for t in threads if t["channel"] == name)
        subs.append(f'<a class="it sub bulk" href="/?topic={quote(name)}&amp;archived=1"><span class="nm">{tr("보관된 세션")} {kept}</span></a>' if kept else "")
        shut = name != chosen
        rows.append(
            f'<div class="tg{" shut" if shut else ""}{" all" if whole else ""}" data-topic="{esc(name)}" data-shut="{int(shut)}"{' data-all="1"' if whole else ""}>'
            f'<div class="it topic{" unread" if need else " fresh" if new else ""}{on}" draggable="true" data-topic="{esc(name)}" data-label="{esc(label(name))}">'
            f'<button class="fold" type="button" aria-expanded="{str(not shut).lower()}" title="{tr("세션 목록 접기/펴기")}"></button>'
            f'<a class="nm" href="/?topic={quote(name)}" draggable="false"><span class="hash">#</span>{esc(label(name))}</a>'
            f'{more}{f"<span class=badge>{need}</span>" if need else ""}</div><div class="subs">{"".join(subs)}</div></div>'
        )
    rows.append(
        f'<details class="add"><summary>{tr("＋ 새 주제")}</summary><form method="post" action="/topic">'
        f'<input name="name" required maxlength="40" placeholder="paper-review" title="{tr("글자, 숫자, -, _")}"><button class="btn">{tr("만들기")}</button></form></details>'
    )
    dock = f'<div class="sidedock">{usage_html(USAGE)}<a class="it settings" href="/settings">{tr("설정")}</a></div>'
    return f'<div class="side" data-unread="{sum(1 for t in threads if t.get("unread"))}" data-badge="{app_badge(threads)}"><div class="sidescroll">{"".join(rows)}</div>{dock}</div>'


def moment(when):
    """A "YYYY-MM-DD HH:MM" as short as it can be told: today's by the time, another day's with its date."""
    return when[11:16] if when[:10] == dt.date.today().isoformat() else when[5:16]


def twin_times(threads):
    """thread id -> when it began, for the sessions that share their title with another of the same topic."""
    seen = {}
    for t in threads:
        seen.setdefault((t["channel"], t["title"]), []).append(t)
    return {t["id"]: moment(t["entries"][0]["time"]) for same in seen.values() if len(same) > 1 for t in same}


def at_mark(when):
    return f'<span class="at">{esc(when)}</span>' if when else ""


def session_item(thread, current=None, when=""):
    need, unread = thread["status"] == WAITING, thread.get("unread")
    read = " done" if thread["status"] == DONE else ""
    kind = " on" if thread["id"] == current else (" need" if need else "") + (" fresh" if unread else read)  # bold says unseen, nothing else
    drag = f' draggable="true" data-session="{esc(thread["id"])}" data-topic="{esc(thread["channel"])}" data-title="{esc(thread["title"])}"'
    flags = {"star": thread["starred"], "kept": thread["archived"], "busy": thread["status"] == RUNNING and thread.get("web"), "ro": not thread.get("web")}
    drag += "".join(f' data-{key}="1"' for key, on in flags.items() if on)  # what the right-click menu offers (app.js)
    star = '<span class="star">★</span>' if thread["starred"] else ""
    shape, says = ("dotq", WAITING) if need else ("ring", RUNNING) if thread["status"] == RUNNING else ("", "")
    mark = f'<span class="{shape}" title="{esc(tr(says))}"></span>' if shape else ""
    return f'<a class="it sub{kind}" href="{esc(thread["url"])}"{drag}><span class="nm">{esc(thread["title"])}</span>{at_mark(when)}{star}{mark}</a>'


def marked(text, query):
    """Text escaped for the page, every place that holds the words searched for marked, whatever the case."""
    parts = re.split(f"({re.escape(query)})", text, flags=re.IGNORECASE) if query else [text]
    return "".join(f"<mark>{esc(part)}</mark>" if i % 2 else esc(part) for i, part in enumerate(parts))


def session_row(t, snippet=None, when="", query="", lead=""):
    """A session as a line of a list in the main column: topic pages and search results."""
    state = (tr("보관됨") + " · " if t["archived"] else "") + status_label(t)
    return (
        f'<a class="row{" need" if t["status"] == WAITING else ""}" href="{esc(t["url"])}"><div class="t"><span>{marked(t["title"], query)}{at_mark(when)}</span><span>{esc(t["last"][11:16] if t["last"][:10] == dt.date.today().isoformat() else t["last"][5:10])}</span></div>'
        f'<div class="s">{esc(lead)}{marked(t["summary"] if snippet is None else snippet, query)}</div><div class="st">{esc(state)}</div></a>'
    )


def question_row(thread, item, back="", kind=False, link=None):
    """One waiting item as a line: its choices to mark, answering in words, and closing it without an answer.

    A marked choice is sent only by the session's one send button (pick_form), with the choices of its other questions.

    The forms carry only the item's key: the server looks the question up itself.
    """
    url = esc(thread["url"])
    key = f'<input type="hidden" name="answers" value="{esc(item["key"])}">' + (f'<input type="hidden" name="back" value="{esc(back)}">' if back else "")
    label = tr({QUESTION: "질문"}.get(item["kind"], item["kind"]))
    lead = f'<span class="k">{esc(label)}</span>' if kind else f'<span class="who">{esc(item["speaker"])}</span>'
    words = stalled_text(item) if item["kind"] == STALLED else item["question"]
    text = f'<a class="t" href="{esc(link)}">{esc(words)}</a>' if link else f'<span class="t">{esc(words)}</span>'
    row = '<div class="q stalled">' if item["kind"] == STALLED else '<div class="q">'
    acts = ""
    if not item.get("key"):  # a card: it is answered on the card, in the session
        return f'<div class="q">{lead}{text}<a class="btn" href="{url}">{tr("열기")}</a></div>'
    words_too = f'<a class="btn" href="{url}?answer={quote(item["key"])}#say">{tr("직접 답하기")}</a>' if thread["web"] and item["kind"] == QUESTION else ""
    if thread["web"] and item.get("options"):  # answering in words stands with the choices, as the last of them
        form = esc(f"pick-{thread['id']}")
        acts += '<span class="acts">' + "".join(f'<label class="btn opt"><input type="radio" name="pick|{esc(item["key"])}" value="{esc(o)}" form="{form}">{esc(o)}</label>' for o in item["options"]) + f"{words_too}</span>"
    else:
        acts += words_too
    acts += f'<form class="acts" method="post" action="{url}/dismiss">{key}<button class="x" title="{tr("답하지 않고 닫기")}">×</button></form>'
    return f'{row}{lead}{text}{acts}</div>'


def pick_form(thread, back=""):
    """The one button that sends every choice marked in a session, as one message. Empty when nothing has choices."""
    if not thread["web"] or not any(item.get("key") and item.get("options") for item in thread["pending"]):
        return ""
    hidden = f'<input type="hidden" name="back" value="{esc(back)}">' if back else ""
    return f'<form id="{esc(f"pick-{thread["id"]}")}" class="q send-picks" method="post" action="{esc(thread["url"])}/say">{hidden}<button class="btn pri pick" disabled="">{tr("선택한 답 전달")}</button></form>'


def dock(thread):
    """The questions of a session that wait for the user, right above the input box: always in view."""
    waiting = [question_row(thread, item) for item in thread["pending"] if item["kind"] != STALLED]
    stopped = [question_row(thread, item) for item in thread["pending"] if item["kind"] == STALLED]
    count = f'<div class="dh">{tr("답할 질문")} {len(waiting)}</div>' if len(waiting) > 1 or (waiting and stopped) else ""
    parts = (count + "".join(waiting)) + (f'<div class="dh">{tr("멈춘 작업")} {len(stopped)}</div>{"".join(stopped)}' if stopped else "")
    return f'<div class="dock">{parts}{pick_form(thread)}</div>' if parts else ""


def is_lead(name):
    return bool(store.LEAD) and base(name) == store.LEAD


def in_talk(speaker):
    return speaker in (USER, "봇") or is_lead(speaker)


def tail_body(text):
    """The end of a text still being written, plain, in the room of a summary: the last summary.SHOW_LINES lines (no blank or
    code-fence lines), and the style clips what wraps to as many screen lines."""
    lines = [line for line in text[-2000:].splitlines() if line.strip() and not line.strip().startswith("```")][-summary.SHOW_LINES:]
    return f'<div class="body sum tail"><div>{esc(chr(10).join(lines))}</div></div>'


def clock(view, name):
    """The time an agent has worked on its turn: app.js writes m:ss into it each second from the start (data-start, whole seconds,
    so the page does not change on its own every second). Nothing when the start is not known."""
    start = view.get("since", {}).get(name)
    return f'<span class="el" data-start="{int(start)}"></span>' if start else ""


def agent_at_work(thread, view, name, text):
    """One agent at work, above the input box: who, its last tool and its status line; then the last lines of its text
    or its summary (summary.SHOW_LINES at most); the whole text and the steps folded under them."""
    tools = [s for s in thread["running"].get(name, []) if s.get("type") == "tool"]
    status = view.get("status", {}).get(name)
    head = f'<div class="who"><span class="pulse"></span><b>{esc(name)}</b> {tr("작업 중")}{clock(view, name)}<div class="st">{esc(status or (tools[-1]["name"] if tools else ""))}</div></div>'
    steps = steps_html(thread["running"].get(name, [])[-5:])
    made = file_chips(thread, [f for f in view.get("files", ()) if f["entry"] is None and f["agent"] == name])  # written so far in this turn
    body, fold = f'{steps}{live_body(text)}', ""
    if base(name) in store.SUMMARY_AGENTS and name in view.get("replying", ()):  # its answer: the last lines of the text in front, the whole text and the steps folded under them
        body, fold = tail_body(text), f'{steps}{live_body(text)}'
    elif base(name) in store.SUMMARY_AGENTS and view.get("summary", {}).get(name):  # the summary in front, the raw steps and text folded; none yet: shown as they are
        body, fold = f'<div class="body sum">{esc(chr(10).join(view["summary"][name].splitlines()[:summary.SHOW_LINES]))}</div>', body  # the model may write more
    elif text.strip():  # writing, no summary yet: only the latest lines, as many as a summary shows; the whole text and the steps fold under them
        body, fold = tail_body(text), body
    folded = f'<details class="step" data-k="raw-{esc(name)}"><summary>{tr("원문")}</summary>{fold}</details>' if fold else ""  # the raw fold last, at the lower left
    return f'<div class="agent" data-agent="{esc(name)}">{head}{body}{made}{folded}</div>'


def working(thread, view):
    """Who works right now and on what, each agent with its text, summary or steps: the lead streams in the talk instead.
    The input box below it stops them: its send button turns into a stop button while it is empty."""
    agents = "".join(agent_at_work(thread, view, name, text) for name, text in view.get("live", {}).items() if not is_lead(name))
    lines = []
    if view.get("compacting"):
        lines.append(f'<span class="pulse"></span><b>{esc(view["compacting"])}</b> {tr("세션 압축 중")}')
    answering = view.get("answering", [])
    lines += [f'<span class="wait">{tr("답 전달 대기 중:") if text in answering else tr("대기:")} {esc(one_line(text))}</span>' for text in view.get("queued", [])]
    if not thread["web"] or not (agents or lines or view.get("cards")):
        return ""
    who = f'<div class="who">{"<br>".join(lines)}</div>' if lines else "" if agents else f'<div class="who">{tr("응답을 기다리는 요청 있음")}</div>'
    return '<div class="working">' + (f'<div class="agents">{agents}</div>' if agents else "") + f'{who}</div>'


def composer(action, placeholder, topic=None, answering=None):
    """The input box. Files can be picked, dropped on the page or pasted: app.js lists them before they are sent."""
    hidden = f'<input type="hidden" name="channel" value="{esc(topic)}">' if topic else ""
    if answering:
        hidden += (
            f'<input type="hidden" name="answers" value="{esc(answering["key"])}"><div class="replying">{tr("답하는 질문:")} {esc(answering["question"])} '
            f'<a href="{esc(action[:-4])}">{tr("취소")}</a></div>'
        )
    return (
        f'<form class="composer" method="post" action="{esc(action)}" enctype="multipart/form-data">{hidden}<div class="atts"></div>'
        f'<div class="menu" hidden></div><textarea name="text" rows="2" required placeholder="{esc(placeholder)}"></textarea>'
        f'<div class="bar"><label class="btn txt attach">{tr("＋ 첨부")}<input type="file" name="files" multiple></label>'
        f'<button class="btn txt mic" type="button" hidden title="{tr("음성 입력: 다시 누르면 끝")}" aria-label="{tr("음성 입력")}">'
        '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/><path d="M12 18v4"/></svg></button>'
        f'<label class="btn txt"><input type="checkbox" name="plan" value="1"> {tr("계획 먼저")}</label>'
        f'<span class="sp"></span><button class="btn cut" title="{tr("작업이 끝난 뒤 전달 (Ctrl+Enter)")}">{tr("끝난 뒤 전달")}</button>'
        + (f'<button class="send" name="interrupt" value="1" title="{tr("보내기: 작업 중이면 즉시 멈추고 이 지시를 진행 담당에게 전달 (Enter)")}"><span class="up">↑</span><span class="cutin">{tr("끼어들기")}</span></button><button class="stop" formaction="{esc(action[:-4])}/stop" formnovalidate title="{tr("작업 중단")}">■</button>' if action.endswith("/say") else f'<button class="send" title="{tr("보내기 (Enter)")}">↑</button>')
        + '</div></form>'
    )


MENU = lambda: (f'<button class="menu-btn" type="button" aria-label="{tr("주제와 세션 목록")}" title="{tr("주제와 세션 목록")}">'  # a phone opens the sidebar as a drawer with it (app.js)
        '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg></button>')


def render_login(target, error=""):
    """The password form. target: where to go on after the login (already checked by auth.safe_next)."""
    note = f'<p class="warn">{esc(error)}</p>' if error else ""
    form = (
        f'<form class="skillform login" method="post" action="/login"><h2>{esc(tr("에이전트 작업 로그인"))}</h2>{note}'
        f'<input type="hidden" name="next" value="{esc(target)}">'
        f'<label>{esc(tr("비밀번호"))} <input type="password" name="password" required autofocus autocomplete="current-password"></label>'
        f'<div class="line"><button class="btn pri">{esc(tr("로그인"))}</button></div></form>'
    )
    return page(tr("로그인"), "main", [f'<div class="main"><div class="scroll"><div class="pad">{form}</div></div></div>'])


def head(crumb, title, tabs="", pill=""):
    return f'<div class="head">{MENU()}<div class="crumb">{crumb}</div><div class="row1"><h1>{esc(title)}</h1>{pill}</div><div class="tabs">{tabs}</div></div>'


def inbox_rows(items, at=None):
    """Waiting items grouped by session. The question itself opens the message it came from in the panel."""
    out, last = [], None
    for thread, item in items:
        if not last or thread["id"] != last["id"]:
            out.append(pick_form(last, "/") if last else "")
            out.append(f'<div class="grp"># {esc(label(thread["channel"]))} · <a href="{esc(thread["url"])}"><b>{esc(thread["title"])}</b></a></div>')
            last = thread
        index = item["key"].split(":")[0] if item.get("key") else ""
        link = f"/?at={quote(thread['id'])}:{index}" if index else thread["url"]
        row = question_row(thread, item, "/", True, link)
        out.append(row.replace('<div class="q', '<div class="q sel', 1) if at == (thread["id"], index) else row)
    out.append(pick_form(last, "/") if last else "")
    return "".join(out)


def render_inbox(threads, topics, at=None, kind="inbox", now=None):
    """The inbox. at: (thread id, entry index) of the message shown in the panel."""
    fresh, old = waiting_items(threads, now)
    body = inbox_rows(fresh, at) or f'<p class="hint pad">{tr("기다리는 항목 없음")}</p>'
    if old:
        body += f'<details class="older"{" open" if at and at[0] in {t["id"] for t, _ in old} else ""}><summary>{tr("오래된 항목")} {len(old)} ({OLD_DAYS}{tr("일 넘음)")}</summary>{inbox_rows(old, at)}</details>'
    main = f'<div class="main">{head("", tr("입력 대기"), pill=f"<span class=count>{len(fresh)}</span>")}<div class="inbox">{body}</div></div>'
    thread = next((t for t in threads if at and t["id"] == at[0]), None)
    columns = [side(threads, topics, None, None, now), main]
    if thread and at[1].isdigit() and int(at[1]) < len(thread["entries"]):
        columns.append(pane(thread, int(at[1]), "/", f'<a class="btn" href="{esc(thread["url"])}">{tr("세션 열기")}</a>'))
    return page(tr("에이전트 작업"), "pane" if len(columns) == 3 else kind, columns)


def render_search(threads, topics, query, found):
    """Sessions whose title or text holds the query. found: (thread, snippet) pairs, archived sessions included."""
    form = f'<form class="search big" method="get" action="/"><input name="q" value="{esc(query)}" placeholder="{tr("제목과 본문에서 찾기")}" autofocus></form>'
    twins = twin_times([t for t, _ in found])
    rows = "".join(session_row(t, snippet, twins.get(t["id"], ""), query, f"# {label(t['channel'])} · ") for t, snippet in found) or (f'<p class="hint pad">{tr("찾은 세션 없음")}</p>' if query else "")
    main = f'<div class="main">{head("", f"{tr('검색:')} {query}" if query else tr("검색"), pill=f"<span class=count>{len(found)}</span>" if query else "")}<div class="scroll">{form}{rows}</div></div>'
    return page(f"{tr('검색:')} {query}", "search", [side(threads, topics, None, None, None, query), main])


def render_topic(topic, threads, topics, members, archived=False):
    """A topic with no session open: its sessions, and the place to start one."""
    mine = [t for t in threads if t["channel"] == topic and t["archived"] == archived]
    twins = twin_times(mine)
    rows = "".join(session_row(t, when=twins.get(t["id"], "")) for t in mine) or f'<p class="hint pad">{tr("세션 없음")}</p>'
    tabs = f'<span class="tab on">{tr("보관된 세션") if archived else tr("세션")} {len(mine)}</span><span class="right"><a href="/roles">{tr("역할")} {len(members)}</a><a class="set" href="/c/{quote(topic)}">{tr("설정")}</a></span>'
    main = f'<div class="main">{head("", label(topic), tabs)}<div class="scroll">{rows}</div>{composer("/new", tr("새 세션: 에이전트에게 맡길 일. @이름으로 지목, @모두는 전원"), topic)}</div>'
    return page(label(topic), "main", [side(threads, topics, topic), main])


def memory_html(topic, items):
    """The topic's memory: each file folded, its text editable; every file but the index can be deleted after a confirmation."""
    url = f"/c/{quote(topic)}"
    rows = "".join(
        f'<details class="step"><summary>{esc(name)}</summary><form class="skillform" method="post" action="{url}/memory"><input type="hidden" name="name" value="{esc(name)}">'
        f'<textarea name="text" rows="10">{esc(text)}</textarea><button class="btn">{tr("저장")}</button></form>'
        + ("" if name == "MEMORY.md" else f'<form class="line" method="post" action="{url}/memory-delete"><input type="hidden" name="name" value="{esc(name)}">'
           f'<label><input type="checkbox" name="confirm" value="1" required> {tr("이 항목을 지우는 데 동의")}</label><button class="btn danger">{tr("지우기")}</button></form>')
        + "</details>"
        for name, text in items
    )
    return f'<h2>{tr("메모리")}</h2>' + (rows or f'<p class="hint">{tr("저장된 메모리 없음")}</p>')


def render_settings(topic, threads, topics, agents, members, cwd, default_cwd, slack_sessions, notes=(), memory=(), instructions=""):
    """Agents, work folder, instructions and memory of a topic, and the two-step delete."""
    count = sum(t["channel"] == topic for t in threads)  # archived sessions move with the topic too
    boxes = "".join(f'<label><input type="checkbox" name="agents" value="{esc(a)}"{" checked" if a in members else ""}> {esc(a)}</label>' for a in agents)
    slack = f" {tr('이 중')} {slack_sessions}{tr('개는 Slack에서 시작한 세션: Slack에서 이어 쓰면 같은 이름의 폴더가 새로 생김.')}" if slack_sessions else ""
    at = topics.index(topic) if topic in topics else 0
    place = (
        f'<h2>{tr("이름")}</h2><form class="line" method="post" action="/c/{quote(topic)}/rename"><input name="label" size="30" maxlength="40" value="{esc(label(topic))}">'
        f'<button class="btn">{tr("바꾸기")}</button></form><p class="hint">{tr("화면에 보이는 이름만 바뀜. 기록 폴더는 그대로(")}{esc(topic)}{tr("). 비우면 원래 이름.")}</p>'
        f'<h2>{tr("순서")}</h2><form class="line" method="post" action="/c/{quote(topic)}/shift">'
        f'<button class="btn" name="to" value="up"{" disabled" if at == 0 else ""}>{tr("위로")}</button>'
        f'<button class="btn" name="to" value="down"{" disabled" if at == len(topics) - 1 else ""}>{tr("아래로")}</button></form>'
    )
    body = (
        "".join(f'<p class="warn">{esc(note)}</p>' for note in notes) + place
        + f'<form method="post" action="/c/{quote(topic)}"><h2>{tr("에이전트")}</h2><div class="line">{boxes}</div><p class="hint">{tr("아무도 고르지 않으면 전원.")}</p>'
        f'<h2>{tr("작업 폴더")}</h2><input name="cwd" size="60" value="{esc(cwd or "")}" placeholder="{esc(default_cwd or tr("역할별 기본 폴더"))}">'
        f'<p class="hint">{tr("비우면 기본 폴더. 없는 폴더는 적용되지 않음. 다음 메시지부터 적용.")}</p><button class="btn pri">{tr("저장")}</button></form>'
        + f'<h2>{tr("주제 지시문")}</h2><form class="skillform" method="post" action="/c/{quote(topic)}/instructions"><textarea name="text" rows="6">{esc(instructions)}</textarea><button class="btn">{tr("저장")}</button></form>'
        + memory_html(topic, memory)
        + f'<h2>{tr("주제 지우기")}</h2><form method="post" action="/c/{quote(topic)}/delete">'
        f'<p class="hint">{tr("세션")} {count}{tr("개의 기록을 보관 폴더(logs/_archive)로 옮김. 파일은 삭제하지 않음.")}{slack}</p>'
        f'<div class="line"><label><input type="checkbox" name="confirm" value="{esc(topic)}" required> {esc(label(topic))} {tr("주제를 지우는 데 동의")}</label>'
        f'<button class="btn danger">{tr("지우기")}</button></div></form>'
    )
    main = f'<div class="main">{head(f"# {esc(label(topic))}", f"{label(topic)} {tr('설정')}")}<div class="scroll pad">{body}</div></div>'
    return page(f"{label(topic)} {tr('설정')}", "main", [side(threads, topics, topic), main])


def render_skills(threads, topics, made, editing=None, notes=(), draft=None):
    """Skills made here: the list, and the form that makes or changes one. made: (name, description) pairs.

    counts: how many commands and skills the '/' menu offers in all. editing: (name, description, body) of the one being changed.
    """
    name, desc, body = draft or editing or ("", "", "")
    rows = "".join(
        f'<div class="row skill"><div class="t"><span>/{esc(n)}</span><span><a href="/skills?edit={quote(n)}">{tr("고치기")}</a></span></div><div class="s">{esc(d)}</div>'
        f'<form method="post" action="/skills/{quote(n)}/delete"><button class="btn txt">{tr("지우기")}</button></form></div>'
        for n, d in made
    ) or f'<p class="hint pad">{tr("여기서 만든 스킬 없음.")}</p>'
    target = f"/skills/{quote(editing[0])}" if editing else "/skills"
    field = f'<input type="hidden" name="name" value="{esc(name)}"><b>/{esc(name)}</b>' if editing else f'<input name="name" required maxlength="40" pattern="[a-z0-9]+(-[a-z0-9]+)*" value="{esc(name)}" placeholder="{tr("영문 소문자, 숫자, 하이픈")}">'
    form = (
        "".join(f'<p class="warn">{esc(note)}</p>' for note in notes)
        + f'<form class="skillform" method="post" action="{target}"><h2>{tr("스킬 고치기") if editing else tr("새 스킬")}</h2>'
        f'<label>{tr("이름")} {field}</label><label>{tr("설명")} <input name="desc" required maxlength="300" size="70" value="{esc(desc)}" placeholder="{tr("언제 쓰는 스킬인지 한 줄. 에이전트가 이 설명을 보고 고름")}"></label>'
        f'<label>{tr("내용")}<textarea name="body" required rows="12" placeholder="{tr("에이전트가 따를 지시. Markdown.")}">{esc(body)}</textarea></label>'
        f'<div class="line"><button class="btn pri">{tr("저장") if editing else tr("만들기")}</button>{f"<a class=btn href=/skills>{tr('취소')}</a>" if editing else ""}</div></form>'
        f'<p class="hint">{tr("기존 스킬과 플러그인 스킬은 여기서 바꿀 수 없음.")}</p>'
    )
    main = f'<div class="main">{settings_head("/skills")}<div class="scroll">{rows}<div class="pad">{form}</div></div></div>'
    return page(tr("스킬"), "main", [side(threads, topics), main])


def render_import(threads, topics, rows, settings, unmatched, result=None):
    """Bringing the Slack bot's sessions over. rows: topic -> counts of what would come and what stays, with the reason."""
    table = "".join(
        f'<tr><td># {esc(label(topic))}</td><td>{count.get("가져옴", 0)}</td><td>{esc(", ".join(f"{tr(why)} {n}" for why, n in count.items() if why != "가져옴") or tr("없음"))}</td></tr>'
        for topic, count in rows.items()
    )
    coming = sum(count.get("가져옴", 0) for count in rows.values())
    wanted = "".join(
        f'<li># {esc(label(topic))}: {esc(", ".join(filter(None, [tr("에이전트") + " " + " · ".join(w["agents"]) if w["agents"] else "", tr("작업 폴더") + " " + w["cwd"] if w["cwd"] else ""])))}</li>'
        for topic, w in settings.items() if w["agents"] or w["cwd"]
    )
    done = ""
    if result:
        took = sum(count.get("가져옴", 0) for count in result["topics"].values())
        fresh = f' {tr("그중 에이전트 세션")} {result["dropped"]}{tr("개는 다른 폴더에서 돈 것이라 이어받지 못함: 그 에이전트는 다음 턴에 대화 기록 전체를 다시 받음.")}' if result["dropped"] else ""
        done = f'<p class="ok">{esc(result["at"])}{tr("에 세션")} {took}{tr("개를 가져옴.")}{fresh}</p>'
    body = (
        f'{done}<p>{tr("Slack 봇이 가진 세션을 이 창구로 복사함. 가져온 세션은 에이전트가 이전 대화를 기억한 채로 여기서 이어지고, 옮기기와 지우기도 여기서 만든 세션과 같아짐.")}</p>'
        f'<table class="plain"><thead><tr><th>{tr("주제")}</th><th>{tr("가져올 세션")}</th><th>{tr("남는 세션")}</th></tr></thead><tbody>{table}</tbody></table>'
        + (f'<h2>{tr("함께 옮기는 주제 설정")}</h2><ul>{wanted}</ul>' if wanted else "")
        + (f'<p class="hint">{tr("이름을 찾지 못한 Slack 채널")} {len(unmatched)}{tr("개의 설정은 옮기지 않음.")}</p>' if unmatched else "")
        + f'<form method="post" action="/import"><button class="btn pri"{"" if coming else " disabled"}>{tr("세션")} {coming}{tr("개 가져오기")}</button></form>'
        f'<p class="hint">{tr("여러 번 눌러도 됨. 여기서 이미 이어 쓴 세션은 덮어쓰지 않음. Slack의 기록은 건드리지 않음.")} '
        f'{tr("가져온 뒤에는 그 세션을 여기서만 이어 쓸 것: Slack에서도 이어 쓰면 기록이 둘로 갈라짐.")}</p>'
    )
    main = f'<div class="main">{settings_head("/import")}<div class="scroll pad">{body}</div></div>'
    return page(tr("Slack에서 가져오기"), "main", [side(threads, topics), main])


def steps_html(steps):
    """The thoughts and tool calls behind a reply: one folded line each, the result inside."""
    rows = []
    for step in steps:
        if step.get("type") == "thought":
            name, line, more = tr("생각"), one_line(step.get("text", "")), step.get("text", "")
        elif step.get("type") == "permission":
            name, line, more = tr("권한"), f'{step.get("name")}: {step.get("text")}', ""
        else:
            result = f'\n→ {"(" + tr("오류") + ") " if step.get("failed") else ""}{step["result"]}' if step.get("result") is not None else ""
            name, line, more = step.get("name"), " ".join(str(step.get("input", "")).split())[:160], f'{step.get("input", "")}{result}'
        fold = f'<pre class="out">{esc(more)}</pre>' if more else ""
        rows.append(f'<details class="step"><summary><b>{esc(name)}</b> {esc(line)}</summary>{fold}</details>')
    return "".join(rows)


def day_line(date):
    day = dt.date.fromisoformat(date)
    shown = f"{day:%a, %b} {day.day}" if html_lang() == "en" else f"{day.month}월 {day.day}일 {WEEKDAYS[day.weekday()]}요일"
    return f'<div class="day"><span>{shown}</span></div>'


def svg(paths):
    return f'<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths}</svg>'


OK_ICON, CANCEL_ICON = svg('<path d="M20 6 9 17l-5-5"/>'), svg('<path d="M18 6 6 18M6 6l12 12"/>')


def edit_form(index, entry, thread):
    """For a message of mine in a session started here: the form that edits it in place, opened by the right-click menu (app.js).

    The form holds the original and stays hidden until then. Sending it drops everything after the message.
    """
    if not thread.get("web") or entry["speaker"] != USER:
        return ""
    url, at = esc(thread["url"]), f'<input type="hidden" name="index" value="{index}">'
    return (
        f'<form class="editform" method="post" action="{url}/edit" hidden>{at}<input type="hidden" name="was" value="{digest(entry["text"])}"><textarea name="text" rows="3" required>{esc(typed(entry["text"]))}</textarea>'
        f'<div class="acts"><button class="icon cancel" type="button" title="{tr("취소")}" aria-label="{tr("수정 취소")}">{CANCEL_ICON}</button>'
        f'<button class="icon ok" title="{tr("수정해서 다시 진행")}" aria-label="{tr("수정해서 다시 진행")}">{OK_ICON}</button></div></form>'
    )


def unasked(text, index, thread):
    """A reply's text without the questions its box above the input holds (or that were closed: struck through under it).
    An answered question stays, without its list of choices."""
    held = {item["question"] for item in [*thread["pending"], *thread["dismissed"]] if item.get("key", "").split(":")[0] == str(index)}

    def line(found):
        question = asked(found.group(1), True)["question"]
        return "" if question in held else found.group(0).replace(found.group(1), question)

    return ASK_NOTE_RE.sub(line, text).strip()


def message(index, entry, thread, opened=None, files=(), full=False):
    """One log entry. The steps open in the panel, from the right-click menu (app.js). full: the original as written; otherwise its first line."""
    asks = sum(1 for item in thread["pending"] if item.get("key", "").split(":")[0] == str(index))
    to = f'<span class="to">→ {esc(", ".join(entry["targets"]))}</span>' if entry["targets"] else ""
    mark = f'<span class="qmark">{tr("질문")} {asks}</span>' if asks else ""
    closed = "".join(
        f'<div class="closed"><s>{esc(item["question"])}</s><span>{tr("닫음")}</span><form method="post" action="{esc(thread["url"])}/reopen">'
        f'<input type="hidden" name="answers" value="{esc(item["key"])}"><button class="btn txt">{tr("되돌리기")}</button></form></div>'
        for item in thread["dismissed"] if item["key"].split(":")[0] == str(index)
    )
    quiet = " rec" if entry["kind"] == RECORD or entry["speaker"] == "봇" else ""
    kind = f"{RECORD} · " if entry["kind"] == RECORD else ""
    text, summed = without_halt(entry["text"]) if full else "", entry.get("summary", "")
    cut = next((h for h in ADDED_HEADS if entry["speaker"] == USER and entry["text"].startswith(h)), "")
    if cut:  # said by a mark beside the name, not by words in the message
        to = f'<span class="to">{tr("끼어들기")}</span>{to}'
        text, summed = text.removeprefix(cut), summed.removeprefix(cut)
    elif full and entry["speaker"] != USER and thread.get("web"):
        text = unasked(text, index, thread)
    body = f'<div class="body md">{render_md(text)}</div>' if full else f'<div class="body">{esc(kind + summed)}</div>'
    web = ' data-web="1"' if thread.get("web") else ""  # branching and editing are offered only where the session goes on here
    return (
        f'<div class="msg{quiet}{" sel" if opened == index else ""}" data-i="{index}"{web} tabindex="0">{avatar(entry["speaker"])}<div><div class="l1"><span class="nm">{esc(shown(entry["speaker"]))}</span>'
        f'<span class="tm">{esc(entry["time"][11:])}</span>{to}{mark}</div>{body}{edit_form(index, entry, thread)}{file_chips(thread, files_of_entry(thread, index, files))}{closed}</div></div>'
    )


def card_form(url, ts, card):
    """A question, plan or permission request that waits for a click: Slack's blocks drawn as a form."""
    parts, buttons = [f'<input type="hidden" name="card" value="{esc(ts)}">'], []
    for block in card["blocks"]:
        if block.get("type") == "section":
            parts.append(f'<div class="code">{esc(MARKUP_RE.sub(r"\1", block["text"]["text"]))}</div>')
        for element in block.get("elements", []) if block.get("type") == "actions" else []:
            if element.get("type") == "checkboxes":
                ticked = {o["value"] for o in element.get("initial_options", [])}
                for option in element["options"]:
                    mark = " checked" if option["value"] in ticked else ""
                    parts.append(f'<label><input type="checkbox" name="check|{esc(block["block_id"])}" value="{esc(option["value"])}"{mark}> {esc(option["text"]["text"])}</label>')
            else:
                style = {"danger": "", "primary": " pri"}.get(element.get("style"), "")
                pressed = f'{block["block_id"]}|{element["action_id"]}|{element["value"]}'
                buttons.append(f'<button class="btn{style}" name="press" value="{esc(pressed)}">{esc(element["text"]["text"])}</button>')
    note = f'<p class="warn">{esc(card["note"])}</p>' if card.get("note") else ""
    return f'<form class="box need" method="post" action="{esc(url)}/act"><b class="ttl">{esc(card["text"])}</b>{"".join(parts)}<div class="acts">{"".join(buttons)}</div>{note}</form>'


def live_body(text):
    """Live text drawn as Markdown, as the reply will be: a code block still open is a code block already."""
    return f'<div class="body md">{mdhtml.render(text) if text else "…"}</div>'


def live_message(thread, view, name, text):
    """The lead's reply while it is being written, in the talk: same shape as a message, status in place of the time."""
    status = view.get("status", {}).get(name) or ""
    mark = f'<span class="tm"><span class="pulse"></span>{esc(status)}{clock(view, name)}</span>'
    made = file_chips(thread, [f for f in view.get("files", ()) if f["entry"] is None and f["agent"] == name])
    return f'<div class="msg live" data-agent="{esc(name)}">{avatar(name)}<div><div class="l1"><span class="nm">{esc(shown(name))}</span>{mark}</div>{live_body(text)}{made}</div></div>'


def talk_items(thread, view=None, opened=None):
    """The messages of a session as (key, html): the page replaces only the parts that changed."""
    view, out, day = view or {}, [], None
    notes = [(n, f'<div class="msg rec">{avatar("봇")}<div><div class="l1"><span class="nm">{tr("봇")}</span><span class="tm">{esc(time)}</span></div><div class="body">{esc(text)}</div></div></div>', at) for n, (time, text, at) in enumerate(view.get("notes", []))]
    for i, entry in enumerate(thread["entries"]):
        out += [(f"n{n}", html) for n, html, at in notes if at == i]  # written before this message
        if not in_talk(entry["speaker"]):
            continue
        if entry["time"][:10] != day:
            day = entry["time"][:10]
            out.append((f"d{day}", day_line(day)))
        out.append((f"m{i}", message(i, entry, thread, opened, view.get("files", ()), True)))  # every message as written: the digests are the flow's
    out += [(f"n{n}", html) for n, html, at in notes if at >= len(thread["entries"])]
    out += [(f"live-{name}", live_message(thread, view, name, text)) for name, text in view.get("live", {}).items() if is_lead(name)]
    out += [(f"c{ts}", card_form(thread["url"], ts, card)) for ts, card in view.get("cards", [])]
    return out  # other agents at work are shown above the input box (working), not here


def talk(thread, view=None, opened=None):
    """talk_items as HTML: each part in a wrapper that carries its key and a hash of its content."""
    return "".join(f'<div data-k="{esc(key)}" data-h="{part_hash(key, part)}">{part}</div>' for key, part in talk_items(thread, view, opened))


def btw_items(items):
    """The side questions (/btw) of a session with their answers, oldest first, drawn as the talk draws messages: mine, then the agent's. "" when none are open."""
    out = []
    for item in items:
        if item["answer"] is not None:
            answer = f'<div class="body md">{render_md(item["answer"])}</div>'
        else:  # being made: what is written so far, then the seconds waited (app.js counts on from data-age)
            age = max(0, int(time.time() - item.get("started", time.time())))
            written = f'<div class="body bqq">{esc(item["partial"])}</div>' if item.get("partial") else ""
            answer = f'{written}<p class="tm wait" data-age="{age}" data-id="{esc(str(item.get("started", "")))}">{tr("답하는 중… {n}초", n=age)}</p>'
        head = lambda name: f'<div class="l1"><span class="nm">{esc(shown(name))}</span><span class="tm">{esc(item["time"])}</span></div>'
        mine = f'<div class="msg">{avatar(USER)}<div>{head(USER)}<div class="body bqq">{esc(item["question"])}</div></div></div>'
        theirs = f'<div class="msg">{avatar(item["agent"])}<div>{head(item["agent"])}{answer}</div></div>'
        out.append(f'<div class="bq">{mine}{theirs}</div>')
    return "".join(out)


def btw_pane(url, items):
    """The panel of side questions beside the talk: the talk goes on at the left, x shuts the panel."""
    return (
        f'<div class="pane btw" id="btw">{GRIP()}<div class="ph"><b>/btw</b>'
        f'<form class="xf" method="post" action="{esc(url)}/btw-close"><button class="x" title="{tr("닫기")}">×</button></form></div>'
        f'<div class="pb" id="btwbody">{btw_items(items)}</div></div>'
    )


def pane(thread, index, close, extra=""):
    """The panel beside the talk: one message in full, with the steps that led to it."""
    entry = thread["entries"][index]
    to = f' · → {esc(", ".join(entry["targets"]))}' if entry["targets"] else ""
    return (
        f'<div class="pane">{GRIP()}<div class="ph">{avatar(entry["speaker"])}<div><b>{esc(shown(entry["speaker"]))}</b> <span class="tm">{esc(entry["time"][5:])}{to}</span></div>'
        f'<a class="x" href="{esc(close)}" title="{tr("닫기")}">×</a></div><div class="pb">{steps_html(thread["steps"].get(index, ()))}'
        f'<div class="md">{render_md(without_halt(entry["text"]))}</div>{extra}</div></div>'
    )


def file_chips(thread, files, tab=""):
    """Files as buttons under a message: the name and the kind. Each opens in the panel, beside what is on screen."""
    out = [
        f'<a class="file" href="{esc(thread["url"])}?f={info["n"]}{tab}"><span>{esc(info["name"])}{f" v{info['version']}" if info.get("version") else ""}</span>'
        f'<span class="meta">{esc(tr(info["kind"]))} · {artifacts.size_label(info["size"])}</span></a>'
        for info in files
    ]
    return f'<div class="files">{"".join(out)}</div>' if out else ""


def files_of_entry(thread, index, files):
    """The files that came with one message. Files registered before entries were kept go with the bot's note that names them."""
    entry = thread["entries"][index]
    named = entry["summary"][5:].strip() if entry["speaker"] == "봇" and entry["summary"].startswith("산출물:") else None
    return [f for f in files if f["entry"] == index or (f["entry"] is None and f["name"] == named)]


def file_pane(thread, info, text, close):
    """A file in the panel, shown by its kind. An HTML file runs in a frame of its own origin that can load nothing."""
    raw = f'{esc(thread["url"])}/file/{info["n"]}'
    if info["kind"] == artifacts.IMAGE:
        body = f'<a href="{raw}" target="_blank" rel="noopener"><img class="shot" src="{raw}" alt="{esc(info["name"])}"></a>'
    elif info["kind"] == artifacts.PDF:
        drawn = "".join(f'<img class="page" loading="lazy" src="{raw}/page/{n}" alt="{esc(info["name"])} {n}{tr("쪽")}">' for n in range(1, info.get("pages", 0) + 1))
        body = f'<iframe class="frame pdf" src="{raw}" title="{esc(info["name"])}"></iframe><div class="pdf-pages">{drawn}</div>'  # phones leave a PDF in a frame blank: they get the pages as images
        if not artifacts.MUTOOL:
            body += f'<p class="hint">{tr("이 서버에는 MuPDF(mutool)가 없어 쪽 이미지를 만들 수 없음. 화면에 보이지 않으면 내려받아서 열 것.")}</p>'
    elif info["kind"] == artifacts.HTML:
        body = f'<iframe class="frame" sandbox="allow-scripts" src="{raw}?frame=1" title="{esc(info["name"])}"></iframe>'
    elif info["kind"] == artifacts.MARKDOWN and text:
        body = f'<div class="md">{mdhtml.render(text[0])}</div>'
    elif info["kind"] == artifacts.TEXT and text:
        body = f'<pre class="plain">{esc(text[0])}</pre>'
    else:
        body = f'<p class="hint">{tr("이 종류는 미리 볼 수 없음. 내려받아서 열 것.")}</p>'
    cut = f'<p class="hint">{tr("앞부분만 표시함. 전체는 내려받기.")}</p>' if text and text[1] else ""
    return (
        f'<div class="pane">{GRIP()}<div class="ph"><div><b>{esc(info["name"])}</b> <span class="tm">{esc(tr(info["kind"]))} · {artifacts.size_label(info["size"])}</span></div>'
        f'<a class="btn" href="{raw}" target="_blank" rel="noopener" download="{esc(info["name"])}">{tr("내려받기")}</a><a class="x" href="{esc(close)}" title="{tr("닫기")}">×</a></div>'
        f'<div class="pb">{body}{cut}</div></div>'
    )


def files_pane(thread, files):
    """Every file the agents uploaded in the session."""
    return file_chips(thread, files) or f'<p class="hint">{tr("에이전트가 올린 산출물 없음")}</p>'


def options_pane(thread, view, models, efforts):
    """Per-session model and effort, and compacting an agent's session."""
    chosen = view.get("options", {})
    pick = lambda key, values: "".join(f"<option{' selected' if v == chosen.get(key) else ''}>{esc(v)}</option>" for v in values)
    custom = [chosen["model"]] if chosen.get("model") and chosen["model"] not in models else []
    out = (
        f'<h2>{tr("모델과 추론 강도")}</h2><form class="line" method="post" action="{esc(thread["url"])}/set">'
        f'<label>{tr("모델")} <select name="model"><option value="">{tr("기본")}</option>{pick("model", [*custom, *models])}</select></label>'
        f'<label>{tr("추론 강도")} <select name="effort"><option value="">{tr("기본")}</option>{pick("effort", efforts)}</select></label><button class="btn">{tr("적용")}</button></form>'
        f'<p class="hint">{tr("이 세션의 다음 턴부터 적용.")}</p>'
    )
    if view.get("sessions"):
        names = "".join(f"<option>{esc(name)}</option>" for name in view["sessions"])
        out += f'<h2>{tr("세션 압축")}</h2><form class="line" method="post" action="{esc(thread["url"])}/compact"><select name="agent">{names}</select><button class="btn">{tr("압축")}</button></form>'
    return out


def manage_pane(thread, topics=()):
    """Title, topic and archiving of a session."""
    kept = thread["archived"]
    others = "".join(f'<option value="{esc(t)}">{esc(label(t))}</option>' for t in topics if t != thread["channel"])
    move = (
        f'<h2>{tr("주제")}</h2><form class="line" method="post" action="{esc(thread["url"])}/move"><select name="topic">{others}</select><button class="btn">{tr("이 주제로 옮기기")}</button></form>'
        f'<p class="hint">{tr("작업 폴더가 다른 주제로 옮기면 에이전트 세션을 새로 시작함.")}</p>' if others else ""
    )
    return move + (
        f'<h2>{tr("제목")}</h2><form class="line" method="post" action="{esc(thread["url"])}/rename">'
        f'<input name="title" size="50" maxlength="80" value="{esc(thread["title"])}"><button class="btn">{tr("바꾸기")}</button></form>'
        f'<p class="hint">{tr("비우면 첫 메시지의 첫 줄로 돌아감.")}</p>'
        f'<h2>{tr("보관")}</h2><form class="line" method="post" action="{esc(thread["url"])}/archive">'
        f'<input type="hidden" name="keep" value="{"" if kept else "1"}"><button class="btn">{tr("보관 해제") if kept else tr("세션 보관")}</button></form>'
        f'<p class="hint">{tr("보관한 세션은 목록과 입력 대기에서 빠지고, 검색과")} "{tr("보관된 세션")}"{tr("에서 찾을 수 있음. 기록은 그대로 남음.")}</p>'
    )


def session_head(thread, view, tab):
    url, need = thread["url"], thread["status"] == WAITING
    tabs = [("talk", tr("대화"), url), ("flow", tr("흐름"), url + "?tab=flow"), ("files", f"{tr('산출물')} {len(view.get('files', []))}", url + "?tab=files"), ("set", tr("설정"), url + "?tab=set")]
    people = list(dict.fromkeys(base(e["speaker"]) for e in thread["entries"] if e["speaker"] not in (USER, "봇")))
    links = "".join(f'<a class="tab{" on" if key == tab else ""}" href="{esc(link)}">{esc(name)}</a>' for key, name, link in tabs)
    on = thread["starred"]
    pill = (
        f'<form class="starform" method="post" action="{esc(url)}/star"><input type="hidden" name="on" value="{"" if on else "1"}">'
        f'<button class="starbtn{" on" if on else ""}" title="{tr("즐겨찾기 해제") if on else tr("즐겨찾기")}">{"★" if on else "☆"}</button></form>'
        f'<span id="pill" class="pill{" need" if need else ""}">{esc(status_label(thread))}</span>'
    )
    return head(f"# {esc(label(thread['channel']))}" + (" · " + tr("Slack에서 가져옴") if view.get("imported") else ""), thread["title"], f'{links}<span class="right"><span class="stack">{"".join(avatar(p) for p in people)}</span></span>', pill)


def render_session(thread, threads, topics, view=None, tab="talk", models=(), efforts=(), answer=None, opened=None, shown=None, text=None):
    """answer: key of the waiting item the input box is about to answer. opened: index of the message in the panel.

    shown: the file in the panel instead (from web_engine.view), text: (its text, whether it was cut) for kinds read as text.
    """
    view, url = view or {}, thread["url"]
    opened = opened if opened is not None and 0 <= opened < len(thread["entries"]) and tab in ("talk", "flow") else None
    if tab == "flow":
        body = f'<div class="scroll flow" id="flow"><div class="flow-wide">{flow_svg(thread, opened)}</div>{flow_list(thread, opened)}</div>'
    elif tab == "files":
        body = f'<div class="scroll pad">{files_pane(thread, view.get("files", []))}</div>'
    elif tab == "set":
        body = f'<div class="scroll pad">{manage_pane(thread, topics)}{options_pane(thread, view, models, efforts) if thread["web"] else ""}</div>'
    else:
        body = f'<div class="msgs" id="thread" data-open="{"" if opened is None else opened}">{talk(thread, view, opened)}</div>'
        body += f'<div id="working">{working(thread, view)}</div><div id="dock">{dock(thread)}</div>'
        if thread["web"]:
            answering = next((item for item in thread["pending"] if item.get("key") and item["key"] == answer), None)
            body += f'<span id="say"></span>{composer(url + "/say", tr("답하거나 이어서 지시"), answering=answering)}'
        else:
            body += f'<p class="hint readonly">{tr("아직 Slack 쪽에 있는 세션이라 여기서는 읽기만 됨.")} <a class="link" href="/import">{tr("Slack에서 가져오기")}</a>{tr("를 하면 여기서 이어 쓸 수 있음.")}</p>'
    columns = [side(threads, topics, thread["channel"], thread["id"]), f'<div class="main">{session_head(thread, view, tab)}{body}</div>']
    if shown and tab == "talk":
        columns.append(file_pane(thread, shown, text, url))
    elif opened is not None:
        columns.append(pane(thread, opened, url + ("?tab=flow" if tab == "flow" else "")))
    elif view.get("btw") and tab == "talk":
        columns.append(btw_pane(url, view["btw"]))
    return page(tab_title(thread), "pane" if len(columns) == 3 else "main", columns)
