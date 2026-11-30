"""Web push for the web workplace: a phone or PC that installed the page is told when a session waits or is done.

Subscriptions (what a browser hands over when the user taps "알림 켜기") are kept in push_subscriptions.json.
A watcher compares the status of every web session with what it saw last time and sends one push per change
to 입력 대기 or 완료. The VAPID keys are read from the environment or from the file `env` in the data folder:
VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY (both base64url) and VAPID_SUBJECT. ensure_keys() makes them on the first start.
"""

import asyncio
import base64
import json
import math
import os
import re
import struct
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor

from . import board
from . import redact
from .store import BASE, write_private
from .i18n import t

FILE = BASE / "push_subscriptions.json"
POLL_SEC = 2  # how often the statuses are compared
TTL = 6 * 3600  # seconds a push service keeps a push for a phone that is off or asleep
SEND_TIMEOUT = 5  # seconds one push service may take; the browsers are served at the same time
MAX_SUBS = 20  # browsers kept: more is a flood, not a household
APPLE = "web.push.apple.com"  # Safari: gets no close push
HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", APPLE}  # the push services of Chrome, Firefox, Safari
HOST_ENDS = (".notify.windows.com",)  # Edge
ENDPOINT = re.compile(r"https://([a-z0-9.-]+)(?::443)?/[A-Za-z0-9_\-./~%?=&+:]*")  # no userinfo, no backslash, no other port: nothing else is ever called
B64 = re.compile(r"[A-Za-z0-9_-]{1,512}={0,2}")
LAST: dict[str, tuple] = {}  # session id -> (status, number of entries, keys of what waits) at the last look
SEEN = {"first": True}  # True until the first look has been made
SHOWN: dict[str, str] = {}  # session id -> address of a notification pushed and not yet closed
LOCK = threading.Lock()


def read_env(path=BASE / "env"):
    found = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip().startswith("VAPID_"):  # the other lines are Slack's tokens: not read here
                found[key.strip()] = value.strip().strip("\"'")
    except OSError:
        pass
    return found


_env = read_env()
PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY") or _env.get("VAPID_PUBLIC_KEY", "")
PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY") or _env.get("VAPID_PRIVATE_KEY", "")
SUBJECT = os.environ.get("VAPID_SUBJECT") or _env.get("VAPID_SUBJECT") or "https://localhost"


def ready():
    return bool(PUBLIC_KEY and PRIVATE_KEY)


def ensure_keys(path=BASE / "env"):
    """Make a VAPID key pair on the first start and keep it in the env file (owner-only). Returns True when keys are there."""
    global PUBLIC_KEY, PRIVATE_KEY
    if ready():
        return True
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:  # comes with pywebpush; without it there are no notifications at all
        return False
    key = ec.generate_private_key(ec.SECP256R1())
    b64 = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    private = b64(key.private_numbers().private_value.to_bytes(32, "big"))
    public = b64(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    kept = [line for line in (path.read_text(encoding="utf-8").splitlines() if path.exists() else []) if not line.strip().startswith(("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY"))]
    write_private(path, "\n".join([*kept, f"VAPID_PUBLIC_KEY={public}", f"VAPID_PRIVATE_KEY={private}"]) + "\n")
    PUBLIC_KEY, PRIVATE_KEY = public, private
    return True


def subs():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save(items):
    write_private(FILE, json.dumps(items))


def valid(sub):
    """True for what a browser's PushSubscription looks like, and only for an https endpoint of a known push service."""
    if not isinstance(sub, dict) or not isinstance(sub.get("endpoint"), str) or not isinstance(sub.get("keys"), dict):
        return False
    found = ENDPOINT.fullmatch(sub["endpoint"])
    known = found and (found.group(1) in HOSTS or found.group(1).endswith(HOST_ENDS))
    return bool(known) and len(sub["endpoint"]) <= 1024 and all(isinstance(sub["keys"].get(k), str) and B64.fullmatch(sub["keys"][k]) for k in ("p256dh", "auth"))


def add(text):
    """Keep a subscription sent as JSON. False when it is refused."""
    try:
        sub = json.loads(text)
    except ValueError:
        return False
    if not valid(sub):
        return False
    one = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}}
    with LOCK:
        kept = [s for s in subs() if s["endpoint"] != one["endpoint"]]
        if len(kept) >= MAX_SUBS:
            return False
        save([*kept, one])
    return True


