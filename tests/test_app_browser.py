"""Exercise app.js in a real browser: a made-up session page, every request answered here, nothing else running.

Run: python tests/test_app_browser.py   (needs the playwright package and its chromium; skipped without them)
"""

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC))
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("SKIP: playwright is not installed")
    sys.exit(0)

import os  # noqa: E402
import tempfile  # noqa: E402

os.environ.setdefault("AGENT_DASHBOARD_HOME", tempfile.mkdtemp(prefix="agent-dashboard-browser-"))
Path(os.environ["AGENT_DASHBOARD_HOME"], "settings.json").write_text('{"language": "ko", "setup_done": true}')  # the checks read Korean words
from agent_dashboard import board  # noqa: E402
from agent_dashboard import pages  # noqa: E402
from agent_dashboard import push  # noqa: E402
from agent_dashboard import setup_pages  # noqa: E402
from agent_dashboard.i18n import js_words  # noqa: E402
from agent_dashboard.styles import CSS  # noqa: E402

pages.SLACK_IMPORT = True  # an install where the Slack front ran: the sidebar offers the import

PATH = "/t/general/2026-11-29_1.1"
failed = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failed.append(name)


def session(lines, side=None):
    """A session page shaped like the one pages.py serves: the talk, the dock and the input box."""
    msgs = "".join(f'<div data-k="{i}" data-h="h{i}"><div class="msg"><p>{text}</p></div></div>' for i, text in enumerate(lines))
    side = side or (
        '<div class="side"><div class="ws"><a class="new" href="/?topic=general#say">새 세션</a></div><a class="it foot" href="/skills"><span class="nm">스킬</span></a>'
        '<a class="it foot2" href="/import"><span class="nm">Slack에서 가져오기</span></a>'
        '<button class="it foot2" id="push" type="button" hidden>알림 켜기</button></div>'
    )
    return (
        f'<!doctype html><html data-t="{pages.esc(js_words())}"><head><meta charset="utf-8"><style>{CSS}</style></head><body class="page-thread"><div class="app">{side}'
        f'<div class="main"><div class="scroll" style="display:flex;flex-direction:column">'
        f'<div class="msgs" id="thread" data-open="" style="overflow-y:auto;flex:1">{msgs}</div><div id="working"></div><div id="dock"></div>'
        f'<form class="composer" method="post" action="{PATH}/say"><div class="atts"></div><div class="menu" hidden></div><input type="file" name="files" hidden>'
        f'<textarea name="text"></textarea><button class="btn txt mic" type="button" hidden>🎤</button><button class="send">↑</button><button class="stop" formaction="{PATH}/stop" formnovalidate>■</button></form></div></div></div><script src="/app.js"></script></body></html>'
    )


def real_dock_page():
    item = {"key": "3:0", "kind": pages.QUESTION, "speaker": "개발자", "question": "웹 서버 재시작을 어떻게 할까요? 진행 중인 작업이 끊길 수 있음",
            "options": ["1분 뒤 재시작 예약(진행 중인 웹 작업은 끊김)", "직접 터미널에서 재시작"]}
    thread = {"url": PATH, "web": True, "id": "x", "pending": [item]}
    return (
        f'<!doctype html><html data-t="{pages.esc(js_words())}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>{CSS}</style></head>'
        f'<body class="page-main"><div class="app"><div class="main"><div class="scroll"><div class="msgs" id="thread" data-open=""></div><div id="working"></div>'
        f'<div id="dock">{pages.dock(thread)}</div>{pages.composer(PATH + "/say", "답하거나 이어서 지시")}</div></div></div><script src="/app.js"></script></body></html>'
    )


def work_html(lines):
    """The agents at work above the input box, as pages.working draws them: one agent writing lines of text."""
    thread = {"url": PATH, "web": True, "id": "x", "running": {"개발자": [{"type": "tool", "name": "Bash", "input": "ls -la", "result": "결과"}]}}
    view = {"live": {"개발자": "\n\n".join(f"줄 {i} " + "가" * 30 for i in range(lines)), "연구원": "조사 중"}, "status": {"개발자": "작성 중..."}, "since": {"개발자": time.time() - 83, "연구원": time.time() - 5}, "files": []}
    return pages.working(thread, view)


def phone_page(kind):
    """A whole page as pages.py makes it: the sidebar (home) or a session's talk with its head and input box (main)."""
    talk = "".join(f'<div class="msg"><span class="av">기</span><div><div class="l1"><span class="nm">기획자</span></div><div class="body">메시지 {i} {"긴 줄 " * 30}</div></div></div>' for i in range(30))
    tabs = '<a class="tab on" href="#">대화</a><a class="tab" href="#">흐름</a>'
    pill = '<form class="starform"><button class="starbtn">☆</button></form><span id="pill" class="pill">완료</span>'
    main = f'<div class="main">{pages.head("# general", "세션 제목", tabs, pill)}<div class="msgs" id="thread" data-open="">{talk}</div><div id="working"></div><div id="dock"></div>{pages.composer(PATH + "/say", "답하거나 이어서 지시")}</div>'
    return pages.page("t", kind, [pages.side([], ["general", "research"]), main])


def file_page(shown, kind="텍스트"):
    """A session's talk with a file under a message in the middle, and the file in the panel when shown, as pages.py makes them."""
    thread = {"url": "/phone-file"}
    info = {"n": 0, "name": "notes.pdf" if kind == "PDF" else "notes.txt", "kind": kind, "size": 2048, "pages": 3}
    talk = "".join(f'<div class="msg"><span class="av">기</span><div><div class="body">메시지 {i} {"긴 줄 " * 30}</div>{pages.file_chips(thread, [info]) if i == 15 else ""}</div></div>' for i in range(30))
    main = f'<div class="main">{pages.head("# general", "세션 제목", "", "")}<div class="msgs" id="thread" data-open="">{talk}</div><div id="working"></div><div id="dock"></div>{pages.composer("/phone-file/say", "답하거나 이어서 지시")}</div>'
    columns = [pages.side([], ["general"]), main] + ([pages.file_pane(thread, info, ("파일 내용", False), "/phone-file")] if shown else [])
    return pages.page("t", "pane" if shown else "main", columns)


def side_threads(extra=()):
    """Sessions of two topics for the real sidebar: the one at /side is open, the other topic's one leads to the list page."""
    row = lambda tid, topic, url, title: {"id": tid, "channel": topic, "url": url, "title": title, "status": "완료", "pending": [], "starred": False, "archived": False, "unread": False}
    return [row("s1", "general", "/side", "지금 보는 세션"), row("s2", "general", "/side-x", "같은 주제 다른 세션"), row("r1", "research", "/side-list", "다른 주제 세션"), *extra]


def side_page(list_page=False):
    """A page with the sidebar as pages.py makes it, the general topic chosen and its first session open."""
    html = session(Handler.lines, Handler.side or pages.side(side_threads(), ["general", "research"], "general", "s1"))
    html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="viewport" content="width=device-width">', 1)  # a phone lays it out at its own width
    return html.replace('id="thread"', 'id="list"') if list_page else html


def btw_page():
    """A session's talk with the /btw side panel beside it when side questions are open, as pages.py makes them."""
    talk = "".join(f'<div data-k="{i}" data-h="h{i}"><div class="msg"><div class="body">메시지 {i}</div></div></div>' for i in range(5))
    main = f'<div class="main">{pages.head("# general", "세션 제목", "", "")}<div class="msgs" id="thread" data-open="">{talk}</div><div id="working"></div><div id="dock"></div>{pages.composer("/btw-page/say", "답하거나 이어서 지시")}</div>'
    columns = [pages.side([], ["general"]), main] + ([pages.btw_pane("/btw-page", Handler.btw)] if Handler.btw else [])
    return pages.page("t", "pane" if len(columns) == 3 else "main", columns)


def lead_thread(entries):
    return {
        "id": "lead1", "channel": "general", "url": "/lead-live", "title": "기획자 라이브", "status": "진행 중",
        "web": True, "archived": False, "starred": False, "pending": [], "dismissed": [], "steps": {}, "running": {},
        "entries": entries,
    }


def lead_live_data(entries, view):
    thread = lead_thread(entries)
    items = [[key, pages.part_hash(key, part), part] for key, part in pages.talk_items(thread, view)]
    return {"items": items, "dock": pages.dock(thread), "working": pages.working(thread, view), "status": pages.status_label(thread), "title": pages.tab_title(thread), "heading": thread["title"], "need": False, "btw": "", "side": "", "js": pages.JS_VERSION}


