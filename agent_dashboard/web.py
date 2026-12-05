"""Web workplace for the agents: topics, sessions, talking to the agents and answering what they ask.

Run:  agent-dashboard serve
web_engine.py runs the agents, board.py draws the pages, this file is the HTTP server between them.
Sessions started in Slack are shown read-only: their agent sessions live in the Slack bot.
Without a password (agent-dashboard password) it listens on 127.0.0.1 only and asks no login. With one it also
listens on the Tailscale address (or the --host addresses), and every page needs the session cookie (auth.py).
"""

import asyncio
import json
import mimetypes
import re
import socket
import socketserver
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import access
from . import activity
from . import auth
from . import roles
from . import setup
from . import setup_pages
from .i18n import t
from . import artifacts
from . import board
from . import engine as core
from . import memory
from . import pages
from . import push
from . import skills
from .slack import slack_import
from . import web_manage as manage
from . import web_engine as engine
from . import store
from .store import AGENTS, CFG, PKG, EFFORTS, LOG_DIR, STATE

PORT = int(CFG.get("board_port", 8787))
TAILSCALE_WAIT = float(CFG.get("tailscale_wait_sec", 120))  # how long a start without a Tailscale address keeps asking for one
TAILSCALE_RETRY = float(CFG.get("tailscale_retry_sec", 3))
MAX_BODY = 64 * 1024 * 1024  # bytes of one posted form, attachments included
OPEN_BODY = 64 * 1024  # bytes of a form posted without a session: the login and the first setup
CHUNK = 64 * 1024  # bytes read at a time from a body that is dropped
THREAD_PATH = re.compile(r"/t/([^/]+)/([^/]+)(/live|/flow|/say|/stop|/act|/set|/compact|/rename|/archive|/dismiss|/reopen|/star|/move|/branch|/edit|/btw-close|/raw|/file/\d+(?:/page/\d+)?)?")
TOPIC_PATH = re.compile(r"/c/([^/]+)(/delete|/rename|/shift|/memory|/memory-delete|/instructions)?")
INLINE = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")  # shown in the browser; the rest is downloaded
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; manifest-src 'self'; connect-src 'self'; img-src 'self'; frame-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"
PDF_CSP = "default-src 'self' 'unsafe-inline' data: blob:; form-action 'none'; base-uri 'none'"  # a PDF is no page: sent as application/pdf with nosniff
LIVE_WAIT, LIVE_STEP = 25, 0.3  # seconds a browser's question "anything new?" is held, and how often the answer is looked up
POSTED = ("/say", "/stop", "/act", "/set", "/compact", "/rename", "/archive", "/dismiss", "/reopen", "/star", "/move", "/branch", "/edit", "/btw-close")  # actions of a session that change something
IMPORTED = {}  # 'last': what the last import from Slack did, for its page
PUSH_PAGES = {  # path -> (code, data, content type): what the installed app and its notifications need
    "/manifest.webmanifest": lambda: (200, json.dumps(push.MANIFEST, ensure_ascii=False), "application/manifest+json; charset=utf-8"),
    "/sw.js": lambda: (200, push.WORKER, "text/javascript; charset=utf-8"),
    "/icon-192.png": lambda: (200, push.icon(192), "image/png"),
    "/icon-512.png": lambda: (200, push.icon(512), "image/png"),
    "/push/key": lambda: (200, json.dumps({"key": push.PUBLIC_KEY if push.ready() else ""}), "application/json; charset=utf-8"),
}
LOOP = None  # the event loop the agents run on; HTTP requests arrive on other threads
USAGE_EVERY = 300  # seconds between usage checks: each one starts a Claude Code process (no model call, a few seconds)


async def refresh_usage():
    """Ask once, as /usage does, and keep the words for the corner of the sidebar."""
    pages.USAGE = await core.cmd_usage()


STATUS = {}  # claude command -> (when, what setup.claude_status() said) once a login was seen: /settings opens with it at once
STATUS_FRESH = 60  # seconds an answer is shown without asking again behind the page


async def look_at_claude():
    """Ask setup.claude_status() and keep the answer while it says logged in; anything else is asked again by the next page."""
    command = tuple(store.claude_cmd())
    status = await setup.claude_status()
    if status["logged_in"] is True:
        STATUS[command] = (time.time(), status)
    else:
        STATUS.pop(command, None)
    return status


def claude_status():
    """The status for a settings page: the kept answer at once (renewed behind the page when old), else asked now."""
    kept = STATUS.get(tuple(store.claude_cmd()))
    if not kept:
        return on_loop(look_at_claude(), setup.VERSION_TIMEOUT + setup.LOGIN_TIMEOUT + 5)
    when, status = kept
    if time.time() - when >= STATUS_FRESH:
        STATUS[tuple(store.claude_cmd())] = (time.time(), status)  # one asker at a time
        asyncio.run_coroutine_threadsafe(look_at_claude(), LOOP)
    return status


