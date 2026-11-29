"""Password login for the web workplace: a scrypt hash in auth.json and a signed session cookie.

Without a password the server listens on 127.0.0.1 only and asks no login. With one, every page needs the
session cookie. A new password makes a new signing key, which ends every session signed with the old one.
"""

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from urllib.parse import quote

from .store import BASE, write_private

FILE = BASE / "auth.json"
COOKIE = "ad_session"
SESSION_DAYS = 30
MIN_LENGTH = 8
SCRYPT = {"n": 2**14, "r": 8, "p": 1}  # about 16 MB and a few tens of ms per check
FAIL_LIMIT, FAIL_WINDOW = 5, 300  # wrong passwords from one address, and the seconds they are counted for
FAILS = {}  # address -> times of its recent wrong passwords
LOCK = threading.Lock()
CHECKS = threading.BoundedSemaphore(2)  # scrypt checks at once (16 MB each)
CHECK_WAIT = 10  # seconds a login waits for a free check before it is refused


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


CACHE = {"stamp": None, "data": {}}  # auth.json is read again only when it changed: every request asks


BROKEN = {"broken": True}  # auth.json is there but cannot be read: locked, never open


def load():
    """What auth.json holds; {} when there is none; BROKEN when it is there but unreadable or damaged."""
    try:
        stat = FILE.stat()
    except FileNotFoundError:
        return {}
    except OSError:
        return BROKEN
    stamp = (stat.st_mtime_ns, stat.st_size)
    if stamp != CACHE["stamp"]:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            ok = isinstance(data, dict) and isinstance(data.get("hash"), str) and isinstance(data.get("secret"), str)
        except (OSError, ValueError):
            ok = False
        CACHE.update(stamp=stamp, data=data if ok else BROKEN)
        if not ok:
            print(f"{FILE} is damaged: the dashboard stays locked and no password is accepted until you set a new one with 'agent-dashboard password'.", flush=True)
    return CACHE["data"]


def broken():
    return load() is BROKEN


def required():
    """True once a password is set, and while auth.json is damaged."""
    data = load()
    return data is BROKEN or bool(data.get("hash"))


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${_b64(salt)}${_b64(digest)}"


def check_password(password, stored):
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=_unb64(salt), dklen=32, n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got, _unb64(digest))
    except (ValueError, TypeError):
        return False


def set_password(password):
    """Store the hash and a fresh signing key. Raises ValueError for a password too short."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"password must be at least {MIN_LENGTH} characters")
    data = {"hash": hash_password(password), "secret": secrets.token_urlsafe(32)}
    write_private(FILE, json.dumps(data))


def _sign(payload, secret):
    return _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())


def new_session(now=None):
    """Cookie value: expiry.nonce.signature."""
    expires = int((now or time.time()) + SESSION_DAYS * 86400)
    payload = f"{expires}.{secrets.token_urlsafe(12)}"
    return f"{payload}.{_sign(payload, load()['secret'])}"


def valid(cookie_header, now=None):
    """True when the Cookie header holds a session signed with the current key and not expired."""
    secret = load().get("secret")
    if not secret:
        return False
    for part in (cookie_header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name != COOKIE:
            continue
        payload, _, mark = value.rpartition(".")
        expires = payload.split(".")[0]
        if mark and expires.isdigit() and hmac.compare_digest(mark.encode(), _sign(payload, secret).encode()) and int(expires) > (now or time.time()):
            return True
    return False


def cookie(value, secure=False, clear=False):
    """Set-Cookie header value. secure only where the browser reaches us over https (the public door)."""
    age = 0 if clear else SESSION_DAYS * 86400
    return f"{COOKIE}={'' if clear else value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")


def blocked(address, now=None):
    """True while an address has used up its wrong passwords."""
    now = now or time.time()
    with LOCK:
        recent = [t for t in FAILS.get(address, []) if now - t < FAIL_WINDOW]
        FAILS[address] = recent
        return len(recent) >= FAIL_LIMIT


def attempt(address, password, now=None):
    """Check a password from an address: 'ok', 'wrong' or 'blocked'. A right password clears the count.

    The try is counted before the slow check, under the lock: requests sent at once cannot all pass the limit.
    At most CHECKS checks run at a time, so a flood of logins cannot take the memory scrypt needs.
    """
    now = now or time.time()
    with LOCK:
        recent = [t for t in FAILS.get(address, []) if now - t < FAIL_WINDOW]
        if len(recent) >= FAIL_LIMIT:
            FAILS[address] = recent
            return "blocked"
        FAILS[address] = [*recent, now]
    if not CHECKS.acquire(timeout=CHECK_WAIT):
        return "blocked"
    try:
        ok = check_password(password, load().get("hash") or "")
    finally:
        CHECKS.release()
    if ok:
        with LOCK:
            FAILS.pop(address, None)
        return "ok"
    return "wrong"


def safe_next(target):
    """A path on this site to go on to after the login; anything else goes home."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target or any(c < " " for c in target):
        return "/"
    return target


def login_location(path):
    return f"/login?next={quote(path, safe='')}"


def loopback(address):
    return address in ("127.0.0.1", "::1", "localhost") or address.startswith("127.")


def wildcard(address):
    return address in ("0.0.0.0", "::", "")