class Handler(BaseHTTPRequestHandler):
    """Answers the page's requests: the session, the form that adds a line, and a live channel that is never ready."""
    lines = []
    version = ""  # what the live channel answers; "" while it has nothing new
    page_reads = 0  # page images of a PDF asked for
    push_key = ""  # the server's push key; "" as on an address without push
    posted = []  # the paths the forms were sent to
    bodies = []  # what was sent with them, as the browser encoded it
    got = []  # the paths of the pages asked for
    side = ""  # the sidebar the /side pages and the live channel give; "" for the default one
    work_lines, work_v = 80, ""  # the lines the agent of /work-page has written, and the version its live channel gives ("" for none)
    lead_entries, lead_view, lead_v = [], {}, ""  # /lead-live: entries, view dict, and live version ("" for none)
    btw, btw_v, stale_served = [], "", 0  # the side questions of /btw-page and the version its live channel gives ("" for none)

    def log_message(self, *args):
        pass

    def answer(self, code, body=b"", kind="text/html; charset=utf-8", **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        Handler.got.append(path)
        if path == "/app.js":
            return self.answer(200, (SRC / "agent_dashboard" / "app.js").read_bytes(), "text/javascript")
        if path == PATH:
            return self.answer(200, session(Handler.lines).encode())
        if path == "/":  # a topic: its new-session box
            return self.answer(200, session([]).replace(f'action="{PATH}/say"', 'action="/new"').replace('id="thread"', 'id="list"').encode())
        if path == "/real":  # the sidebar exactly as pages.py makes it
            return self.answer(200, session(Handler.lines, pages.side([], ["general"])).replace(f"{PATH}/", "/real/").encode())
        if path in ("/first-setup", "/first-login"):  # the pages without a sidebar, exactly as web.py serves them
            made = setup_pages.render({"path": None, "version": None, "logged_in": None, "why": None}, True) if path == "/first-setup" else pages.render_login("/")
            return self.answer(200, made.encode())
        if path in ("/settings", "/roles"):  # exactly as web.py serves them
            real = pages.side([], ["general"])
            made = setup_pages.render({"path": None, "version": None, "logged_in": None, "why": None}, False, side=real) if path == "/settings" else setup_pages.render_roles(side=real)
            return self.answer(200, made.encode())
        if path in ("/skills", "/import"):
            return self.answer(200, f'<!doctype html><html><body><div class="app"><div class="main"><h1>{path}</h1></div></div></body></html>'.encode())
        if path == "/tools":
            return self.answer(200, tools_page().encode())
        if path == "/tools-phone":  # laid out at a phone's own width, the talk in view as on a session page
            return self.answer(200, tools_page().replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="viewport" content="width=device-width">', 1).replace('class="page-thread"', 'class="page-main"').encode())
        if path == "/tools-ro":  # the same talk in a session of Slack's: read here only
            return self.answer(200, tools_page(web=False).encode())
        if path == "/ctx":
            return self.answer(200, ctx_page().encode())
        if path in ("/tools/raw", "/tools-phone/raw") and "m=1" in self.path:  # the menu asks the page's own address: /tools stands for a session here
            return self.answer(200, RAW.encode(), "text/plain; charset=utf-8")
        if path in ("/c/general", "/branched", "/ctx-a"):
            return self.answer(200, session([]).encode())
        if path == "/mobile":  # the dock and the input box exactly as pages.py makes them, a question with long choices waiting
            return self.answer(200, real_dock_page().encode())
        if path == "/work-page":  # a session page laid out as pages.py makes it, an agent writing above the input box
            return self.answer(200, phone_page("main").replace('<div id="working"></div>', f'<div id="working">{work_html(Handler.work_lines)}</div>', 1).encode())
        if path in ("/phone-main", "/phone-home", "/phone-inbox"):
            return self.answer(200, phone_page(path[7:]).encode())
        if path.startswith("/phone-file/file/0/page/"):  # a PDF page drawn as an image
            Handler.page_reads += 1
            return self.answer(200, push.icon(192), "image/png")
        if path == "/phone-file":  # ?f=0: the file in the panel
            return self.answer(200, file_page("f=0" in self.path, "PDF" if "pdf=1" in self.path else "텍스트").encode())
        if path == "/phone-list":  # a list page: no live channel, looked at again every 2s
            return self.answer(200, phone_page("main").replace('id="thread"', 'id="list"').encode())
        if path == "/answer":  # the input box opened to answer one question
            return self.answer(200, real_dock_page().replace(pages.composer(PATH + "/say", "답하거나 이어서 지시"), pages.composer(PATH + "/say", "답하거나 이어서 지시", answering={"key": "3:0", "question": "재시작할까요?"})).encode())
        if path in ("/side", "/side-list"):
            return self.answer(200, side_page(path == "/side-list").encode())
        if path == "/badge":  # a sidebar with three sessions waiting for the user
            return self.answer(200, session(Handler.lines, '<div class="side" data-unread="5" data-badge="3"></div>').encode())
        if path == "/badge-dot":  # a sidebar where all work is done and a reply is not yet seen
            return self.answer(200, session(Handler.lines, '<div class="side" data-unread="2" data-badge="dot"></div>').encode())
        if path == "/badge-running":  # a sidebar with replies not yet seen while an agent still runs
            return self.answer(200, session(Handler.lines, '<div class="side" data-unread="2" data-badge="0"></div>').encode())
        if path == "/stale-page":  # a tab that still runs the app.js of before a restart: the first look serves an old version
            Handler.stale_served += 1
            page = btw_page()
            return self.answer(200, (page.replace(f'data-v="{pages.JS_VERSION}"', 'data-v="old"') if Handler.stale_served == 1 else page).encode())
        if path == "/stale-page/live":
            data = {"v": "s1", "items": [[str(i), f"h{i}", None] for i in range(5)], "dock": "", "working": "", "status": "", "need": False, "side": "", "title": "", "btw": "", "js": pages.JS_VERSION}
            return self.answer(200, json.dumps(data).encode(), "application/json")
        if path == "/btw-page":
            return self.answer(200, btw_page().encode())
        if path == "/btw-page/live" and Handler.btw_v and f"v={Handler.btw_v}&" not in self.path:
            data = {"v": Handler.btw_v, "items": [[str(i), f"h{i}", None] for i in range(5)], "dock": "", "working": "", "status": "", "need": False, "side": "", "title": "", "btw": pages.btw_items(Handler.btw)}
            return self.answer(200, json.dumps(data).encode(), "application/json")
        if path == "/push/key":
            return self.answer(200, json.dumps({"key": Handler.push_key} if Handler.push_key else {}).encode(), "application/json")
        if path == "/sw.js":
            return self.answer(200, b"", "text/javascript")
        if path == "/work-page/live" and Handler.work_v and f"v={Handler.work_v}&" not in self.path:
            items = [[str(i), f"h{i}", f'<div class="msg"><p>메시지 {i}</p></div>'] for i in range(30)]
            data = {"v": Handler.work_v, "items": items, "dock": "", "working": work_html(Handler.work_lines), "status": "", "need": False, "side": "", "title": "", "btw": "", "js": pages.JS_VERSION, "now": time.time()}
            return self.answer(200, json.dumps(data).encode(), "application/json")
        if path == "/lead-live":
            return self.answer(200, pages.render_session(lead_thread(Handler.lead_entries), [], ["general"], Handler.lead_view).encode())
        if path == "/lead-live/live" and Handler.lead_v and f"v={Handler.lead_v}&" not in self.path:
            data = {"v": Handler.lead_v, **lead_live_data(Handler.lead_entries, Handler.lead_view)}
            return self.answer(200, json.dumps(data).encode(), "application/json")
        if path.endswith("/live") and Handler.version and f"v={Handler.version}&" not in self.path:
            items = [[str(i), f"h{i}", f'<div class="msg"><p>{text}</p></div>'] for i, text in enumerate(Handler.lines)]
            data = {"v": Handler.version, "items": items, "dock": "", "working": "", "status": "", "need": False, "side": Handler.side, "title": ""}
            return self.answer(200, json.dumps(data).encode(), "application/json")
        self.answer(503 if path.endswith("/live") else 404)  # the live channel retries after a second

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Handler.posted.append(self.path)
        Handler.bodies.append(body.decode())
        if self.path.startswith("/ctx-"):  # a session's actions answer as web.py does: back to the session, whose page marks it seen
            return self.answer(303, Location=self.path.rsplit("/", 1)[0])
        if self.path.startswith("/c/general/"):
            return self.answer(303, Location="/ctx")
        if self.path == "/tools/branch":
            return self.answer(303, Location="/branched")
        if self.path == "/btw-page/say":  # as web.engine.submit: the side question opens the panel at once, unanswered
            question = re.search(rb"/btw ([^\r\n]*)", body)
            if question:
                Handler.btw.append({"time": "10:00", "started": time.time(), "agent": "기획자", "question": question.group(1).decode(), "answer": None})
            return self.answer(303, Location="/btw-page")
        if self.path == "/btw-page/btw-close":
            Handler.btw = []
            return self.answer(303, Location="/btw-page")
        if self.path == PATH + "/stop":
            return self.answer(303, Location=PATH)
        if self.path == "/phone-file/stop":
            return self.answer(303, Location="/phone-file")  # as web.py answers: back to the session, without the panel
        if self.path == "/phone-file/say":
            return self.answer(303, Location="/phone-file")  # as web.py answers: back to the session, without the panel
        if self.path == PATH + "/edit":
            return self.answer(303, Location="/tools")
        if self.path == PATH + "/say":
            Handler.lines.append("내가 보낸 메시지")
            return self.answer(303, Location=PATH)  # as web.py answers: back to the session
        self.answer(404)


RAW = "설명\n\n```\nprint('a < b')\n  들여쓴 줄\n```"


def tools_page(web=True, side=None):
    """A session's talk as pages.py draws it: an agent's reply with a code block, and a message of mine that can be edited."""
    thread = {"url": PATH, "web": web, "steps": {}, "pending": [], "dismissed": []}
    mine = {"speaker": "사용자", "text": "원래 지시\n둘째 줄", "summary": "원래 지시", "targets": [], "kind": "지시", "time": "2026-11-29 10:00"}
    reply = {"speaker": "기획자", "text": RAW, "summary": "설명", "targets": [], "kind": "최종 응답", "time": "2026-11-29 10:01"}
    thread["entries"] = [mine, reply]
    talk = "".join(f'<div data-k="m{i}" data-h="h{i}">{pages.message(i, e, thread, full=i == 1)}</div>' for i, e in enumerate(thread["entries"]))
    return session([], side).replace('<div class="msgs" id="thread" data-open="" style="overflow-y:auto;flex:1"></div>', f'<div class="msgs" id="thread" data-open="" style="overflow-y:auto;flex:1">{talk}</div>')


def ctx_threads():
    """Sessions of the sidebar in every state the menu tells apart: plain, working, Slack's (read-only, a favourite)."""
    row = lambda tid, url, title, status="완료", web=True, starred=False: {"id": tid, "channel": "general", "url": url, "title": title, "status": status, "pending": [],
                                                                           "starred": starred, "archived": False, "unread": False, "web": web}
    return [row("a", "/ctx-a", "보통 세션"), row("b", "/ctx-b", "일하는 세션", "진행 중"), row("c", "/ctx-c", "슬랙 세션", web=False, starred=True)]


def ctx_page():
    """The talk of tools_page beside the real sidebar with the sessions of ctx_threads."""
    return tools_page(side=pages.side(ctx_threads(), ["general", "research"], "general", None))


def labels(page):
    return page.locator(".ctx").last.locator("[role=menuitem]").all_inner_texts()


def right_click(page, locator, **kw):
    box = locator.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + box["height"] / 2)
    page.mouse.click(box["x"] + 20, box["y"] + box["height"] / 2, button="right", **kw)
    page.wait_for_timeout(100)


def pick(page, label):
    Handler.posted, Handler.bodies, Handler.got = [], [], []
    page.locator(".ctx [role=menuitem]", has_text=label).first.click()
    page.wait_for_timeout(400)


def prevented(page, selector, **kw):
    """Whether app.js takes a right-click on the element: True when the browser's own menu is held back."""
    return page.evaluate("([s, kw]) => { const el = document.querySelector(s); const ev = new MouseEvent('contextmenu', {bubbles: true, cancelable: true, button: 2, ...kw});"
                         " el.dispatchEvent(ev); return ev.defaultPrevented; }", [selector, kw])


def text_selected(page):
    return bool(page.evaluate("String(getSelection()).trim()"))


def message_menu(browser, origin):
    """A message's right-click menu holds what its icons did: the original and steps, copying it, a branch, editing a message of mine."""
    context = browser.new_context(viewport={"width": 1200, "height": 700})
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page = context.new_page()
    page.goto(origin + "/tools")
    mine, reply = page.locator("#thread .msg").nth(0), page.locator("#thread .msg").nth(1)
    check("a message shows no raw-text link and no branch or edit icon", page.locator("#thread a.raw, #thread .tools, #thread button.branch, #thread button.edit, #thread .msg .foot").count() == 0)
    copy = page.locator("pre.code").locator("xpath=..").locator("button.copy")
    copy.click()
    page.wait_for_timeout(200)
    check("the copy icon of a code block still puts its text on the clipboard", page.evaluate("navigator.clipboard.readText()") == "print('a < b')\n  들여쓴 줄")
    right_click(page, mine.locator(".body"))
    check("right-clicking a message of mine offers the original, copying it, a branch and editing", labels(page) == ["원문과 과정 보기", "원문 복사", "여기서 분기", "수정"])
    page.keyboard.press("Escape")
    check("Escape closes the menu", page.locator(".ctx").count() == 0)
    right_click(page, reply.locator(".l1"))
    check("a reply's menu has no editing", labels(page) == ["원문과 과정 보기", "원문 복사", "여기서 분기"])
    pick(page, "원문 복사")
    check("copying the original puts the message as written on the clipboard, not its summary", page.evaluate("navigator.clipboard.readText()") == RAW)
    right_click(page, reply.locator(".l1"))
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    check("the arrow keys move along the menu", page.locator(".ctx [role=menuitem].on").inner_text() == "여기서 분기")
    page.keyboard.press("ArrowUp")
    page.evaluate("navigator.clipboard.writeText('')")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    check("Enter runs the item under the arrows", page.evaluate("navigator.clipboard.readText()") == RAW and page.locator(".ctx").count() == 0)
    right_click(page, reply.locator(".l1"))
    page.mouse.click(5, 690)
    check("a click outside closes the menu", page.locator(".ctx").count() == 0)
    right_click(page, mine.locator(".body"))
    pick(page, "수정")
    form = mine.locator("form.editform")
    check("Edit opens the message in place, holding the original", form.is_visible() and form.locator("textarea").input_value() == "원래 지시\n둘째 줄" and not mine.locator("> div > .body").is_visible())
    form.locator("button.cancel").click()
    check("cancel puts the message back as it was", not form.is_visible() and mine.locator(".body").is_visible())
    right_click(page, mine.locator(".body"))
    pick(page, "수정")
    form.locator("textarea").fill("고친 지시")
    Handler.posted = []
    form.locator("button.ok").click()
    page.wait_for_function("!document.querySelector('form.editform')?.dataset.busy")
    page.wait_for_timeout(300)
    check("sending the edit posts it to /edit", Handler.posted == [PATH + "/edit"])
    page.goto(origin + "/tools")
    right_click(page, page.locator("#thread .msg").nth(0).locator(".body"))
    pick(page, "여기서 분기")
    check("Branch here posts the message's index to /branch and opens what the server answers", Handler.posted == ["/tools/branch"] and Handler.bodies == ["index=0"] and page.url.endswith("/branched"))
    page.goto(origin + "/tools")
    right_click(page, page.locator("#thread .msg").nth(1).locator(".l1"))
    pick(page, "원문과 과정 보기")
    check("View original and steps opens the message in the panel, as the raw-text link did", page.url.endswith("/tools?m=1"))
    page.goto(origin + "/tools")
    right_click(page, page.locator("#thread .msg").nth(0).locator(".body"))
    page.evaluate("(m => m.outerHTML = m.outerHTML)(document.querySelector('#thread [data-k=m0]'))")  # a live update draws the message again
    pick(page, "수정")
    check("Edit opens the message drawn after the menu opened", page.locator("#thread form.editform").is_visible())
    page.goto(origin + "/tools-ro")
    right_click(page, page.locator("#thread .msg").nth(0).locator(".body"))
    check("a Slack session's message offers reading and copying only", labels(page) == ["원문과 과정 보기", "원문 복사"])
    page.keyboard.press("Escape")
    page.goto(origin + "/tools")
    check("Shift+right-click leaves the browser's own menu", not prevented(page, "#thread .msg .body", shiftKey=True) and page.locator(".ctx").count() == 0)
    check("a right-click on a code block leaves the browser's own menu", not prevented(page, "#thread pre.code"))
    check("a right-click on the input box leaves the browser's own menu", not prevented(page, "form.composer textarea"))
    check("a right-click on a message is taken by the menu", prevented(page, "#thread .msg .body"))
    page.keyboard.press("Escape")
    page.locator("form.composer textarea").focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Shift+Tab")
    check("Tab reaches the messages", page.evaluate("document.activeElement.matches('#thread .msg[data-i]')"))
    page.locator("#thread .msg").nth(0).focus()
    page.keyboard.press("Shift+F10")
    page.wait_for_timeout(100)
    check("Shift+F10 on a focused message opens its menu, by the message", labels(page) == ["원문과 과정 보기", "원문 복사", "여기서 분기", "수정"]
          and abs(page.locator(".ctx").bounding_box()["y"] - page.locator("#thread .msg").nth(0).bounding_box()["y"]) < 120)
    page.keyboard.press("Escape")
    page.locator("#thread .msg").nth(1).focus()
    page.keyboard.press("ContextMenu")
    page.wait_for_timeout(100)
    check("the menu key on a focused message opens its menu too", labels(page) == ["원문과 과정 보기", "원문 복사", "여기서 분기"])
    page.keyboard.press("Escape")
    body = page.locator("#thread .msg").nth(0).locator(".body")
    body.select_text()
    right_click(page, body)
    check("with text selected, a right-click leaves the browser's own menu", page.locator(".ctx").count() == 0)
    page.keyboard.press("Escape")
    page.close()
    context.close()


def side_menu(browser, origin):
    """The sidebar's right-click menus: a topic's, and a session's by its state."""
    context = browser.new_context(viewport={"width": 1200, "height": 700})
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page = context.new_page()
    page.goto(origin + "/ctx")
    topic = page.locator(".side .topic[data-topic=general]")
    right_click(page, topic)
    check("a topic's menu: new session, rename, topic settings", labels(page) == ["새 세션", "이름 바꾸기", "주제 설정"])
    page.once("dialog", lambda d: d.accept("새 이름"))
    pick(page, "이름 바꾸기")
    check("renaming a topic asks the name and posts it to the topic's rename", Handler.posted == ["/c/general/rename"] and Handler.bodies == ["label=%EC%83%88+%EC%9D%B4%EB%A6%84"])
    right_click(page, page.locator(".side .topic[data-topic=general]"))
    page.once("dialog", lambda d: d.dismiss())
    pick(page, "이름 바꾸기")
    check("cancelling the name posts nothing", Handler.posted == [])
    right_click(page, page.locator(".side .topic[data-topic=general]"))
    pick(page, "주제 설정")
    check("Topic settings opens the topic's settings page", page.url.endswith("/c/general"))
    page.goto(origin + "/ctx")
    right_click(page, page.locator(".side .topic[data-topic=research]"))
    pick(page, "새 세션")
    check("New session opens the topic with its input box", page.url.endswith("/?topic=research#say"))

    page.goto(origin + "/ctx")
    plain = page.locator('.side .sub[data-session="a"]')
    right_click(page, plain)
    check("a session's menu: new tab, copy link, favourite, rename, move, archive; no stop while it rests",
          labels(page) == ["새 탭에서 열기", "링크 복사", "즐겨찾기", "제목 바꾸기", "다른 주제로 옮기기", "보관"])
    pick(page, "링크 복사")
    check("Copy link puts the session's full address on the clipboard", page.evaluate("navigator.clipboard.readText()") == origin + "/ctx-a")
    right_click(page, plain)
    with context.expect_page() as opened:
        page.locator(".ctx [role=menuitem]", has_text="새 탭에서 열기").click()
    tab = opened.value
    tab.wait_for_load_state()
    check("Open in new tab opens the session in another tab", tab.url == origin + "/ctx-a")
    tab.close()
    right_click(page, plain)
    pick(page, "즐겨찾기")
    check("Favourite posts on=1 to the session's star", Handler.posted == ["/ctx-a/star"] and Handler.bodies == ["on=1"])
    check("a menu action does not follow the server to the session's page, so an unread session stays unread", "/ctx-a" not in Handler.got and "/ctx" in Handler.got)
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    page.locator(".ctx [role=menuitem]", has_text="다른 주제로 옮기기").hover()
    page.wait_for_timeout(100)
    check("Move opens the other topics as a submenu", page.locator(".ctx").count() == 2 and labels(page) == ["research"])
    pick(page, "research")
    check("choosing a topic posts it to the session's move", Handler.posted == ["/ctx-a/move"] and 'name="topic"\r\n\r\nresearch\r\n' in Handler.bodies[0])
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    for key in ("ArrowUp", "ArrowUp", "ArrowRight"):
        page.keyboard.press(key)
    check("the submenu opens with the right arrow too, its first topic marked", page.locator(".ctx").count() == 2 and page.locator(".ctx").last.locator(".on").inner_text() == "research")
    page.keyboard.press("ArrowLeft")
    check("the left arrow goes back to the menu", page.locator(".ctx").count() == 1)
    page.keyboard.press("Escape")
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    page.once("dialog", lambda d: d.accept("새 제목"))
    pick(page, "제목 바꾸기")
    check("Rename asks the title, filled with the present one, and posts it", Handler.posted == ["/ctx-a/rename"] and Handler.bodies == ["title=%EC%83%88+%EC%A0%9C%EB%AA%A9"])
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    pick(page, "보관")
    check("Archive posts keep=1 to the session's archive", Handler.posted == ["/ctx-a/archive"] and Handler.bodies == ["keep=1"])

    right_click(page, page.locator('.side .sub[data-session="b"]'))
    move = page.locator(".ctx [role=menuitem]", has_text="다른 주제로 옮기기")
    check("a working session's menu ends with Stop, and Move is shown disabled", labels(page)[-1] == "작업 중단" and move.get_attribute("aria-disabled") == "true")
    move.hover()
    page.wait_for_timeout(100)
    check("a disabled Move opens no submenu", page.locator(".ctx").count() == 1)
    pick(page, "작업 중단")
    check("Stop posts to the session's stop", Handler.posted == ["/ctx-b/stop"])
    right_click(page, page.locator('.side .fav[data-session="c"]'))
    check("a Slack session (read-only) offers new tab, copy link, favourite, rename and archive only", labels(page) == ["새 탭에서 열기", "링크 복사", "즐겨찾기 해제", "제목 바꾸기", "보관"])
    pick(page, "링크 복사")
    check("Copy link works for a Slack session too", page.evaluate("navigator.clipboard.readText()") == origin + "/ctx-c")
    page.keyboard.press("Escape")

    right_click(page, page.locator('.side .sub[data-session="a"]'))
    page.evaluate("document.querySelector('.side').outerHTML = document.querySelector('.side').outerHTML")  # a live update draws the sidebar again
    pick(page, "즐겨찾기")
    check("the open menu still works after the sidebar was drawn again", Handler.posted == ["/ctx-a/star"])
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    check("the sidebar drawn again still opens the menu", labels(page)[0] == "새 탭에서 열기")
    page.keyboard.press("Escape")
    page.locator("#thread .msg").nth(1).locator(".body").select_text()
    right_click(page, page.locator('.side .sub[data-session="a"]'))
    check("text selected in the talk leaves a session's menu as it is, the selection kept", labels(page)[:1] == ["새 탭에서 열기"] and text_selected(page))
    page.close()
    context.close()


def touch(page, selector, kind, dx=0):
    page.evaluate("""([s, kind, dx]) => { const el = document.querySelector(s), r = el.getBoundingClientRect();
      const t = new Touch({identifier: 1, target: el, clientX: r.left + 30 + dx, clientY: r.top + 10});
      el.dispatchEvent(new TouchEvent(kind, {bubbles: true, cancelable: true, touches: kind === 'touchend' ? [] : [t], changedTouches: [t]})); }""", [selector, kind, dx])


def phone_press(browser, origin):
    """A phone has no right-click: a long press on a message opens its menu; a short tap or a swipe does not."""
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    page = context.new_page()
    page.goto(origin + "/tools-phone")
    msg = "#thread .msg .body"
    touch(page, msg, "touchstart")
    page.wait_for_timeout(150)
    touch(page, msg, "touchend")
    page.wait_for_timeout(700)
    check("a short tap on a message opens no menu", page.locator(".ctx").count() == 0)
    touch(page, msg, "touchstart")
    touch(page, msg, "touchmove", 40)
    page.wait_for_timeout(700)
    touch(page, msg, "touchend")
    check("a swipe over a message opens no menu", page.locator(".ctx").count() == 0)
    touch(page, msg, "touchstart")
    page.wait_for_timeout(700)
    check("a long press on a message opens its menu", labels(page) == ["원문과 과정 보기", "원문 복사", "여기서 분기", "수정"])
    touch(page, msg, "touchend")
    check("lifting the finger leaves the menu open", page.locator(".ctx").count() == 1)
    rows = page.locator(".ctx [role=menuitem]")
    check("on a phone each item is a 44px target, the menu on screen",
          all(rows.nth(i).bounding_box()["height"] >= 43.9 for i in range(rows.count())) and page.locator(".ctx").bounding_box()["x"] + page.locator(".ctx").bounding_box()["width"] <= 390)
    pick(page, "수정")
    check("the long-press menu edits a message of mine", page.locator("#thread form.editform").first.is_visible())
    page.close()
    context.close()


def at_bottom(page):
    return page.evaluate("(() => { const b = document.getElementById('thread'); return b.scrollHeight - b.scrollTop - b.clientHeight < 2; })()")


def scroll_on_send(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines = [f"메시지 {i} " + "긴 줄 " * 40 for i in range(40)]
    page.goto(origin + PATH)
    page.wait_for_function("document.getElementById('thread').scrollHeight > document.getElementById('thread').clientHeight")
    check("a long talk opens at its bottom", at_bottom(page))
    page.fill("textarea", "새 지시")
    page.click("button.send")
    page.wait_for_function("document.body.innerText.includes('내가 보낸 메시지')")
    check("after sending from the bottom, the talk is at the bottom and my message is in view", at_bottom(page))
    page.evaluate("document.getElementById('thread').scrollTop = 0")
    page.fill("textarea", "또 지시")
    page.click("button.send")
    page.wait_for_function("document.querySelectorAll('#thread > div').length === 42")
    check("after sending while scrolled up, the talk is at the bottom too", at_bottom(page))
    page.close()


def scroll_on_receive(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.version = [f"메시지 {i} " + "긴 줄 " * 40 for i in range(40)], ""
    page.goto(origin + PATH)
    page.evaluate("document.getElementById('thread').scrollTop = 0")
    Handler.lines.append("남의 메시지")
    Handler.version = "2"
    page.wait_for_function("document.querySelectorAll('#thread > div').length === 41")
    check("another's message while I read further up leaves the talk where I am", page.evaluate("document.getElementById('thread').scrollTop") == 0)
    page.evaluate("const b = document.getElementById('thread'); b.scrollTop = b.scrollHeight")
    Handler.lines.append("남의 메시지 둘")
    Handler.version = "3"
    page.wait_for_function("document.querySelectorAll('#thread > div').length === 42")
    check("another's message while I am at the bottom is followed", at_bottom(page))
    Handler.version = ""
    page.close()


def new_session_focus(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines = ["메시지"]
    page.goto(origin + PATH)
    page.click("a.new")
    page.wait_for_function("document.querySelector('form.composer')?.getAttribute('action') === '/new'")
    check("the new-session button lands with the cursor in the input box", page.evaluate("document.activeElement === document.querySelector('form.composer textarea')"))
    page.close()


def working_box(browser, origin):
    """The agents at work sit above the input box in a block of their own height that follows their text."""
    rect = lambda page, sel: page.evaluate(f"(() => {{ const r = document.querySelector('{sel}').getBoundingClientRect(); return {{t: r.top, b: r.bottom, h: r.height}}; }})()")
    for size, label in (({"width": 1200, "height": 700}, "desktop"), ({"width": 412, "height": 800}, "412px")):
        page = browser.new_page(viewport=size)
        Handler.work_lines, Handler.work_v = 80, ""
        page.goto(origin + "/work-page")
        page.wait_for_selector("#working .agents")
        agents, area = rect(page, "#working .agents"), rect(page, ".composer textarea")
        check(f"{label}: the agents at work keep to a block of their own height, the input box below it in view", agents["h"] <= size["height"] * 0.45 and agents["b"] <= area["t"] + 1 and 0 <= area["t"] and area["b"] <= size["height"])
        Handler.work_lines, Handler.work_v = 120, f"w-{label}"
        page.wait_for_function("document.querySelector('#working .agents')?.textContent.includes('줄 119')")
        check(f"{label}: before any summary only the latest 3 lines show, the older ones gone", page.evaluate("(() => { const s = document.querySelector('#working .agent .body.sum'); return s.textContent.split('\\n').length === 3 && s.textContent.includes('줄 119') && !s.textContent.includes('줄 116'); })()"))
        page.evaluate("document.querySelector('#working .agent .body.sum > div').textContent = '가'.repeat(3000) + '끝'")  # one paragraph with no line break
        check(f"{label}: a long paragraph is clipped to 3 screen lines, its end in view", page.evaluate("""(() => {
            const b = document.querySelector('#working .agent .body.sum'), t = b.firstElementChild.firstChild, r = document.createRange();
            r.setStart(t, t.length - 1); r.setEnd(t, t.length);
            const end = r.getBoundingClientRect(), box = b.getBoundingClientRect();
            return box.height <= 3 * parseFloat(getComputedStyle(b).lineHeight) + 1 && end.height > 0 && end.top >= box.top - 1 && end.bottom <= box.bottom + 1;
        })()"""))
        agents, area = rect(page, "#working .agents"), rect(page, ".composer textarea")
        check(f"{label}: those lines leave the input box uncovered", agents["b"] <= area["t"] + 1 and area["b"] <= size["height"])
        page.click("#working .agent details.step summary")
        Handler.work_lines, Handler.work_v = 125, f"w1-{label}"
        page.wait_for_function("document.querySelector('#working .agents')?.textContent.includes('줄 124')")
        check(f"{label}: a step opened stays open as the text comes in", page.evaluate("document.querySelector('#working .agent details.step').open"))
        cards = page.evaluate("[...document.querySelectorAll('#working .agent')].map(c => { const r = c.getBoundingClientRect(); return [r.left, r.top, r.width]; })")
        check(f"{label}: agents at work are cards of one width side by side on one row", len(cards) == 2 and abs(cards[0][2] - cards[1][2]) < 1 and cards[0][2] >= 280 and cards[0][1] == cards[1][1] and cards[1][0] > cards[0][0])
        page.evaluate("document.querySelector('#working .agents').scrollLeft = 60")
        Handler.work_lines, Handler.work_v = 130, f"w2-{label}"
        page.wait_for_function("document.querySelector('#working .agents')?.textContent.includes('줄 129')")
        if label == "412px":
            check(f"{label}: the row of cards stays where it was scrolled sideways", page.evaluate("document.querySelector('#working .agents').scrollLeft") > 0)
        clock = page.evaluate("[...document.querySelectorAll('#working .agent .el')].map(e => e.textContent)")
        check(f"{label}: each card shows the time its agent has worked, from its start (m:ss)", len(clock) == 2 and re.fullmatch(r"1:2\d", clock[0]) and re.fullmatch(r"0:0\d", clock[1]))
        try:
            page.wait_for_function("t => document.querySelector('#working .agent .el').textContent !== t", arg=clock[0], timeout=3000)
            moved = True
        except Exception:
            moved = False
        check(f"{label}: the time moves on by itself each second", moved)
        Handler.work_v = ""
        page.close()


def no_sidebar(browser, origin):
    """The pages without a sidebar (first setup, login) use the whole window: their form sits in the middle, no wider than the talk."""
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    for path, name in (("/first-setup", "first setup"), ("/first-login", "login")):
        for width in (1440, 1920, 800):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(origin + path)
            left, right, wide = page.evaluate("() => { const r = document.querySelector('.skillform').getBoundingClientRect(); return [r.left, innerWidth - r.right, r.width]; }")
            check(f"{name} at {width}px: the form is in the middle, wide enough and no wider than the talk", abs(left - right) <= 16 and min(width - 60, 700) <= wide <= 820)  # 16: a scrollbar takes one side
    page.close()


def chat_width(browser, origin):
    """The talk, the agents at work and the input box stop at one width in the middle of a wide window; a phone's question box leaves the talk over half."""
    page = browser.new_page(viewport={"width": 1920, "height": 1000})
    Handler.work_lines, Handler.work_v = 5, ""
    page.goto(origin + "/work-page")
    page.wait_for_selector("#working .agents")
    box = lambda sel: page.evaluate(f"{BOX}({sel!r})")
    main = box(".main")
    for sel in ("#thread > .msg", "#working .working", ".composer"):
        b = box(sel)
        check(f"full screen: {sel} is at most 830px wide and centred in the main column", b["r"] - b["l"] <= 830 and abs((b["l"] + b["r"]) / 2 - (main["l"] + main["r"]) / 2) <= 2)
    item = {"key": "3:0", "kind": pages.QUESTION, "speaker": "개발자", "question": "웹 서버 재시작을 어떻게 할까요? 진행 중인 작업이 끊길 수 있음",
            "options": ["1분 뒤 재시작 예약(진행 중인 웹 작업은 끊김)", "직접 터미널에서 재시작", "지금 바로 재시작", "취소하고 다른 방법"]}
    page.evaluate("html => { document.getElementById('dock').innerHTML = html; }", pages.dock({"url": PATH, "web": True, "id": "x", "pending": [item]}))
    check("full screen: a question with 4 long choices keeps its words in one readable line, the choices wrap below", page.evaluate("(t => t.getBoundingClientRect().width >= 200 && t.getBoundingClientRect().height < 40)(document.querySelector('.dock .q .t'))"))
    page.close()
    page = browser.new_page(viewport={"width": 412, "height": 800})
    page.goto(origin + "/work-page")
    page.wait_for_selector("#working .agents")
    item = {"key": "3:0", "kind": pages.QUESTION, "speaker": "개발자", "question": "웹 서버 재시작을 어떻게 할까요? 진행 중인 작업이 끊길 수 있음",
            "options": ["1분 뒤 재시작 예약(진행 중인 웹 작업은 끊김)", "직접 터미널에서 재시작", "지금 바로 재시작", "취소하고 다른 방법"]}
    page.evaluate("html => { document.getElementById('dock').innerHTML = html; }", pages.dock({"url": PATH, "web": True, "id": "x", "pending": [item, {**item, "key": "4:0"}]}))
    check("phone, a question waiting: the question box is at most 22% of the screen and scrolls inside", page.evaluate("(d => d.getBoundingClientRect().height <= 800 * 0.22 && d.scrollHeight >= d.clientHeight)(document.querySelector('.dock'))"))
    check("phone, a question waiting: the cards shrink to name and time", page.evaluate("[...document.querySelectorAll('#working .agent')].every(c => c.getBoundingClientRect().height < 50)"))
    check("phone, a question waiting: the talk keeps over 46% of the screen", page.evaluate("document.querySelector('#thread').getBoundingClientRect().height") > 370)
    page.close()


def clock_skew(browser, origin):
    """A browser whose own clock is 5 minutes fast still shows the time the agent worked: it counts against the server's clock."""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script("{ const real = Date.now.bind(Date); Date.now = () => real() + 300000; }")
    Handler.work_lines, Handler.work_v = 5, ""
    page.goto(origin + "/work-page")
    page.wait_for_selector("#working .agent .el")
    Handler.work_v = "skew-1"
    page.wait_for_function("document.querySelector('#working .agent .el')?.textContent.match(/^1:[23]\\d$/)", timeout=10000)
    shown = page.evaluate("document.querySelector('#working .agent .el').textContent")
    check("a browser clock 5 minutes fast: the time worked still reads from the server's clock", re.fullmatch(r"1:[23]\d", shown) is not None)
    Handler.work_v = ""
    page.close()


def settings(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.version = ["메시지"], ""
    page.goto(origin + "/real")
    theme = lambda: page.evaluate("document.documentElement.dataset.theme || 'light'")
    background = lambda: page.evaluate("getComputedStyle(document.body).backgroundColor")
    light = background()
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings' && document.title === '설정'")
    side, main = page.locator(".side").bounding_box(), page.locator(".main").bounding_box()
    check("one click on settings opens them in the right-hand pane, the sidebar keeping its list", main["x"] >= side["x"] + side["width"] - 1 and main["width"] > 600 and page.is_visible('.side [data-topic="general"]') and page.locator(".main form.skillform").count() == 1)
    check("the light theme is the one chosen at first", theme() == "light" and page.input_value("#theme") == "light")
    page.select_option("#theme", "dark")
    check("choosing the dark theme turns the page dark at once", theme() == "dark" and background() != light)
    page.reload()
    check("the theme chosen is kept after a reload", theme() == "dark" and page.input_value("#theme") == "dark" and background() != light)
    page.goto(origin + "/real")
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings'")
    page.go_back()
    page.wait_for_function("location.pathname === '/real'")
    check("back from settings returns to the page before it", page.is_visible(".msg") and page.locator(".main form.skillform").count() == 0)
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings'")
    page.click('.main .tabs a[href="/roles"]')
    page.wait_for_function("location.pathname === '/roles' && document.title === '역할'")
    check("the roles tab opens in the same pane", page.locator(".main form.skillform").count() == 1 and page.is_visible('.main .tab.on[href="/roles"]'))
    page.go_back()
    page.wait_for_function("location.pathname === '/real'")
    check("back after moving between the tabs returns to the talk looked at before the settings", page.is_visible(".msg"))
    page.goto(origin + "/real?from=1")
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings'")
    page.click('.main .head a.close')
    page.wait_for_function("!location.pathname.startsWith('/settings')")
    page.wait_for_timeout(300)
    check("closing the settings returns to the talk looked at before them", page.url == origin + "/real?from=1" and page.is_visible(".msg"))
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings'")
    page.click('.main .tabs a[href="/roles"]')
    page.wait_for_function("location.pathname === '/roles' && document.title === '역할'")
    page.click('.main .tabs a[href="/settings"]')
    page.wait_for_function("location.pathname === '/settings' && document.title === '설정'")
    page.click('.main .tabs a[href="/roles"]')
    page.wait_for_function("location.pathname === '/roles' && document.title === '역할'")
    page.reload()
    page.click('.main .head a.close')
    page.wait_for_function("!location.pathname.startsWith('/roles')")
    page.wait_for_timeout(300)
    check("closing after moving between the tabs, even after a reload, returns there too", page.url == origin + "/real?from=1" and page.is_visible(".msg"))
    page.goto(origin + "/settings")
    page.click('.main .head a.close')
    page.wait_for_function("location.pathname === '/'")
    check("settings opened by their own address close to the first page", True)
    page.goto(origin + "/real")
    page.click(".side a.settings")
    page.wait_for_function("location.pathname === '/settings'")
    page.click('.main .tabs a[href="/skills"]')
    page.wait_for_function("document.querySelector('h1')?.textContent === '/skills'")
    check("skills opens from the settings, the theme staying", theme() == "dark")
    accent = lambda: page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
    page.goto(origin + "/settings")
    seen = {(background(), accent())}
    for name in ["darkmodern", "lightmodern", "monokai", "solarizeddark", "solarizedlight", "quietlight"]:
        page.select_option("#theme", name)
        now = (background(), accent())
        page.reload()
        check(f"the VS Code theme {name} gives its own background and accent, kept after a reload",
              now not in seen and theme() == name and page.input_value("#theme") == name and (background(), accent()) == now)
        seen.add(now)
    Handler.push_key = "BPublicKeyForTest"
    page.goto(origin + "/settings")
    page.wait_for_selector(".main #push:not([hidden])")
    check("where push works, the notification button is in the settings with its state", page.inner_text(".main #push") == "알림 켜기")
    Handler.push_key = ""
    page.evaluate("localStorage.clear()")
    page.close()


def answer_buttons(browser, origin):
    """The send button of picked answers wakes with a pick and stays so through a live update; the send button of a working session says it interrupts."""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.goto(origin + "/mobile")
    pick = ".dock button.pick"
    check("before a choice is picked the send button is off", page.is_disabled(pick))
    page.click(".dock label.opt >> nth=0")
    check("picking a choice turns it on", page.is_enabled(pick))
    page.close()
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.work_lines, Handler.work_v = 3, ""
    page.goto(origin + "/work-page")
    page.wait_for_selector("#working .agents")
    page.evaluate("document.querySelector('.composer').outerHTML = %s" % json.dumps(pages.composer(PATH + "/say", "")))
    page.fill(".composer textarea", "방향 바꿔")
    check("while agents work the send button reads 끼어들기", page.inner_text(".composer .send").strip() == "끼어들기" and page.locator(".composer .send").bounding_box()["width"] > 50)
    page.set_viewport_size({"width": 340, "height": 800})
    inside = lambda: page.evaluate("(() => { const c = document.querySelector('.composer').getBoundingClientRect(); return [...document.querySelectorAll('.composer .bar > *')].every(e => { const r = e.getBoundingClientRect(); return !r.width || r.right <= c.right - 4; }); })()")
    page.set_viewport_size({"width": 390, "height": 800})
    check("on a phone every control of the input box stays inside it", inside())
    page.set_viewport_size({"width": 340, "height": 800})
    check("on a narrower phone too", inside())
    page.evaluate("document.querySelector('.composer .mic').hidden = false")  # a phone that takes dictation shows one control more
    for width in (390, 340):
        page.set_viewport_size({"width": width, "height": 800})
        check(f"{width}px: with the microphone shown too every control stays inside the input box", inside())
    page.evaluate("document.querySelectorAll('.composer .bar > *').forEach(e => e.style.letterSpacing = '3px')")  # letters far wider than any font's
    right = "(() => { const c = document.querySelector('.composer').getBoundingClientRect(), s = document.querySelector('.composer .send').getBoundingClientRect(); return c.right - s.right < 24; })()"
    check("with letters wider still the buttons take a second line, inside the box and at its right", inside() and page.evaluate(right))
    page.evaluate("document.querySelectorAll('.composer .bar > *').forEach(e => e.style.letterSpacing = ''); document.querySelector('.composer .mic').hidden = true")
    check("on a narrow screen the word stays on one line", page.evaluate("(() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('.composer .send .cutin')); return r.getClientRects().length; })()") == 1)
    page.evaluate("document.getElementById('working').innerHTML = ''")
    check("with nobody at work it is the arrow", page.inner_text(".composer .send").strip() == "↑")
    page.close()


def work_card_width(browser, origin):
    """The agents at work stand on the input box and are as wide as it: one card fills it, two share it; a waiting question or a queued message keeps them apart."""
    box = lambda page, sel: page.evaluate(f"(() => {{ const r = document.querySelector({sel!r}).getBoundingClientRect(); return {{l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width}}; }})()")
    thread = {"url": PATH, "web": True, "id": "x", "running": {}}
    one = pages.working(thread, {"live": {"개발자": "가" * 400}, "status": {}, "files": []})
    for size in ({"width": 1440, "height": 900}, {"width": 390, "height": 800}):
        label = f"{size['width']}px"
        page = browser.new_page(viewport=size)
        Handler.work_lines, Handler.work_v = 3, ""
        page.goto(origin + "/work-page")
        page.wait_for_selector("#working .agents")
        page.evaluate("document.querySelector('.composer').insertAdjacentHTML('beforebegin', '<span id=\\'say\\'></span>')")  # pages.py puts this anchor between the dock and the box
        both = page.evaluate("(() => { const c = [...document.querySelectorAll('#working .agent')].map(e => e.getBoundingClientRect()); return [c[0].left, c[c.length - 1].right]; })()")
        if size["width"] > 900:
            composer = box(page, ".composer")
            check(f"{label}: two cards share the width of the input box", abs(both[0] - composer["l"]) <= 1 and abs(both[1] - composer["r"]) <= 1)
        page.evaluate("html => { document.getElementById('working').innerHTML = html; }", one)
        card, composer = box(page, "#working .agent"), box(page, ".composer")
        check(f"{label}: one card is as wide as the input box", abs(card["l"] - composer["l"]) <= 1 and abs(card["r"] - composer["r"]) <= 1)
        check(f"{label}: it stands on the input box, no gap and square corners where they meet", abs(card["b"] - composer["t"]) <= 1 and page.evaluate("[getComputedStyle(document.querySelector('.composer')).borderTopLeftRadius, getComputedStyle(document.querySelector('#working .agent')).borderBottomLeftRadius]") == ["0px", "0px"])
        check(f"{label}: a line longer than the card is cut at its edge, on one line", page.evaluate("(e => e.scrollWidth > e.clientWidth && e.clientHeight < 30 && getComputedStyle(e).textOverflow === 'ellipsis')(document.querySelector('#working .agent .tail > div'))"))
        queued = pages.working(thread, {"live": {"개발자": "x"}, "status": {}, "files": [], "queued": ["다음 일"]})
        page.evaluate("html => { document.getElementById('working').innerHTML = html; }", queued)
        check(f"{label}: with a queued message under the cards the input box keeps its own corners", page.evaluate("getComputedStyle(document.querySelector('.composer')).borderTopLeftRadius") == "12px")
        Handler.work_v = ""
        page.close()


def sidebar_marks(browser, origin):
    """The dot of a waiting session is in the accent's colour, the ring of a running one is a turning hollow circle, and only an unseen reply is bold."""
    row = lambda i, status, unread=False: {"id": f"k{i}", "channel": "general", "url": f"/side-k{i}", "title": f"세션 {i}", "status": status, "pending": [], "starred": False, "archived": False, "unread": unread, "web": True, "entries": [{"time": "2026-11-27 10:00"}]}
    Handler.side = pages.side([row(0, pages.WAITING), row(1, pages.RUNNING), row(2, pages.DONE, True), row(3, pages.DONE)], ["general"], "general")
    Handler.lines, Handler.version = ["메시지"], ""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.goto(origin + "/side")
    style = lambda sel, name: page.evaluate(f"getComputedStyle(document.querySelector({sel!r})).{name}")
    weight = lambda i: int(style(f'.side a[href="/side-k{i}"] .nm', "fontWeight"))
    check("only the unseen reply is bold", weight(2) >= 600 and weight(0) == weight(1) == weight(3) == 400)
    check("the dot is coloured, not white", style(".side .dotq", "backgroundColor") != "rgb(255, 255, 255)")
    check("the ring is hollow and turns", style(".side .ring", "backgroundColor") == "rgba(0, 0, 0, 0)" and style(".side .ring", "borderTopStyle") == "solid" and style(".side .ring", "animationName") == "spin")
    for motion in ("no-preference", "reduce"):
        page.emulate_media(reduced_motion=motion)
        turned = lambda: style(".side .ring", "transform")
        first = turned()
        page.wait_for_timeout(300)
        check(f"the ring of a running session really turns (motion: {motion})", style(".side .ring", "animationName") == "spin" and style(".side .ring", "animationDuration") == "1.6s" and turned() != first)
    Handler.side = ""
    page.close()


def search_marks(browser, origin):
    """A word found is shaded, and on a phone it is in view even when the line holds much before it."""
    row = {"id": "f", "channel": "general", "url": "/t/general/f", "title": "세션", "status": "완료", "pending": [], "starred": False, "archived": False, "unread": False, "web": True, "summary": "s", "last": "2026-11-27 10:00", "entries": [{"time": "2026-11-27 10:00"}]}
    row["entries"] = [{"time": "2026-11-27 10:00", "speaker": "개발자", "text": "앞에 있는 긴 글 " * 8 + "찾는말 뒤의 글"}]
    html = pages.render_search([row], ["general"], "찾는말", board.search([row], "찾는말"))
    for width in (1440, 340):
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.set_content(html.replace('<script src="/app.js"', '<script type="none"'))
        seen = page.evaluate("(() => { const m = document.querySelector('.row .s mark'), s = m.closest('.s').getBoundingClientRect(), r = m.getBoundingClientRect(); return [getComputedStyle(m).backgroundColor, r.right <= s.right + 1 && r.bottom <= s.bottom + 1]; })()")
        check(f"{width}px: the word found is shaded and in view", seen[0] not in ("rgb(255, 255, 0)", "rgba(0, 0, 0, 0)") and seen[1])
        page.close()


def stop_button(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.posted = ["메시지"], []
    page.goto(origin + PATH)
    page.evaluate("document.querySelector('form.composer').requestSubmit(document.querySelector('.stop'))")
    page.wait_for_function("document.querySelector('.stop') && !document.querySelector('form.composer').dataset.busy")
    page.wait_for_timeout(300)
    check("the stop button is sent to /stop, not /say", Handler.posted == [PATH + "/stop"])
    page.close()


def app_badge(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script("window.badges = []; navigator.setAppBadge = n => (badges.push(n === undefined ? 'dot' : n), Promise.resolve()); navigator.clearAppBadge = () => (badges.push(0), Promise.resolve());")
    last = lambda: (page.wait_for_function("window.badges.length > 0"), page.evaluate("badges[badges.length - 1]"))[1]
    page.goto(origin + "/badge")
    check("the app icon gets the number of sessions waiting for the user, not the unseen count", last() == 3)
    page.goto(origin + "/badge-dot")
    check("all work done with a reply not yet seen puts a dot on the app icon", last() == "dot")
    page.goto(origin + "/badge-running")
    check("a reply not yet seen while an agent runs clears the app icon", last() == 0)
    page.goto(origin + PATH)
    check("a sidebar without a state clears the app icon", last() == 0)
    page.close()


# A stand-in for the browser's speech recognition: the test says what was heard, or refuses the microphone.
FAKE_SPEECH = """
window.SpeechRecognition = class {
  constructor() { window.rec = this; this.started = 0; }
  start() { if (window.startThrows) throw new Error("InvalidStateError"); this.started++; if (window.denyMic) setTimeout(() => { this.onerror?.({ error: "not-allowed" }); this.onend?.(); }); }
  stop() { setTimeout(() => this.onend?.()); }
  abort() { this.onend?.(); }
};
window.hear = text => rec.onresult({ resultIndex: 0, results: [Object.assign([{ transcript: text }], { isFinal: true })] });
"""


def dictation(browser, origin):
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script(FAKE_SPEECH)
    Handler.lines, Handler.version, Handler.posted = ["메시지"], "", []
    page.goto(origin + PATH)
    check("where the browser recognises speech, the microphone button is shown", page.is_visible(".mic"))
    page.fill("textarea", "앞 뒤")
    page.evaluate("document.querySelector('textarea').setSelectionRange(1, 1)")
    page.click(".mic")
    check("pressing the microphone starts dictation and the button shows it", page.evaluate("rec.started") == 1 and "on" in page.get_attribute(".mic", "class"))
    page.evaluate("hear('가운데')")
    check("what was heard goes in at the cursor, the text around it kept", page.input_value("textarea") == "앞 가운데 뒤")
    page.evaluate("hear('끝')")
    check("the next words follow the last ones", page.input_value("textarea") == "앞 가운데 끝 뒤")
    page.click(".mic")
    page.wait_for_function("!document.querySelector('.mic').classList.contains('on')")
    check("pressing it again ends dictation", True)
    page.wait_for_timeout(300)
    check("dictated text is not sent by itself", Handler.posted == [])
    page.evaluate("window.denyMic = true")
    page.click(".mic")
    page.wait_for_selector(".micnote")
    check("a refused microphone says so beside the input box", "마이크" in page.inner_text(".micnote") and "on" not in page.get_attribute(".mic", "class"))
    page.close()
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script(FAKE_SPEECH)
    page.goto(origin + "/")  # the new-session box: no live channel, the page is looked at again every 2s
    page.evaluate("window.box0 = document.querySelector('.mic')")
    page.wait_for_timeout(4500)
    check("an unchanged new-session page is not swapped just because the microphone button is shown", page.evaluate("window.box0 === document.querySelector('.mic')"))
    page.click(".mic")
    page.wait_for_timeout(4500)
    check("on the new-session box dictation keeps going past the page's 2s refresh", "on" in page.get_attribute(".mic", "class"))
    page.evaluate("hear('안녕하세요')")
    page.click(".mic")
    page.wait_for_function("!document.querySelector('.mic').classList.contains('on')")
    page.wait_for_timeout(4500)
    check("on the new-session box what was dictated is still there after dictation ends", page.input_value("textarea") == "안녕하세요")
    page.fill("textarea", "타이핑한 글")
    page.evaluate("document.activeElement.blur()")
    page.wait_for_timeout(4500)
    check("on the new-session box typed text is kept after the box loses focus", page.input_value("textarea") == "타이핑한 글")
    page.close()
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script(FAKE_SPEECH + "window.startThrows = true;")
    page.goto(origin + "/")
    page.click(".mic")
    check("a microphone that fails to start leaves the button off", "on" not in page.get_attribute(".mic", "class"))
    page.evaluate("window.box1 = document.querySelector('.mic'); document.querySelector('.main').dataset.x = '1'")  # differs from the server's page: the next refresh swaps it
    page.wait_for_timeout(4500)
    check("a microphone that fails to start does not stop the new-session page's refresh", page.evaluate("window.box1 !== document.querySelector('.mic')"))
    page.close()
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
    page.goto(origin + PATH)
    page.wait_for_timeout(200)
    check("where the browser cannot recognise speech, the microphone button stays hidden", not page.is_visible(".mic"))
    page.close()


BOX = "(s => { const b = document.querySelector(s).getBoundingClientRect(); return { l: b.left, r: b.right, t: b.top, b: b.bottom, h: b.height, m: (b.top + b.bottom) / 2 }; })"


def mobile(browser, origin):
    page = browser.new_page(viewport={"width": 412, "height": 900})
    page.add_init_script(FAKE_SPEECH)
    page.goto(origin + "/mobile")
    page.wait_for_selector(".mic:not([hidden])")
    box = lambda selector: page.evaluate(f"{BOX}({selector!r})")
    check("on a phone the waiting question has no sideways scroll", page.evaluate("(d => d.scrollWidth <= d.clientWidth)(document.querySelector('.dock'))"))
    dock = box(".dock")
    edges = page.evaluate("[...document.querySelectorAll('.dock .opt')].map(o => o.getBoundingClientRect().right)")
    check("every choice fits inside the question box", all(r <= dock["r"] for r in edges))
    title, close = box(".q .t"), box(".q .x")
    check("the close button sits on the question's first line, at its right", close["t"] < title["b"] and close["l"] >= title["r"])
    check("the choices come below the question and its close button", box(".dock .opt")["t"] >= max(title["b"], close["b"]))
    check("the microphone is a line icon in the text colour, not an emoji",
          page.evaluate("(m => !!m.querySelector('svg') && !/\\p{Extended_Pictographic}/u.test(m.textContent))(document.querySelector('.mic'))"))
    check("on a phone attach, microphone and plan-first are at least 40px tall", all(box(s)["h"] >= 40 for s in (".composer .attach", ".composer .mic", ".composer .bar label:not(.attach)")))
    tick, word = box(".composer input[type=checkbox]"), page.evaluate("(l => { const r = document.createRange(); r.selectNodeContents(l); const rs = [...r.getClientRects()].filter(x => x.width > 20); const b = rs[rs.length - 1]; return (b.top + b.bottom) / 2; })(document.querySelector('.composer .bar label:not(.attach)'))")
    check("the plan-first box and its words share one middle line", abs(tick["m"] - word) <= 2)
    page.screenshot(path=str(SRC / ".claude" / "tmp" / "mobile-412.png"))
    page.close()


def stalled_view():
    """A session that stopped without an answer is not a question: it says it stopped, apart from the questions, with no answer box."""
    stalled = {"key": "4:s", "kind": pages.STALLED, "speaker": "개발자", "targets": ["리뷰어"], "summary": "대기 표시를 붙였고 재시작을 예약했습니다.",
               "question": "응답 없이 멈춤: 대기 표시를 붙였고 재시작을 예약했습니다.", "time": "2026-11-29 14:18"}
    question = {"key": "3:0", "kind": pages.QUESTION, "speaker": "기획자", "question": "재시작할까요?", "options": [], "time": "2026-11-29 14:00"}
    thread = {"url": PATH, "web": True, "id": "x", "title": "모바일", "channel": "general", "status": pages.WAITING, "pending": [stalled]}
    dock = pages.dock(thread)
    check("a stalled session alone does not count as a question to answer", "질문" not in dock and "멈춘 작업 1" in dock)
    check("its line says whose turn stopped, and offers no answer box", "리뷰어 차례에서 멈춤" in dock and "직접 답하기" not in dock and 'class="q stalled"' in dock)
    check("its pill says stopped, not waiting for an answer", pages.status_label(thread) == "멈춤")
    both = {**thread, "pending": [question, stalled]}
    dock = pages.dock(both)
    check("beside a real question, the questions and the stalled work are counted apart", "답할 질문 1" in dock and "멈춘 작업 1" in dock and pages.status_label(both) == f"{pages.WAITING} 1")
    rows = pages.inbox_rows([(thread, stalled)])
    check("in the inbox it is marked as stopped work, not a question", 'class="q stalled"' in rows and '<span class="k">멈춤</span>' in rows and "리뷰어 차례에서 멈춤" in rows)
    mine = {**stalled, "speaker": pages.USER, "targets": []}
    check("an order of mine nobody took up says so", "내 메시지에 응답 없이 멈춤" in pages.dock({**thread, "pending": [mine]}))


def drafts(browser, origin):
    """What I was typing stays in its own session's box: after opening another page and coming back, after a reload; sent, it is gone."""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.version, Handler.posted = ["메시지"], "", []
    page.goto(origin + PATH)
    page.fill("textarea", "쓰던 글")
    page.click('a[href="/skills"]')
    page.wait_for_function("document.querySelector('h1')?.textContent === '/skills'")
    page.go_back()
    page.wait_for_selector("form.composer textarea")
    page.wait_for_timeout(300)
    check("typed words are back in the box after another page and the way back", page.input_value("textarea") == "쓰던 글")
    page.reload()
    page.wait_for_timeout(300)
    check("typed words are back after a reload", page.input_value("textarea") == "쓰던 글")
    page.goto(origin + "/")
    page.wait_for_timeout(300)
    check("another box (a new session) does not get them", page.input_value("textarea") == "")
    page.goto(origin + PATH)
    page.wait_for_timeout(300)
    page.click("button.send")
    page.wait_for_function("document.body.innerText.includes('내가 보낸 메시지')")
    page.reload()
    page.wait_for_timeout(300)
    check("sent words are not brought back", page.input_value("textarea") == "")
    page.fill("textarea", "\n".join(f"줄 {i}" for i in range(8)))
    tall = page.evaluate("document.querySelector('textarea').clientHeight")
    page.reload()
    page.wait_for_timeout(300)
    check(f"long words brought back get their full height back ({tall}px)", page.evaluate("(a => a.clientHeight >= a.scrollHeight - 2 && a.clientHeight >= " + str(tall - 2) + ")(document.querySelector('textarea'))"))
    page.goto(origin + "/")  # a topic's list, looked at again every 2s
    page.fill("textarea", "새 세션 초안")
    page.evaluate("document.activeElement.blur(); window.app0 = document.querySelector('.app'); document.querySelector('.main').dataset.x = '1'")
    page.wait_for_timeout(4500)
    check("a draft kept in the new-session box does not stop the list being looked at again", page.evaluate("window.app0 !== document.querySelector('.app')") and page.input_value("textarea") == "새 세션 초안")
    page.goto(origin + "/mobile")
    page.fill("textarea", "일반 지시")
    page.goto(origin + "/answer")
    page.wait_for_timeout(300)
    check("the box answering one question does not get the session's general draft", page.input_value("textarea") == "")
    page.fill("textarea", "그 질문의 답")
    page.goto(origin + "/mobile")
    page.wait_for_timeout(300)
    check("and the general box keeps its own", page.input_value("textarea") == "일반 지시")
    page.evaluate("localStorage.clear()")
    page.close()


PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
INSETS = {"top": 47, "bottom": 34, "left": 0, "right": 0}  # an iPhone held upright: the notch and the home indicator


def insets(page, **edges):
    """Make Chromium report the screen's safe-area insets, as an iPhone does under viewport-fit=cover."""
    page.context.new_cdp_session(page).send("Emulation.setSafeAreaInsetsOverride", {"insets": edges})


IN_SIDE = "((x, y) => !!document.elementFromPoint(x, y)?.closest('.side'))"


def drawer(page, at, w, h):
    """The list of topics and sessions is a drawer from the left, over the talk, as in the Claude Code app."""
    side_in = lambda x, y: page.evaluate(f"{IN_SIDE}({x}, {y})")
    check(f"no search box on a phone {at}", not page.is_visible(".side .search input"))
    dot = lambda: page.evaluate("getComputedStyle(document.querySelector('.head .menu-btn'), '::after').content") not in ("none", "normal")
    check(f"with nothing waiting, the menu button carries no dot {at}", not dot())
    page.evaluate("document.querySelector('.side a[href=\"/\"]').insertAdjacentHTML('beforeend', '<span class=badge>2</span>')")  # a question came in
    check(f"with something waiting, the menu button carries a dot, the drawer shut {at}", dot())
    page.evaluate("document.querySelector('.side a[href=\"/\"] .badge').remove()")
    check(f"the drawer starts shut: the talk is not covered and takes the touches {at}", not page.is_visible(".side") and not side_in(30, h // 2))
    page.click(".head .menu-btn")
    page.wait_for_timeout(300)  # the slide
    side = page.evaluate(f"{BOX}('.side')")
    check(f"the menu button slides the drawer in from the left, over the talk {at}", side["l"] <= 1 and side["r"] < w and side_in(30, h // 2))
    check(f"the open drawer lists the inbox and topics, each at least 44px tall {at}",
          min(page.evaluate("[...document.querySelectorAll('.side .topic, .side .it.unread')].map(e => e.getBoundingClientRect().height)")) >= 44)
    check(f"the dimmed talk beside the drawer is a tap target, so iOS Safari passes its tap on {at}",
          page.evaluate("getComputedStyle(document.querySelector('.app'), '::after').cursor") == "pointer")
    page.mouse.click(w - 15, h // 2)  # the dimmed talk beside the drawer
    page.wait_for_timeout(300)
    check(f"a tap beside the drawer shuts it {at}", not page.is_visible(".side") and not side_in(30, h // 2))
    page.click(".head .menu-btn")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check(f"Escape shuts the drawer {at}", not page.is_visible(".side"))


def phone_talk(browser, origin, size):
    """A talk at one phone size: full screen, input box at the bottom clear of the home indicator, everything thumb-sized."""
    w, h = size["width"], size["height"]
    ctx = browser.new_context(**{**PHONE, "viewport": size})
    page = ctx.new_page()
    page.add_init_script(FAKE_SPEECH)
    page.goto(origin + "/phone-main")
    page.wait_for_selector(".mic:not([hidden])")
    box = lambda selector: page.evaluate(f"{BOX}({selector!r})")
    at = f"at {w}x{h}"
    meta = page.get_attribute('meta[name="viewport"]', "content")
    check("the viewport reaches under the notch and resizes for the keyboard", "viewport-fit=cover" in meta and "interactive-widget=resizes-content" in meta)
    check(f"a talk on a phone has no tab bar under it {at}", not page.is_visible(".tabbar"))
    check(f"the input box sits at the bottom of the screen {at}", abs(box(".composer")["b"] - (h - 10)) <= 2)
    check(f"a talk on a phone has no sideways scroll {at}", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    check(f"the input box text is 16px or more, so iOS does not zoom in {at}", page.evaluate("parseFloat(getComputedStyle(document.querySelector('.composer textarea')).fontSize)") >= 16)
    small = [s for s in (".head .menu-btn", ".starbtn", ".tab", ".composer .attach", ".composer .mic", ".composer .bar label:not(.attach)", ".composer .send") if box(s)["h"] < 44]
    check(f"back, star, tabs, input box buttons are at least 44px tall {at} {small}", not small)
    check(f"with nobody working, the send-after-work button stays hidden {at}", not page.is_visible(".composer .cut"))
    page.evaluate("document.getElementById('working').innerHTML = '<div class=working><div class=who><span class=pulse></span><b>개발자</b> 작업 중</div></div>'")
    check(f"while an agent works, the send-after-work button shows, 44px tall {at}", page.is_visible(".composer .cut") and box(".composer .cut")["h"] >= 44)
    stop = box(".composer .stop") if page.is_visible(".composer .stop") else None
    check(f"while an agent works and the box is empty, the stop button is a 44px square at the thumb's corner {at}",
          stop is not None and stop["h"] >= 44 and stop["r"] >= box(".composer")["r"] - 16 and stop["b"] >= h - 80)
    page.evaluate("document.getElementById('working').innerHTML = ''")
    check(f"the send button is a 44px square at the right end {at}", box(".composer .send")["h"] >= 44 and box(".composer .send")["r"] >= box(".composer")["r"] - 16)
    drawer(page, at, w, h)
    insets(page, **INSETS)
    page.wait_for_timeout(100)
    check(f"with a notch, the head starts below it {at}", box(".head .crumb")["t"] >= INSETS["top"])
    check(f"with a home indicator, the input box ends above it {at}", box(".composer")["b"] <= h - INSETS["bottom"])
    page.evaluate("document.querySelector('.main').insertAdjacentHTML('beforeend', '<ul class=flow-list><li>마지막 행</li></ul>')")
    check(f"with a home indicator, the flow list ends with room for it {at}", page.evaluate("getComputedStyle(document.querySelector('.flow-list')).paddingBottom") == f"{INSETS['bottom']}px")
    ctx.close()


def phone(browser, origin):
    """The phone layout, after the Claude Code app."""
    for size in ({"width": 390, "height": 844}, {"width": 360, "height": 800}):
        phone_talk(browser, origin, size)
    ctx = browser.new_context(**PHONE)
    page = ctx.new_page()
    box = lambda selector: page.evaluate(f"{BOX}({selector!r})")
    page.goto(origin + "/phone-main")
    page.evaluate("document.documentElement.style.removeProperty('--app-h')")
    page.set_viewport_size({"width": 390, "height": 500})  # the keyboard took the lower part of the screen
    page.wait_for_function("document.documentElement.style.getPropertyValue('--app-h') === '500px'")
    check("with the keyboard up, the page shrinks to what is left and the input box stays in view", box(".composer")["b"] <= 500)
    page.set_viewport_size(PHONE["viewport"])
    page.wait_for_function("document.documentElement.style.getPropertyValue('--app-h') === '844px'")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})  # a pinch to read a table closer
    page.wait_for_timeout(300)
    check("a pinch zoom leaves the talk its full height", page.evaluate("document.documentElement.style.getPropertyValue('--app-h')") == "844px" and box(".main")["h"] >= 800)
    cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 1})
    page.click(".head .menu-btn")
    page.wait_for_timeout(300)
    page.click('.side .topic a[href="/?topic=research"]')
    page.wait_for_function("location.search === '?topic=research'")
    page.wait_for_timeout(300)
    check("choosing a topic in the drawer opens it and shuts the drawer", not page.is_visible(".side"))
    page.goto(origin + "/phone-list")
    page.click(".head .menu-btn")
    page.evaluate("window.app0 = document.querySelector('.app'); document.querySelector('.main').dataset.x = '1'")  # differs from the server's page: the next look swaps it
    page.wait_for_function("window.app0 !== document.querySelector('.app')", timeout=6000)
    page.wait_for_timeout(300)
    check("the list looked at again while the drawer is out leaves the drawer out", page.is_visible(".side"))
    page.goto(origin + "/phone-home")
    page.wait_for_timeout(300)
    check("the home address opens with the drawer out over the inbox, no tab bar", page.is_visible(".side") and page.is_visible(".main") and not page.is_visible(".tabbar"))
    insets(page, **INSETS)
    page.wait_for_timeout(100)
    check("with a notch, the drawer starts below it", box(".side .ws")["t"] >= INSETS["top"])
    ctx.close()
    ctx = browser.new_context(viewport={"width": 932, "height": 430}, is_mobile=True, has_touch=True)  # a big iPhone on its side: the wide layout
    page = ctx.new_page()
    page.goto(origin + "/phone-main")
    insets(page, top=0, bottom=21, left=47, right=47)
    page.wait_for_timeout(100)
    lefts = page.evaluate("[...document.querySelectorAll('.side .it, .side .search input, .head h1, .composer')].map(e => e.getBoundingClientRect()).filter(r => r.width).map(r => [r.left, r.right])")
    check("on its side, nothing sits under the notch at either edge", all(l >= 47 and r <= 932 - 47 for l, r in lefts))
    ctx.close()
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(origin + "/phone-main")
    check("on a wide screen the sidebar and its search stay as they were, no menu button",
          page.is_visible(".side") and page.is_visible(".side .search input") and not page.is_visible(".head .menu-btn") and page.evaluate(f"{BOX}('.side')")["l"] == 0)
    page.close()
    ctx = browser.new_context(**PHONE)
    page = ctx.new_page()
    page.goto(origin + "/phone-file")
    page.wait_for_selector("#thread .file")
    page.evaluate("document.querySelector('#thread .file').scrollIntoView({block: 'center'})")
    before = page.evaluate("document.getElementById('thread').scrollTop")
    page.click("#thread .file")
    page.wait_for_selector(".pane .x")
    page.click(".pane .x")
    page.wait_for_function("!document.querySelector('.pane') && document.getElementById('thread').clientHeight > 0")
    page.wait_for_timeout(200)
    after = page.evaluate("document.getElementById('thread').scrollTop")
    check(f"on a phone, a file opened from the talk and closed leaves the talk where it was ({before} -> {after})", before > 0 and abs(after - before) <= 2)
    page.goto(origin + "/phone-file?f=0&pdf=1")
    page.wait_for_function("[...document.querySelectorAll('.pane img.page')].every(i => i.complete && i.naturalWidth > 0)")
    shown = page.evaluate("[...document.querySelectorAll('.pane img.page')].map(i => [i.getAttribute('src'), Math.round(i.getBoundingClientRect().width)])")
    check(f"on a phone, a PDF shows every page inside the panel, as wide as the panel, with no button and no frame phones leave blank {shown}",
          not page.is_visible(".pane iframe") and page.locator(".pane .pdf-open").count() == 0 and [s for s, _ in shown] == [f"/phone-file/file/0/page/{n}" for n in (1, 2, 3)]
          and all(w >= 300 for _, w in shown))
    ctx.close()
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    Handler.page_reads = 0
    page.goto(origin + "/phone-file?f=0&pdf=1")
    page.wait_for_timeout(300)
    check("on a wide screen a PDF still shows in the panel's frame, and no page image is drawn for it", page.is_visible(".pane iframe") and not page.is_visible(".pane img.page") and Handler.page_reads == 0)
    loads = page.evaluate("""() => { window.frameNode = document.querySelector('.pane iframe'); window.paneNode = document.querySelector('.pane');
      window.frameLoads = 0; frameNode.addEventListener('load', () => window.frameLoads++); document.querySelector('.pane .pb').scrollTop = 0; return true; }""")
    page.fill(".composer textarea", "PDF를 보면서 보냄")
    page.click(".composer .send")
    page.wait_for_function("document.querySelector('.composer textarea').value === ''")
    page.wait_for_timeout(500)
    check("a message sent while a PDF is in the panel leaves the panel and its frame as they were: same nodes, not loaded again",
          loads and page.evaluate("document.querySelector('.pane') === window.paneNode && document.querySelector('.pane iframe') === window.frameNode && window.frameLoads === 0"))
    page.goto(origin + "/phone-file?f=0")
    page.fill(".composer textarea", "미리보기를 보면서 보냄")
    page.click(".composer .send")
    page.wait_for_function("document.querySelector('.composer textarea').value === ''")
    page.wait_for_timeout(300)
    check("on a wide screen, a message sent while a file is in the panel leaves the file open",
          page.is_visible(".pane .x") and "notes.txt" in page.inner_text(".pane .ph") and "f=0" in page.evaluate("location.search") and Handler.posted[-1] == "/phone-file/say")
    page.evaluate("document.querySelector('form.composer').requestSubmit(document.querySelector('.stop'))")
    page.wait_for_function("!document.querySelector('form.composer').dataset.busy")
    page.wait_for_timeout(300)
    check("stopping the chat leaves the file open in the panel",
          Handler.posted[-1] == "/phone-file/stop" and page.is_visible(".pane .x") and "notes.txt" in page.inner_text(".pane .ph") and "f=0" in page.evaluate("location.search"))
    page.click(".pane .x")
    page.wait_for_selector(".pane", state="detached")
    check("the close button still closes the file", "f=0" not in page.evaluate("location.search"))
    page.goto(origin + "/phone-file?f=0")
    page.fill(".composer textarea", "/btw 파일 보면서 묻기")
    page.click(".composer .send")
    page.wait_for_function("document.querySelector('.composer textarea').value === ''")
    page.wait_for_timeout(300)
    check("a /btw sent while a file is in the panel gives the panel over to the side questions", "f=0" not in page.evaluate("location.search"))
    page.close()
    ctx = browser.new_context(**PHONE)
    page = ctx.new_page()
    page.goto(origin + "/mobile")
    small = page.evaluate("[...document.querySelectorAll('.dock .btn, .dock .x')].map(e => e.getBoundingClientRect().height).filter(h => h < 44)")
    check(f"choices and the close button of a waiting question are at least 44px tall {small}", not small)
    ctx.close()


def folds(browser, origin):
    """Each topic's sessions fold and unfold; what the user folded holds over page swaps, the 2-second look again, live updates and a reload."""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.version, Handler.side = ["메시지"], "", ""
    page.goto(origin + "/side")
    shown = lambda topic: page.is_visible(f'.side .tg[data-topic="{topic}"] .subs .sub')
    state = lambda: (shown("general"), shown("research"))
    check("at first the topic being looked at is open and the other topic is shut", state() == (True, False))
    page.click('.side .tg[data-topic="research"] .fold')
    check("the fold button opens another topic's sessions", state() == (True, True) and page.get_attribute('.side .tg[data-topic="research"] .fold', "aria-expanded") == "true")
    page.click('.side .tg[data-topic="general"] .fold')
    check("the topic being looked at can be folded too", state() == (False, True) and page.get_attribute('.side .tg[data-topic="general"] .fold', "aria-expanded") == "false")
    check("folding moves to no other page", page.evaluate("location.pathname") == "/side")
    page.click('.side a[href="/side-list"]')
    page.wait_for_function("location.pathname === '/side-list' && !document.getElementById('thread')")
    check("what was folded holds when another page is swapped in", state() == (False, True))
    page.evaluate("window.side0 = document.querySelector('.side')")
    page.wait_for_timeout(2600)
    check("the 2-second look again does not count the folds as a change: the sidebar is left in place", page.evaluate("window.side0 === document.querySelector('.side')"))
    page.evaluate("document.querySelector('.main').dataset.x = '1'")  # differs from the server's page: the next look swaps it
    page.wait_for_function("window.side0 !== document.querySelector('.side')", timeout=6000)
    check("what was folded holds when the list is looked at again and swapped", state() == (False, True))
    page.reload()
    check("what was folded holds after a reload", state() == (False, True))
    page.goto(origin + "/side")
    newer = side_threads([{"id": "r2", "channel": "research", "url": "/side-y", "title": "새로 생긴 세션", "status": "완료", "pending": [], "starred": False, "archived": False, "unread": False}])
    Handler.side = pages.side(newer, ["general", "research"], "general", "s1")
    Handler.version = "9"
    page.wait_for_function("!!document.querySelector('.side a[href=\"/side-y\"]')", timeout=6000)
    check("what was folded holds when the live channel replaces the sidebar", state() == (False, True))
    Handler.version, Handler.side = "", ""
    page.evaluate("localStorage.clear()")
    page.reload()
    accent = page.evaluate("(() => { const b = document.createElement('b'); b.style.background = 'var(--accent)'; document.body.append(b); const c = getComputedStyle(b).backgroundColor; b.remove(); return c; })()")
    look = lambda selector: page.evaluate(f"getComputedStyle(document.querySelector({selector!r})).backgroundColor")
    plain = look('.side a[href="/side-x"]')
    check("the open session and its topic are marked, softly: not the strong accent, not left plain",
          all(look(s) not in (accent, plain) for s in ('.side a.sub.on', '.side .topic.on')))
    page.close()
    ctx = browser.new_context(**PHONE)
    page = ctx.new_page()
    page.goto(origin + "/side")
    page.evaluate("document.body.classList.add('drawer')")  # the drawer out, as the menu button leaves it
    page.wait_for_timeout(300)
    button = page.evaluate(f"{BOX}('.side .tg[data-topic=\"research\"] .fold')")
    page.tap('.side .tg[data-topic="research"] .fold')
    page.wait_for_timeout(100)
    check(f"on a phone the fold button is a 44px target and opens the topic in the drawer, the drawer staying out ({button['h']}px)",
          button["h"] >= 44 and shown("research") and page.evaluate("document.body.classList.contains('drawer')"))
    page.tap('.side .tg[data-topic="general"] .fold')
    page.wait_for_timeout(100)
    check("on a phone the topic being looked at folds too", not shown("general"))
    ctx.close()


def btw_panel(browser, origin):
    """/btw opens a panel at the right at once; the answer fills it; × shuts it. On a phone it covers the screen."""
    Handler.btw, Handler.btw_v = [], ""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.goto(origin + "/btw-page")
    page.fill("textarea", "/btw 지금 뭐 해?")
    page.click("button.send")
    page.wait_for_selector("#btw", timeout=3000)
    check("sending /btw opens the side panel at once, with the question and an answering mark", "지금 뭐 해?" in page.inner_text("#btw") and "답하는 중" in page.inner_text("#btw"))
    check("in the panel the question is mine and the answer the agent's, drawn as the talk draws them", page.locator("#btw .msg .av.me").count() == 1 and page.locator("#btw .msg .nm").all_inner_texts() == ["나", "기획자"])
    check("the talk stays beside the panel and holds no side question", page.is_visible("#thread") and "지금 뭐 해?" not in page.inner_text("#thread"))
    page.wait_for_function("/답하는 중… [2-9]초/.test(document.getElementById('btwbody').innerText)", timeout=6000)
    check("while the answer is made, the panel counts the seconds", True)
    Handler.btw[-1]["partial"] = "테스트를 돌리"
    Handler.btw_v = "b0"
    page.wait_for_function("document.getElementById('btwbody')?.innerText.includes('테스트를 돌리')", timeout=5000)
    check("the answer shows as it is written, still marked as being answered", "답하는 중" in page.inner_text("#btw"))
    secs = int(re.search(r"(\d+)초", page.inner_text("#btwbody")).group(1))
    check(f"C1: a live answer drawn from an older look keeps counting on, not back from 0 ({secs}s)", secs >= 2)
    Handler.btw[-1]["answer"] = "테스트를 돌리는 중"
    Handler.btw_v = "b1"
    page.wait_for_function("document.getElementById('btwbody')?.innerText.includes('테스트를 돌리는 중')", timeout=5000)
    check("the answer fills the panel in place when it comes", "답하는 중" not in page.inner_text("#btw"))
    page.click("#btw .x")
    page.wait_for_function("!document.getElementById('btw')", timeout=3000)
    check("the close button shuts the panel; the talk remains", page.is_visible("#thread") and Handler.btw == [])
    page.fill("textarea", "/btw 지금 뭐 해?")
    page.click("button.send")
    page.wait_for_selector("#btw .wait", timeout=3000)
    page.wait_for_timeout(1200)
    secs = int(re.search(r"(\d+)초", page.inner_text("#btwbody")).group(1))
    check(f"D2: the same question asked again after the panel was shut counts from 0, not from the first time ({secs}s)", secs <= 2)
    Handler.btw, Handler.btw_v = [], ""
    page.close()
    Handler.btw, Handler.btw_v = [{"time": "10:00", "agent": "기획자", "question": "폰에서 묻기", "answer": None}], ""
    ctx = browser.new_context(**PHONE)
    page = ctx.new_page()
    page.goto(origin + "/btw-page")
    box = page.locator("#btw").bounding_box()
    check("on a phone the side panel covers the screen", bool(box) and box["width"] >= 389 and box["height"] >= 800 and not page.is_visible("#thread"))
    ctx.close()
    Handler.btw = []
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.goto(origin + "/stale-page")
    for _ in range(50):  # the first live answer names a newer app.js: the tab loads the page again
        if Handler.stale_served >= 2:
            break
        page.wait_for_timeout(100)
    page.wait_for_load_state()
    page.wait_for_timeout(500)  # a second reload would show here
    check("a tab running the app.js of before a restart loads itself again, once", Handler.stale_served == 2 and page.locator("script[data-v]").get_attribute("data-v") == pages.JS_VERSION)
    page.close()


def topic_more(browser, origin):
    """An open topic shows its 5 latest sessions; past 5, a button shows them all, and what was chosen holds like the folds."""
    row = lambda i: {"id": f"m{i}", "channel": "general", "url": f"/side-m{i}", "title": f"세션 {i}", "status": "완료", "pending": [], "starred": False, "archived": False, "unread": False}
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    Handler.lines, Handler.version = ["메시지"], ""
    seen = lambda: page.locator('.side .tg[data-topic="general"] .subs a.sub:visible').count()
    button = '.side .tg[data-topic="general"] .showall'
    for n, want in ((4, 4), (5, 5), (6, 5)):
        Handler.side = pages.side([row(i) for i in range(n)], ["general"], "general", "m0")
        page.evaluate("localStorage.clear()") if n > 4 else None
        page.goto(origin + "/side")
        check(f"{n} sessions: {want} shown, the 'show all' button {'there' if n > 5 else 'absent'}", seen() == want and page.locator(button).count() == (n > 5))
    check("the sessions shown are the latest, in the order given", page.locator('.side .tg[data-topic="general"] .subs a.sub:visible').first.get_attribute("href") == "/side-m0" and not page.is_visible('.side a[href="/side-m5"]'))
    check("the button says how many there are", "6" in page.inner_text(button))
    page.click(button)
    check("'show all' shows every session and moves to no other page", seen() == 6 and page.evaluate("location.pathname") == "/side")
    Handler.side = pages.side([row(i) for i in range(7)], ["general"], "general", "m0")
    Handler.version = "9"
    page.wait_for_function("!!document.querySelector('.side a[href=\"/side-m6\"]')", timeout=6000)
    Handler.version = ""
    check("all shown holds when the live channel replaces the sidebar", seen() == 7)
    page.reload()
    check("all shown holds after a reload", seen() == 7)
    page.click(button)
    check("the button folds the list back to 5", seen() == 5)
    page.evaluate("localStorage.clear()")
    Handler.side = pages.side([row(i) for i in range(8)], ["general"], "general", "m7")
    page.goto(origin + "/side")
    check("the open session is shown even when it is past the 5 latest", page.is_visible('.side a[href="/side-m7"]'))
    Handler.side = ""
    page.close()


def side_pinned(browser, origin):
    """With many sessions the sidebar scrolls, yet settings and usage stay at its bottom left; 'show all' and 'archived' differ in colour from sessions."""
    row = lambda i, archived=False: {"id": f"p{i}", "channel": "general", "url": f"/side-p{i}", "title": f"세션 {i}", "status": "완료", "pending": [], "starred": False, "archived": archived, "unread": False}
    threads = [row(i) for i in range(40)] + [row(90, True)]
    saved = pages.USAGE
    pages.USAGE = "Claude Code: 주간 사용량: 전체 모델 10% · Fable 20% / Gemini: 주간 사용량: 45% · 초기화 12/11 14:03 KST / 5시간 사용량: 75% · 초기화 12/04 02:27 KST"
    Handler.side = pages.side(threads, [f"t{n}" for n in range(12)] + ["general"], "general", "p0")
    Handler.lines, Handler.version = ["메시지"], ""
    page = browser.new_page(viewport={"width": 1200, "height": 700})
    page.goto(origin + "/side")
    page.evaluate("document.querySelector('.sidescroll').scrollTop = 0")
    box = lambda sel: page.evaluate(f"(() => {{ const r = document.querySelector({sel!r}).getBoundingClientRect(); return {{x: r.x, y: r.y, w: r.width, h: r.height, b: r.bottom}}; }})()")
    side = box(".side")
    scrolls = page.evaluate("(() => { const s = document.querySelector('.sidescroll'); return s.scrollHeight > s.clientHeight + 200; })()")
    check("many sessions make the sidebar scroll", scrolls)
    list_box, dock_box = box(".sidescroll"), box(".sidedock")
    check("only the session list scrolls: its scroll area ends above the usage and settings", list_box["b"] <= dock_box["y"] + 1 and page.evaluate("getComputedStyle(document.querySelector('.side')).overflowY") == "hidden")
    for top in (0, 400, 100000):
        page.evaluate(f"document.querySelector('.sidescroll').scrollTop = {top}")
        gear, usage = box(".side a.settings"), box(".side .usage")
        check(f"scrolled to {top}: settings stay in the bottom left corner of the sidebar", gear["x"] < side["x"] + 40 and gear["y"] >= usage["y"] and abs(gear["b"] - side["b"]) < 20)  # the button is the last line of the usage block, at the bottom left
    page.evaluate("document.querySelector('.sidescroll').scrollTop = 0")
    color = lambda sel: page.evaluate(f"getComputedStyle(document.querySelector({sel!r})).color")
    session, done = color('.side a[href="/side-p1"]'), color(".side .tg .subs a.sub.bulk")
    check("'archived' is not the colour of a session", done != session)
    check("'show all' is not the colour of a session", color(".side .showall") != session)
    check("'show all' and 'archived' share one colour", color(".side .showall") == done)
    page.evaluate("document.querySelector('.sidescroll').scrollTop = 100000")
    bars = page.evaluate("[...document.querySelectorAll('.side .usage .ub')].map(b => [b.querySelector('.un').textContent, b.querySelector('b').textContent, b.querySelector('i').style.getPropertyValue('--used')])")
    check("the usage is one bar per window, Gemini's weekly 45% and 5-hour 75% filled to their share, named Gemini", bars == [["Claude 주간 사용량 (전체)", "10%", "10%"], ["Claude 주간 사용량 (Fable)", "20%", "20%"], ["Gemini 주간 사용량", "45%", "45%"], ["Gemini 5시간 사용량", "75%", "75%"]])
    sizes = page.evaluate("['.side .showall', '.side a.sub.bulk'].map(s => { const e = document.querySelector(s); const c = getComputedStyle(e); return [c.fontSize, c.color]; })")
    check("'show all' and 'archived' share one font size, and neither is the bright blue", sizes[0][0] == sizes[1][0] and sizes[0][1] == sizes[1][1] and sizes[0][1] != "rgb(138, 180, 248)")
    shot = os.environ.get("SIDE_SHOT")
    if shot:
        page.screenshot(path=shot, clip={"x": 0, "y": 0, "width": 340, "height": 700})
    pages.USAGE, Handler.side = saved, ""
    page.close()


def lead_live(browser, origin):
    """The lead streams its answer in #thread with no #working block, open code fences rendered, and stop/cut buttons active."""
    user_entry = {"speaker": "사용자", "text": "코드를 짜 줘", "summary": "코드를 짜 줘", "targets": [], "kind": "지시", "time": "2026-12-04 10:00"}
    lead_done = {"speaker": "기획자", "text": "초안\n\n```py\nx = 1\ny = 2\n```\n끝", "summary": "초안", "targets": [], "kind": "최종 응답", "time": "2026-12-04 10:01"}
    Handler.lead_entries = [user_entry]
    Handler.lead_view = {"live": {"기획자": "초안\n\n```py\nx = 1\n"}, "status": {"기획자": "작성 중..."}, "files": []}
    Handler.lead_v = ""
    for size, label in (({"width": 1200, "height": 700}, "desktop"), ({"width": 412, "height": 800}, "phone")):
        ctx = browser.new_context(**(PHONE if label == "phone" else {"viewport": size}))
        page = ctx.new_page()
        Handler.lead_entries = [user_entry]
        Handler.lead_view = {"live": {"기획자": "초안\n\n```py\nx = 1\n"}, "status": {"기획자": "작성 중..."}, "files": []}
        Handler.lead_v = ""
        page.goto(origin + "/lead-live")
        page.wait_for_selector("#thread")
        check(f"{label}: #working is empty while only the lead works", page.inner_html("#working") == "" and "기획자" not in page.inner_text("#working") and "작업 중" not in page.inner_text("#working"))
        check(f"{label}: lead's live answer is visible in #thread with open code block", page.is_visible("#thread .msg.live") and "x = 1" in page.inner_text("#thread .msg.live pre.code"))
        check(f"{label}: stop and cut are visible and send is hidden when textarea is empty", page.is_visible(".composer .stop") and not page.is_visible(".composer .send") and page.is_visible(".composer .cut"))
        if label == "desktop":
            page.fill(".composer textarea", "새 지시")
            check("typing switches stop hidden and send visible", not page.is_visible(".composer .stop") and page.is_visible(".composer .send"))
            page.fill(".composer textarea", "")
            check("clearing textarea brings stop back", page.is_visible(".composer .stop") and not page.is_visible(".composer .send"))
            page.evaluate("window.m0Node = document.querySelector('#thread [data-k=\"m0\"]')")
            Handler.lead_view = {"live": {"기획자": "초안\n\n```py\nx = 1\ny = 2\n"}, "status": {"기획자": "작성 중..."}, "files": []}
            Handler.lead_v = "l1"
            page.wait_for_function("document.querySelector('#thread .msg.live pre.code')?.textContent.includes('y = 2')", timeout=5000)
            check("live answer updates in place without replacing earlier messages and stays scrolled to bottom",
                  page.evaluate("window.m0Node === document.querySelector('#thread [data-k=\"m0\"]')")
                  and "x = 1\ny = 2" in page.inner_text("#thread .msg.live pre.code")
                  and page.evaluate("(() => { const b = document.getElementById('thread'); return b.scrollHeight - b.scrollTop - b.clientHeight < 5; })()"))
            Handler.lead_entries = [user_entry, lead_done]
            Handler.lead_view = {"live": {}, "status": {}, "files": []}
            Handler.lead_v = "l2"
            page.wait_for_function("!document.querySelector('#thread .msg.live') && document.querySelector('#thread [data-k=\"m1\"]')", timeout=5000)
            check("when lead finishes, live message disappears, finished message appears, and send button returns",
                  page.locator("#thread .msg.live").count() == 0
                  and "끝" in page.inner_text('#thread [data-k="m1"]')
                  and page.is_visible(".composer .send") and not page.is_visible(".composer .stop") and not page.is_visible(".composer .cut"))
        page.close()
        ctx.close()
    Handler.lead_entries, Handler.lead_view, Handler.lead_v = [], {}, ""


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        scroll_on_send(browser, origin)
        scroll_on_receive(browser, origin)
        new_session_focus(browser, origin)
        app_badge(browser, origin)
        settings(browser, origin)
        working_box(browser, origin)
        chat_width(browser, origin)
        no_sidebar(browser, origin)
        clock_skew(browser, origin)
        lead_live(browser, origin)
        stop_button(browser, origin)
        answer_buttons(browser, origin)
        work_card_width(browser, origin)
        sidebar_marks(browser, origin)
        search_marks(browser, origin)
        dictation(browser, origin)
        mobile(browser, origin)
        phone(browser, origin)
        drafts(browser, origin)
        folds(browser, origin)
        topic_more(browser, origin)
        side_pinned(browser, origin)
        message_menu(browser, origin)
        side_menu(browser, origin)
        phone_press(browser, origin)
        btw_panel(browser, origin)
        browser.close()
    stalled_view()
    server.shutdown()
    print(f"{len(failed)} failed" if failed else "all passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