async def watch_usage():
    while True:
        await refresh_usage()
        await asyncio.sleep(USAGE_EVERY)


def on_loop(coro, wait=10):
    return asyncio.run_coroutine_threadsafe(coro, LOOP).result(wait)


def parse_form(content_type, body):
    """(fields, files) of a posted form. fields: name -> list of values; files: (name, bytes) of the non-empty uploads."""
    if not content_type.startswith("multipart/form-data"):
        fields = parse_qs(body.decode(errors="replace"), keep_blank_values=True)
        return {key: [v.replace("\r\n", "\n").strip() for v in values] for key, values in fields.items()}, []
    boundary = re.search(r'boundary="?([^";]+)', content_type)
    fields, files = {}, []
    for chunk in body.split(b"--" + boundary.group(1).encode())[1:] if boundary else []:
        if chunk.startswith(b"--"):  # the closing mark
            break
        head, _, data = chunk.partition(b"\r\n\r\n")
        data, head = data.removesuffix(b"\r\n"), head.decode("utf-8", "replace")  # browsers send names as raw UTF-8
        name, filename = re.search(r'[; ]name="([^"]*)"', head), re.search(r'filename="([^"]*)"', head)
        if name and not filename:
            fields.setdefault(name.group(1), []).append(data.decode(errors="replace").replace("\r\n", "\n").strip())
        elif filename and filename.group(1) and data:
            files.append((filename.group(1), data))
    return fields, files