def reset():
    """Forget what was seen: the next look only learns."""
    LAST.clear()
    SHOWN.clear()
    SEEN["first"] = True


def remove(endpoint):
    with LOCK:
        save([s for s in subs() if s["endpoint"] != endpoint])


def deliver(sub, payload):
    """Send one push through pywebpush; returns the HTTP status of the push service (0 when it cannot be reached)."""
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    try:
        key = Vapid.from_raw(PRIVATE_KEY.encode())
        return webpush(sub, payload, vapid_private_key=key, vapid_claims={"sub": SUBJECT}, ttl=TTL, timeout=SEND_TIMEOUT).status_code
    except WebPushException as err:
        return err.response.status_code if err.response is not None else 0
    except Exception as err:  # a push that cannot be sent must not stop the watcher
        print(f"push failed: {type(err).__name__}", flush=True)
        return 0


SENDER = deliver  # replaced in tests


def send(payload, found=None):
    """One payload to every browser (or to found), sent at the same time. A subscription reported as gone (404, 410) is deleted."""
    found = subs() if found is None else found
    with ThreadPoolExecutor(max_workers=max(1, len(found))) as pool:
        for sub, code in zip(found, pool.map(lambda one: SENDER(one, payload), found)):
            if code in (404, 410):
                remove(sub["endpoint"])


def notify(thread, badge=0):
    """One push about a session to every browser, through send().

    badge: what the app icon shows, from board.app_badge: a number, "dot" or 0.
    """
    send(json.dumps({"title": t(thread["status"]), "body": redact.redact(thread["title"]), "url": thread["url"], "badge": badge}, ensure_ascii=False))


def clear(thread_id, badge):
    """The user has seen a session: close its notification on every browser but Safari's. One close push per notification pushed,
    none otherwise, since Chrome may show a notice of its own for pushes that show nothing; Safari drops a subscription after a
    few of them, so an iPhone closes a notification only when the session is opened there. A close push that cannot be delivered
    is not sent again. badge: a function giving what the app icon shows, called only when a close push goes out."""
    with LOCK:
        url = SHOWN.pop(thread_id, None)
    if url is not None and ready():
        send(json.dumps({"close": url, "badge": badge()}), [s for s in subs() if ENDPOINT.fullmatch(s["endpoint"]).group(1) != APPLE])


def look_of(thread):
    return (thread["status"], len(thread.get("entries", ())), frozenset([item.get("key") or item.get("question") for item in thread.get("pending", ())] + [f"card:{ts}" for ts in thread.get("card_ids", ())]))


def worth_a_push(thread, before):
    """True when the session asks the user something it did not ask before: a question or a card. Replies alone are marked unread, not pushed."""
    return thread["status"] == board.WAITING and bool(look_of(thread)[2] - before[2])


def poll(threads, quiet=()):
    """Compare the web sessions with the last look and push each session that has something new, once.

    The first look only learns. A session first seen later started after that look: it counts as running before,
    unless it is in quiet (brought over from Slack: finished work, not news). A session missing from a look keeps its memory.
    """
    first, SEEN["first"] = SEEN["first"], False
    changed = []
    for thread in (each for each in threads if each["web"]):
        before = LAST.get(thread["id"]) or (None if thread["id"] in quiet else (board.RUNNING, 0, frozenset()))
        if before and not first and worth_a_push(thread, before):
            changed.append(thread)
        LAST[thread["id"]] = look_of(thread)
    badge = board.app_badge([t for t in threads if t["web"]])
    for thread in changed if ready() else []:
        with LOCK:
            SHOWN[thread["id"]] = thread["url"]  # before sending: a session seen while the push is on its way is closed too
        notify(thread, badge)


async def watch(look, quiet=lambda: ()):
    """Look at the sessions every POLL_SEC seconds. look() returns the threads as board.scan does; quiet() the ids that never push on first sight."""
    while True:
        try:
            await asyncio.to_thread(lambda: poll(look(), quiet()))
        except Exception as err:  # keep watching whatever one look did
            print(f"push watch failed: {type(err).__name__}: {err}", flush=True)
        await asyncio.sleep(POLL_SEC)