class Server(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse DNS lookup HTTPServer.server_bind makes for its name: for 0.0.0.0 it can
    stall the start for a long time (seen on macOS), and the name is never used here."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    public = False  # True on the listener the tunnel points to: there every request needs a valid login token
    hosts = set()  # Host header values that are this server: a page of another site cannot reach it through DNS tricks
    any_host = False  # bound to 0.0.0.0 or ::, so any name may reach it
    PUBLIC_PATHS = {"/login", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png"}  # served without a session
    BEFORE_SETUP = {"/setup", "/app.js", "/sw.js", "/push/key", *PUBLIC_PATHS}  # served before the first setup is done

    def log_message(self, *args):
        pass

    def send(self, code, data, kind="text/html; charset=utf-8", location=None, download=None, csp=CSP, cookie=None):
        data = data.encode() if isinstance(data, str) else data
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if location:
            self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download)}")
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):  # the browser left, as it does when a page is swapped during a long poll
            pass

    def ours(self):
        """True for a request this listener serves: addressed to one of its names and, on the public door, let in by the login."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        if not self.public:
            return host in self.hosts or (self.any_host and auth.required())  # bound to every address: the session cookie guards it
        email, why = access.judge(self.headers.get(access.HEADER) or "") if host in self.hosts else (None, f"공개 주소가 아닌 이름: {access.short(host)}")
        if why:  # the reason, never the token: without it a refused login cannot be told from an attack
            print(f"public door refused {self.command} {urlsplit(self.path).path[:60]!r}: {why}", flush=True)
        return email is not None

    def signed_in(self):
        """True when no password is set (127.0.0.1 only) or the request carries a valid session cookie."""
        return not auth.required() or auth.valid(self.headers.get("Cookie"))

    def to_login(self, url):
        """A page goes to the login form; data and actions are refused."""
        if self.command == "GET" and url.path not in ("/app.js", "/commands", "/sw.js", "/push/key") and "/live" not in url.path:
            return self.send(303, "", location=auth.login_location(url.path + (f"?{url.query}" if url.query else "")))
        return self.send(401, "login required", "text/plain; charset=utf-8")

    def login(self, fields=None):
        """GET: the form. POST: check the password, set the cookie and go on to where the user was going."""
        one = lambda key: ((fields or {}).get(key) or [""])[0]
        target = auth.safe_next(one("next") if fields is not None else (parse_qs(urlsplit(self.path).query).get("next") or ["/"])[0])
        if fields is None:
            return self.send(200, pages.render_login(target))
        # Through the tunnel every request comes from 127.0.0.1: there the visitor's address is the one Cloudflare gives.
        address = (self.headers.get("CF-Connecting-IP") or self.client_address[0]) if self.public else self.client_address[0]
        outcome = auth.attempt(address, one("password"))
        if outcome == "blocked":
            return self.send(429, pages.render_login(target, t("비밀번호를 여러 번 틀림. 몇 분 뒤 다시 시도할 것.")))
        if outcome == "wrong":
            return self.send(401, pages.render_login(target, t("비밀번호가 맞지 않음.")))
        return self.send(303, "", location=target, cookie=auth.cookie(auth.new_session(), secure=self.public))

    def setup_page(self, fields=None):
        """/setup (first run only) and /settings. GET shows the form; POST checks and saves it."""
        first = urlsplit(self.path).path == "/setup"
        if first and store.SETUP_DONE:
            return self.send(303, "", location="/settings") if fields is None else self.send(403, "forbidden")
        status = claude_status()
        pages.SLACK_IMPORT = slack_import.available()
        side = "" if first else pages.side(self.threads(), engine.topics())  # the form in the right-hand pane, the sidebar to go elsewhere
        if fields is None:
            return self.send(200, setup_pages.render(status, first, side=side))
        errors = setup.check(fields, first)
        if errors:
            return self.send(400, setup_pages.render(status, first, errors, fields, side))
        signed = setup.save(fields, first)
        STATUS.clear()
        session = auth.cookie(auth.new_session(), secure=self.public) if signed else None
        return self.send(303, "", location="/" if first else "/settings", cookie=session)

    def roles_page(self, fields=None):
        """/roles: the agents and their form. POST /roles saves one; POST /roles/<name>/delete removes one."""
        path = unquote(urlsplit(self.path).path)
        pages.SLACK_IMPORT = slack_import.available()
        if fields is None:
            editing = (parse_qs(urlsplit(self.path).query).get("edit") or [None])[0]
            return self.send(200, setup_pages.render_roles(editing if editing in AGENTS else None, side=pages.side(self.threads(), engine.topics())))
        if path.startswith("/roles/") and path.endswith("/delete"):
            name = path[len("/roles/") : -len("/delete")]
            if name not in AGENTS:
                return self.send(404, "not found")
            if roles.delete_error(name):
                return self.send(400, setup_pages.render_roles(None, [t(roles.delete_error(name))], side=pages.side(self.threads(), engine.topics())))
            roles.delete_agent(name)
            return self.send(303, "", location="/roles")
        one = lambda key: (fields.get(key) or [""])[0].strip()
        editing = one("original") if one("original") in AGENTS else None
        name = editing or one("name")
        errors = [] if editing else [t(e) for e in [roles.name_error(name)] if e]
        if not one("prompt"):
            errors.append(t("역할 설명이 비어 있음."))
        elif len(one("prompt")) > roles.PROMPT_LIMIT:
            errors.append(t("역할 설명이 너무 김."))
        if one("model") and not store.MODEL_RE.fullmatch(one("model")):
            errors.append(t("모델 이름으로 쓸 수 없음: {value}", value=one("model")))
        if errors:
            return self.send(400, setup_pages.render_roles(editing, errors, fields, pages.side(self.threads(), engine.topics())))
        roles.save_role(name, fields.get("tools") or [], one("model") or None, bool(one("final")), one("prompt"))
        return self.send(303, "", location="/roles")

    def thread(self):
        """(thread or None, action) for a /t/topic/file path."""
        match = THREAD_PATH.fullmatch(unquote(urlsplit(self.path).path))
        if not match:
            return None, None
        return board.find(match.group(1), match.group(2), engine.web_threads(), engine.asking(), engine.meta()), match.group(3)

    def topic(self):
        """(existing topic or None, action) for a /c/topic path."""
        match = TOPIC_PATH.fullmatch(unquote(urlsplit(self.path).path))
        name = match.group(1) if match else None
        return (name if name in engine.topics() else None), (match.group(2) if match else None)

    def threads(self):
        return board.scan(web=engine.web_threads(), asking=engine.asking(), meta=engine.meta())

    def topic_page(self, name, notes=()):
        slack = len(engine.slack_logs(name))
        self.send(200, pages.render_settings(name, self.threads(), engine.topics(), list(AGENTS), core.members_of(name), STATE["cwd"].get(name), store.DEFAULT_CWD, slack, notes, memory.items(name), memory.instructions(name)))

    def send_file(self, found, number, framed=False):
        """A file an agent uploaded in this session, by its number in the session's list. No path comes from the request.

        framed: an HTML file asked for by the preview frame. It is sent as a page, under a policy that keeps it
        in an origin of its own and lets it load nothing. Any other way an HTML file is a download.
        """
        files = engine.view(found["id"])["files"]
        info = files[number] if number < len(files) else None
        if info is None or not Path(info["path"]).is_file():
            return self.send(404, "not found")
        data = Path(info["path"]).read_bytes()
        if framed and info["kind"] == artifacts.HTML:
            return self.send(200, data, "text/html; charset=utf-8", csp=artifacts.HTML_CSP)
        kind = mimetypes.guess_type(info["name"])[0] or "application/octet-stream"
        policy = PDF_CSP if kind == "application/pdf" else CSP  # the browser's own PDF viewer needs room the pages' policy does not give
        self.send(200, data, kind if kind in INLINE else "application/octet-stream", download=None if kind in INLINE else info["name"], csp=policy)

    def send_pdf_page(self, found, number, page):
        """One page of a PDF an agent uploaded, drawn as a PNG for a phone. No path comes from the request."""
        files = engine.view(found["id"])["files"]
        info = files[number] if number < len(files) else None
        data = artifacts.pdf_page_png(info["path"], page) if info and info["kind"] == artifacts.PDF and Path(info["path"]).is_file() else None
        if data is None:
            return self.send(404, "not found")
        self.send(200, data, "image/png")

    def import_page(self):
        """What bringing the Slack bot's sessions over would do, and what the last run did."""
        planned = slack_import.plan()
        self.send(200, pages.render_import(self.threads(), engine.topics(), slack_import.summary(planned), planned["settings"], planned["unmatched"], IMPORTED.get("last")))

    def skills_page(self, edit="", notes=(), draft=None):
        found = skills.read(edit) if edit else None
        made = [(name, skills.read(name)[0]) for name in skills.made()]
        page = pages.render_skills(self.threads(), engine.topics(), made, (edit, *found) if found else None, notes, draft)
        self.send(200, page)

    def post_skill(self, path, one):
        """Make, change or remove a skill made here. The name is checked in skills.py before any path is built from it."""
        name = unquote(path[len("/skills/"):]).removesuffix("/delete") if path != "/skills" else one("name")
        if path.endswith("/delete"):
            note = skills.remove(name)
            return self.skills_page(notes=[note]) if note else self.send(303, "", location="/skills")
        if not skills.CACHE["names"]:  # the names a new skill must not take are known only once the list was read
            asyncio.run_coroutine_threadsafe(skills.refresh(), LOOP).result(70)
        note = skills.save(name, one("desc"), one("body"), new=path == "/skills")
        if note:
            return self.skills_page(name if path != "/skills" else "", [note], (name, one("desc"), one("body")))
        self.send(303, "", location="/skills")

    def home(self, query):
        """The pages at '/': the inbox, a topic, the search, or the sidebar alone for a narrow screen."""
        names, threads = engine.topics(), self.threads()
        one = lambda key: (query.get(key) or [""])[0].strip()
        if one("q") or one("search"):
            return self.send(200, pages.render_search(threads, names, one("q"), board.search(threads, one("q")) if one("q") else []))
        if one("topic") in names:
            return self.send(200, pages.render_topic(one("topic"), threads, names, core.members_of(one("topic")), bool(one("archived"))))
        at = tuple(one("at").rsplit(":", 1)) if ":" in one("at") else None
        self.send(200, pages.render_inbox(threads, names, at, "home" if one("home") else "inbox"))

    def do_GET(self):
        if not self.ours():
            return self.send(403, "forbidden")
        url = urlsplit(self.path)
        if url.path == "/login":
            return self.login()
        if url.path not in self.PUBLIC_PATHS and not self.signed_in():
            return self.to_login(url)
        if not store.SETUP_DONE and url.path not in self.BEFORE_SETUP:
            return self.send(303, "", location="/setup")
        if url.path in ("/setup", "/settings"):
            return self.setup_page()
        if url.path == "/roles":
            return self.roles_page()
        pages.LABELS = dict(engine.G["names"])
        pages.SLACK_IMPORT = slack_import.available()
        query = parse_qs(url.query)
        one = lambda key, default="": (query.get(key) or [default])[0]
        if url.path == "/":
            return self.home(query)
        if url.path == "/commands":  # what the input box offers after "/" and "@"
            if skills.stale():
                asyncio.run_coroutine_threadsafe(skills.refresh(), LOOP).result(70) if not skills.CACHE["names"] else LOOP.call_soon_threadsafe(asyncio.ensure_future, skills.refresh())
            return self.send(200, json.dumps({"commands": skills.catalog(), "agents": [*AGENTS, "all" if store.LANG == "en" else "모두"]}, ensure_ascii=False), "application/json; charset=utf-8")
        if url.path == "/skills":
            return self.skills_page(one("edit"))
        if url.path == "/import":
            return self.import_page() if slack_import.available() else self.send(404, "not found")
        if url.path in PUSH_PAGES:  # on the public door too, behind the login checked in ours()
            return self.send(*PUSH_PAGES[url.path]())
        if url.path == "/app.js":
            return self.send(200, (PKG / "app.js").read_text(encoding="utf-8"), "text/javascript; charset=utf-8")
        name, action = self.topic()
        if name and action is None:
            return self.topic_page(name)
        found, action = self.thread()
        if not found or action in POSTED:
            return self.send(404, "not found")
        opened = int(one("m")) if one("m").isdigit() else None
        if action is None:
            self.seen(found)
            view = engine.view(found["id"])
            shown = view["files"][int(one("f"))] if one("f").isdigit() and int(one("f")) < len(view["files"]) else None
            text = artifacts.preview_text(shown["path"]) if shown and shown["kind"] in (artifacts.MARKDOWN, artifacts.TEXT) else None
            shown = {**shown, "pages": artifacts.pdf_pages(shown["path"])} if shown and shown["kind"] == artifacts.PDF else shown
            page = pages.render_session(found, self.threads(), engine.topics(), view, one("tab", "talk"), store.models(), EFFORTS, one("answer") or None, opened, shown, text)
            self.digest(found)
            return self.send(200, page)
        if action == "/raw":  # a message's original as written, for the menu's copy (app.js)
            if opened is None or opened >= len(found["entries"]):
                return self.send(404, "not found")
            entry = found["entries"][opened]
            return self.send(200, activity.without_halt(entry["text"]) if entry["speaker"] == board.USER else entry["text"], "text/plain; charset=utf-8")
        if action == "/flow":
            return self.send(200, json.dumps(board.flow(found), ensure_ascii=False), "application/json; charset=utf-8")
        if "/page/" in action:
            number, page = (int(part) for part in action[6:].split("/page/"))
            return self.send_pdf_page(found, number, page)
        if action.startswith("/file/"):
            return self.send_file(found, int(action[6:]), bool(one("frame")))
        self.live(found, one("v"), set(one("h").split(",")), opened, one("seen") == "1", one("back") == "1")

    def stamp(self, found):
        """What a session's page depends on, cheap to look up: the files' times and what the engine holds in memory."""
        tid, log = found["id"], LOG_DIR / found["channel"] / f'{found["stem"]}.md'
        files = [(p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None for p in (log, log.with_name(log.name + ".trace"))]
        view, kept = engine.view(tid), engine.G
        cards = [(ts, card["blocks"], card["note"]) for ts, card in view["cards"]]
        marks = [kept[key].get(tid) for key in ("closed", "dismissed", "targeted", "titles", "auto_titles", "digests")]
        return repr((files, view["live"], view["status"], view["summary"], view["queued"], view["compacting"], cards, view["notes"], view["btw"], core.busy(tid), marks, view["files"], view["replying"]))

    def digest(self, found):
        """The earlier replies of a session looked at that have no digest yet (older ones, or a reply that just stopped being the last) get one, off this request's way."""
        texts = board.undigested(found)
        if texts:
            LOOP.call_soon_threadsafe(engine.digest_replies, found["id"], texts)

    def seen(self, found, close=True):
        """The user looks at a session: mark it seen. close: the session was opened or came back in view, so its notification
        is closed on every browser too, off this request's way (a page that merely stays in view may have nobody in front of it)."""
        on_loop(engine.mark_seen(found["id"], len(found["entries"])))  # state changes on the loop, not on this HTTP thread
        if close:
            badge = lambda: board.app_badge([t for t in self.threads() if t["web"]])
            threading.Thread(target=push.clear, args=(found["id"], badge), daemon=True).start()

    def live(self, found, have, hashes, opened, looked=False, back=False):
        """The changing parts of a session. Held until they differ from the version the browser has, or LIVE_WAIT passes.

        The session is read and drawn again only when its stamp moves. Parts the browser already holds
        (hashes) are sent as their hash alone. looked: the page is in view, so what it gets is seen. back: it has just come back in view.
        """
        end, mark, version, items = time.monotonic() + (LIVE_WAIT if have else 0), None, have, []
        while True:
            now = self.stamp(found)
            if now != mark:
                found = board.find(found["channel"], found["stem"], engine.web_threads(), engine.asking(), engine.meta()) if mark else found
                if not found:
                    return self.send(404, "not found")
                mark, view = now, engine.view(found["id"])
                items = [(key, pages.part_hash(key, part), part) for key, part in pages.talk_items(found, view, opened)]
                self.digest(found)
                extra = {"dock": pages.dock(found), "working": pages.working(found, view), "status": pages.status_label(found), "title": pages.tab_title(found), "heading": found["title"], "need": found["status"] == board.WAITING, "btw": pages.btw_items(view["btw"]), "js": pages.JS_VERSION}
                version = pages.digest("".join(h for _, h, _ in items) + json.dumps(extra, ensure_ascii=False))
            if version != have or time.monotonic() >= end:
                break
            time.sleep(LIVE_STEP)
        data = {"v": version, "items": [[key, h, None if h in hashes else part] for key, h, part in items], **extra}
        if looked:
            self.seen(found, close=back)
        data["now"] = time.time()  # the server's clock, outside the version: the page counts elapsed time against it, not against its own clock
        data["side"] = pages.side(self.threads(), engine.topics(), found["channel"], found["id"])
        if not have:  # the first look: the whole talk, for a browser that holds nothing yet
            data["html"] = "".join(part for _, _, part in items)
        self.send(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def discard(self, size):
        """Read and drop a body in small pieces: never held in memory, and the client still gets the answer (closing on
        unread data resets the connection). A body over MAX_BODY is not read at all: the connection is closed."""
        if not 0 < size <= MAX_BODY:
            self.close_connection = True
            return
        while size > 0:
            chunk = self.rfile.read(min(size, CHUNK))
            if not chunk:
                break
            size -= len(chunk)

    def form(self, limit):
        """(fields, files) of a posted form, or None when the request does not come from one of this server's own pages
        or its body is over limit."""
        origin = urlsplit(self.headers.get("Origin") or "")
        size = int(self.headers.get("Content-Length") or 0)
        if not self.ours() or origin.netloc != self.headers.get("Host") or not 0 <= size <= limit:  # the stop button posts an empty form
            self.discard(size)
            return None
        return parse_form(self.headers.get("Content-Type") or "", self.rfile.read(size))

    def do_POST(self):
        if not (self.headers.get("Content-Length") or "0").isdigit():
            return self.send(400, "bad request")
        path = urlsplit(self.path).path
        signed = self.signed_in()
        # Without a session only the login, the logout and the first setup take a body, and a small one: nothing larger is
        # read into memory before the session is checked.
        if not signed and not (path in ("/login", "/logout") or (path == "/setup" and not store.SETUP_DONE)):
            self.discard(int(self.headers.get("Content-Length")))
            return self.to_login(urlsplit(self.path))
        posted = self.form(MAX_BODY if signed else OPEN_BODY)
        if posted is None:
            return self.send(403, "forbidden")
        fields, files = posted
        if path == "/login":
            return self.login(fields)
        if path == "/logout":
            return self.send(303, "", location="/login" if auth.required() else "/", cookie=auth.cookie("", secure=self.public, clear=True))
        if not self.signed_in():
            return self.to_login(urlsplit(self.path))
        if path in ("/setup", "/settings"):
            return self.setup_page(fields)
        if path == "/roles" or path.startswith("/roles/"):
            return self.roles_page(fields)
        pages.LABELS = dict(engine.G["names"])
        pages.SLACK_IMPORT = slack_import.available()
        one = lambda key: (fields.get(key) or [""])[0]
        text = ("/plan " if one("plan") and one("text") else "") + one("text")
        if path == "/new":
            if one("channel") not in engine.topics() or not one("text") or engine.is_command(one("text")):
                return self.send(400, "bad request")
            thread = f"{time.time():.6f}"
            on_loop(engine.submit(thread, one("channel"), text, files))
            return self.send(303, "", location=f"/t/{quote(one('channel'))}/{quote(engine.log_path(one('channel'), thread).stem)}")
        if path in ("/push/subscribe", "/push/unsubscribe"):
            return self.post_push(path, one)
        if path == "/skills" or path.startswith("/skills/"):
            return self.post_skill(path, one)
        if path == "/import" and slack_import.available():
            IMPORTED["last"] = on_loop(slack_import.run())
            return self.send(303, "", location="/import")
        if path == "/order":  # the topics as the user dragged them
            on_loop(engine.set_order(fields.get("topic") or []))
            return self.send(303, "", location="/")
        if path == "/topic":
            if not on_loop(engine.create_topic(one("name"))):
                return self.send(400, "bad request")
            return self.send(303, "", location=f"/?topic={quote(one('name'))}")
        name, action = self.topic()
        if name:
            return self.post_topic(name, action, fields, one)
        found, action = self.thread()
        if found and action in ("/rename", "/archive"):  # kept by this workplace: these work for Slack's sessions too
            on_loop(engine.set_title(found["id"], one("title")) if action == "/rename" else engine.set_archived(found["id"], bool(one("keep"))))
            return self.send(303, "", location=found["url"] + "?tab=set")
        if found and action == "/star":
            on_loop(manage.star(found["id"], bool(one("on"))))
            return self.send(303, "", location=found["url"])
        if found and action == "/move":  # dropped on another topic in the sidebar
            note, moved = on_loop(manage.move(found["id"], one("topic")))
            if not moved:
                return self.send(409, note, "text/plain; charset=utf-8")
            if note:
                engine.note(found["id"], note)
            return self.send(303, "", location=f"/t/{quote(one('topic'))}/{quote(found['stem'])}")
        asked = next((item for item in found["pending"] if item.get("key") and item["key"] == one("answers")), None) if found else None
        if found and action == "/dismiss":
            if asked:
                on_loop(engine.dismiss(found["id"], asked["key"]))
            return self.send(303, "", location="/" if one("back") == "/" else found["url"])
        if found and action == "/reopen":
            on_loop(engine.reopen(found["id"], one("answers")))
            return self.send(303, "", location=found["url"])
        if found and found["web"] and action == "/btw-close":
            on_loop(engine.close_btw(found["id"]))
            return self.send(303, "", location=found["url"])
        if not found or not found["web"] or action not in ("/say", "/stop", "/act", "/set", "/compact", "/branch", "/edit"):  # Slack's threads are read-only here
            return self.send(404, "not found")
        if action in ("/branch", "/edit"):
            return self.rewind(found, action, one)
        said = one("choice") or one("text")
        if action == "/say" and asked and said:  # an answer to one question: the question is looked up here, not taken from the form
            target = f"@{asked['speaker']} " if asked["speaker"].split("#")[0] in AGENTS else ""
            text = ("/plan " if one("plan") else "") + f'{target}' + t('"{question}" 질문의 답: {answer}', question=asked["question"], answer=said)
        picks = [(item, one(f"pick|{item['key']}")) for item in found["pending"] if item.get("key")] if action == "/say" and not asked else []
        picks = [(item, value) for item, value in picks if value]
        if picks:  # the choices marked on the questions, all sent as one message
            text = "\n".join(f'{"@" + item["speaker"] + " " if item["speaker"].split("#")[0] in AGENTS else ""}{t('"{question}" 질문의 답: {answer}', question=item["question"], answer=value)}' for item, value in picks)
        answered = [asked["key"]] if asked else [item["key"] for item, _ in picks]
        if action == "/stop":
            on_loop(engine.stop(found["id"]))
        elif action == "/act":
            checks = {key.split("|", 1)[1]: values for key, values in fields.items() if key.startswith("check|")}
            on_loop(engine.press(found["id"], one("card"), one("press"), checks))
        elif action == "/set":
            on_loop(engine.set_options(found["id"], one("model"), one("effort")))
        elif action == "/compact":
            on_loop(engine.compact(found["id"], found["channel"], one("agent")))
        elif text and one("interrupt") and not asked and not skills.kind(text.removeprefix("/plan ")):  # a '/command' or '/skill' runs beside the work, as it always did
            on_loop(engine.interrupt(found["id"], found["channel"], text, files))
        elif text:
            on_loop(engine.submit(found["id"], found["channel"], text, files, answered or None))
        self.send(303, "", location="/" if one("back") == "/" else found["url"])

    def rewind(self, found, action, one):
        """A new session from one message (/branch), or one message of mine changed in place, dropping what came after it (/edit)."""
        index = int(one("index")) if one("index").isdigit() else -1
        if not 0 <= index < len(found["entries"]):
            return self.send(400, "bad request")
        if action == "/branch":
            thread = on_loop(manage.branch(found["id"], found["channel"], index))
            if thread is None:
                return self.send(409, manage.MISMATCH, "text/plain; charset=utf-8")
            return self.send(303, "", location=f"/t/{quote(found['channel'])}/{quote(engine.log_path(found['channel'], thread).stem)}")
        if found["entries"][index]["speaker"] != engine.USER or not one("text") or engine.is_command(one("text")):  # parse_form strips: blanks only are no text
            return self.send(400, "bad request")
        if one("was") != pages.digest(found["entries"][index]["text"]):  # the page showed another message at that place: an old page, another tab
            return self.send(409, t("화면이 낡았음. 새로 고친 뒤 다시 수정할 것."), "text/plain; charset=utf-8")
        note = on_loop(manage.edit(found["id"], found["channel"], index, one("text")), manage.EDIT_WAIT)
        return self.send(409, note, "text/plain; charset=utf-8") if note else self.send(303, "", location=found["url"])

    def post_push(self, path, one):
        """Keep or forget the push subscription of a browser. form() already checked the login and the Origin."""
        if path == "/push/subscribe" and not push.add(one("sub")):
            return self.send(400, "bad request")
        if path == "/push/unsubscribe":
            push.remove(one("endpoint"))
        self.send(204, "")

    def post_topic(self, name, action, fields, one):
        if action == "/rename":
            note = on_loop(manage.rename_topic(name, one("label")))
            pages.LABELS = dict(engine.G["names"])
            return self.topic_page(name, [note]) if note else self.send(303, "", location=f"/c/{quote(name)}")
        if action == "/shift":
            on_loop(manage.shift_topic(name, one("to") == "up"))
            return self.send(303, "", location=f"/c/{quote(name)}")
        if action == "/instructions":
            memory.set_instructions(name, one("text"))
            return self.send(303, "", location=f"/c/{quote(name)}")
        if action == "/memory":
            return self.send(303, "", location=f"/c/{quote(name)}") if memory.save(name, one("name"), one("text")) else self.send(400, "bad request")
        if action == "/memory-delete":
            ok = one("confirm") == "1" and memory.delete(name, one("name"))
            return self.send(303, "", location=f"/c/{quote(name)}") if ok else self.send(400, "bad request")
        if action == "/delete":
            if one("confirm") != name:
                return self.send(400, "bad request")
            note = on_loop(engine.delete_topic(name))
            return self.topic_page(name, [note]) if note else self.send(303, "", location="/")
        notes = on_loop(engine.set_topic(name, fields.get("agents") or [], one("cwd")))
        return self.topic_page(name, notes) if notes else self.send(303, "", location=f"/c/{quote(name)}")


def tailscale(*args):
    try:
        return subprocess.run(["tailscale", *args], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def tailscale_names():
    """(IPv4 address or None, DNS names of this machine in the tailnet)."""
    address = (tailscale("ip", "-4").split() or [None])[0]
    try:
        name = json.loads(tailscale("status", "--json"))["Self"]["DNSName"].rstrip(".")
    except (ValueError, KeyError, TypeError):
        name = ""
    return address, [name, name.split(".")[0]] if name else []


class Public(Handler):
    """The same pages for requests that come through the tunnel: only for the public name, only with a valid login token."""

    public = True
    hosts = {access.HOST}


async def serve(addresses, port=PORT, names=(), public_port=None):
    """Start the approval socket and one HTTP server per address, each in its own thread, on the running event loop.

    The private listeners answer to the machine's own names and need no login. When the public door is
    configured, one more listener on 127.0.0.1 answers to the public name alone, and only with a login token.
    """
    global LOOP
    LOOP = asyncio.get_running_loop()
    await engine.start()
    Handler.hosts = {*addresses, *names, "localhost", socket.gethostname()}
    Handler.any_host = any(auth.wildcard(a) for a in addresses)
    servers = [Server((address, port), Handler) for address in addresses]
    if access.ready():
        Public.hosts = {access.HOST}
        servers.append(Server(("127.0.0.1", access.PORT if public_port is None else public_port), Public))
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return servers


async def serve_late(servers, port):
    """At boot Tailscale may not have its address yet: ask again for a while, and serve the address once it is there."""
    deadline = time.monotonic() + TAILSCALE_WAIT
    while time.monotonic() < deadline:
        await asyncio.sleep(TAILSCALE_RETRY)
        addresses, names, _ = await asyncio.to_thread(addresses_to_serve, ())
        for address in addresses[1:]:  # the first is 127.0.0.1, served from the start
            try:
                server = Server((address, port), Handler)
            except OSError:  # reported by Tailscale, not yet on the interface
                continue
            Handler.hosts = {*Handler.hosts, address, *names}
            threading.Thread(target=server.serve_forever, daemon=True).start()
            servers.append(server)
            print(f"web also on http://{address}:{port}", flush=True)
            return
    print(f"no Tailscale address after {TAILSCALE_WAIT:g} s: restart to try again", flush=True)


def watched():
    """The sessions for the push watcher: as the pages see them, with the ids of the cards that wait for a click."""
    cards = {}
    for ts, card in list(engine.CARDS.items()):
        cards.setdefault(card["thread"], []).append(ts)
    return [{**t, "card_ids": cards.get(t["id"], [])} for t in board.scan(web=engine.web_threads(), asking=engine.asking(), meta=engine.meta())]


def addresses_to_serve(hosts):
    """(addresses, names, note). Without a password only 127.0.0.1; asking for more is an error (ValueError)."""
    wide = [h for h in hosts if not auth.loopback(h)]
    if auth.broken():
        if wide:
            raise ValueError(f"refusing to listen on {', '.join(wide)}: {auth.FILE} is damaged; set a new password with 'agent-dashboard password'")
        return ["127.0.0.1"], [], f"only ({auth.FILE} is damaged: run 'agent-dashboard password')"
    if not auth.required():
        if wide:
            raise ValueError(f"refusing to listen on {', '.join(wide)} without a password: set one with 'agent-dashboard password' first")
        return ["127.0.0.1"], [], "only (no password set: run 'agent-dashboard password' to listen beyond 127.0.0.1)"
    if hosts:
        return list(dict.fromkeys(hosts)), [], ""
    address, names = tailscale_names()
    return ["127.0.0.1", *([address] if address else [])], names, "" if address else "only (no Tailscale address)"


async def main(port=PORT, hosts=()):
    addresses, names, note = addresses_to_serve(hosts)
    push.ensure_keys()
    servers = await serve(addresses, port=port, names=names)
    if not hosts and len(addresses) == 1 and auth.required():
        asyncio.create_task(serve_late(servers, port))
    asyncio.create_task(push.watch(watched, lambda: set(engine.G["imported"])))
    asyncio.create_task(watch_usage())
    asyncio.create_task(look_at_claude())  # so the first look at /settings does not wait for it
    print("web on " + " and ".join(f"http://{a}:{port}" for a in addresses) + (f" {note}" if note else ""), flush=True)
    print(f"public door for {access.HOST} on 127.0.0.1:{access.PORT}, login required" if access.ready() else "public door closed (config.yaml: public)", flush=True)
    await asyncio.Event().wait()