def _box(x0, y0, x1, y1, r):
    """Signed distance to a rounded box, with its bounds: negative inside."""
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    def dist(x, y):
        qx, qy = abs(x - cx) - hx, abs(y - cy) - hy
        return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r
    return dist, (x0, y0, x1, y1)


def _disc(cx, cy, r):
    return lambda x, y: math.hypot(x - cx, y - cy) - r, (cx - r, cy - r, cx + r, cy + r)


def _triangle(*points):
    edges = list(zip(points, points[1:] + points[:1]))
    def dist(x, y):
        near, sides = math.inf, set()
        for (ax, ay), (bx, by) in edges:
            ex, ey = bx - ax, by - ay
            t = min(max(((x - ax) * ex + (y - ay) * ey) / (ex * ex + ey * ey), 0), 1)
            near = min(near, math.hypot(x - ax - t * ex, y - ay - t * ey))
            sides.add(ex * (y - ay) - ey * (x - ax) > 0)
        return -near if len(sides) == 1 else near
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return dist, (min(xs), min(ys), max(xs), max(ys))


BLUE, PALE, WHITE = (0x25, 0x63, 0xEB), (0x9D, 0xBA, 0xF6), (0xFF, 0xFF, 0xFF)
ICON = [  # two speech bubbles in a 512 square, painted in order; all inside the central 80% so a round mask keeps them
    (_box(112, 128, 348, 288, 48), PALE), (_triangle((150, 270), (150, 330), (205, 280)), PALE),
    (_box(168, 210, 404, 370, 48), WHITE), (_triangle((366, 352), (366, 410), (312, 362)), WHITE),
    (_disc(230, 290, 20), BLUE), (_disc(286, 290, 20), BLUE), (_disc(342, 290, 20), BLUE),
]


def icon(size):
    """A PNG of the app icon: a pale speech bubble behind a white one with three dots. Built here so no binary file is kept."""
    k = size / 512
    pixels = [list(BLUE) * size for _ in range(size)]
    for (dist, (x0, y0, x1, y1)), colour in ICON:
        for y in range(max(int(y0 * k) - 1, 0), min(int(y1 * k) + 2, size)):
            row = pixels[y]
            for x in range(max(int(x0 * k) - 1, 0), min(int(x1 * k) + 2, size)):
                cover = min(max(0.5 - dist((x + 0.5) / k, (y + 0.5) / k) * k, 0), 1)  # a pixel-wide soft edge
                for c in range(3) if cover else ():
                    row[x * 3 + c] += (colour[c] - row[x * 3 + c]) * cover
    rows = [b"\x00" + bytes(round(v) for v in row) for row in pixels]
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")


MANIFEST = {
    "name": t("에이전트 작업 창구"), "short_name": t("에이전트"), "start_url": "/", "scope": "/", "display": "standalone",
    "background_color": "#ffffff", "theme_color": "#2563eb",
    "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any"} for n in (192, 512)],
}
WORKER = """self.addEventListener("install", (event) => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("push", (event) => {
  const data = event.data ? event.data.json() : {};
  const badge = !("badge" in data && self.navigator.setAppBadge) ? Promise.resolve() : data.badge === "dot" ? self.navigator.setAppBadge() : data.badge ? self.navigator.setAppBadge(data.badge) : self.navigator.clearAppBadge();
  const shown = data.close ? self.registration.getNotifications({ tag: data.close }).then((list) => list.forEach((n) => n.close()))  // seen on some device: gone here too
    : self.registration.showNotification(data.title || "Agents", {
      body: data.body || "", tag: data.url || "agents", renotify: true, icon: "/icon-192.png", data: { url: data.url || "/" },
    });
  event.waitUntil(Promise.all([badge.catch(() => {}), shown]));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(event.notification.data.url, self.location.origin).href;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((open) => {
    const mine = open.find((w) => w.url.startsWith(self.location.origin));
    const opened = () => self.clients.openWindow(url);  // a window this worker does not control cannot be navigated
    return mine ? mine.navigate(url).then((w) => (w ? w.focus() : opened()), opened) : opened();
  }));
});
"""
