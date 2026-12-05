"""Login: a password set from the command line, a session cookie, and no address beyond 127.0.0.1 without a password.

Run: python3 tests/test_auth.py   (starts real servers on 127.0.0.1)
"""

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

SRC = Path(__file__).resolve().parent.parent
FAILED = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def request(port, method, path, body=None, cookie=None, origin=True):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        if origin:
            headers["Origin"] = f"http://127.0.0.1:{port}"
    if cookie:
        headers["Cookie"] = cookie
    conn.request(method, path, body=urlencode(body).encode() if body is not None else None, headers=headers)
    res = conn.getresponse()
    return res.status, dict(res.getheaders()), res.read().decode(errors="replace")


class Server:
    def __init__(self, env, *args):
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, "-m", "agent_dashboard", "serve", "--port", str(self.port), *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def wait(self):
        for _ in range(100):
            if self.proc.poll() is not None:
                return False
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return True
            except OSError:
                time.sleep(0.2)
        return False

    def stop(self):
        self.proc.kill()
        return self.proc.communicate()[0]


def late_tailscale(tmp, data, env):
    """At boot the dashboard can start before tailscaled has an address: it has to pick the address up later."""
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.2", 0))  # stands in for the Tailscale address; macOS has no such loopback address
    except OSError:
        return
    if os.name == "nt":
        return  # the stand-in for the tailscale command is a shell script
    bin_dir, up = tmp / "bin", tmp / "tailscale-up"
    bin_dir.mkdir()
    status = json.dumps({"Self": {"DNSName": "box.tail0000.ts.net."}})
    (bin_dir / "tailscale").write_text(f"#!/bin/sh\n[ -f '{up}' ] || exit 1\nif [ \"$1\" = ip ]; then echo 127.0.0.2; else echo '{status}'; fi\n")
    (bin_dir / "tailscale").chmod(0o755)
    env = {**env, "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}"}
    (data / "config.yaml").write_text("tailscale_retry_sec: 0.2\n")

    def named(port):
        try:
            conn = http.client.HTTPConnection("127.0.0.2", port, timeout=2)
            conn.request("GET", "/", headers={"Host": f"box.tail0000.ts.net:{port}"})
            return conn.getresponse().status
        except OSError:
            return None

    server = Server(env)
    try:
        started = server.wait()
        check("without a Tailscale address at start, 127.0.0.1 is served at once", started and named(server.port) is None)
        up.touch()
        answer = None
        for _ in range(50):
            answer = named(server.port)
            if answer:
                break
            time.sleep(0.2)
        check("an address that appears later is served, under the tailnet name, behind the login", answer == 303)
        check("127.0.0.1 keeps working after the late address", request(server.port, "GET", "/")[0] == 303)
    finally:
        out = server.stop()
    check("the late address is written to the log", f"http://127.0.0.2:{server.port}" in out)

    up.unlink()
    (data / "config.yaml").write_text("tailscale_retry_sec: 0.1\ntailscale_wait_sec: 0.5\n")
    server = Server(env)
    try:
        started = server.wait()
        time.sleep(1.5)
        check("with no address at all the wait ends and 127.0.0.1 stays", started and request(server.port, "GET", "/")[0] == 303)
    finally:
        out = server.stop()
    check("the end of the wait is written to the log", "no Tailscale address after 0.5 s" in out)
    (data / "config.yaml").unlink()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-auth-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    data = tmp / "data"
    env = {**os.environ, "AGENT_DASHBOARD_HOME": str(data), "PYTHONPATH": str(SRC)}
    data.mkdir()
    (data / "settings.json").write_text(json.dumps({"setup_done": True}))  # past the first-run page (tests/test_setup.py)
    try:
        refused = subprocess.run([sys.executable, "-m", "agent_dashboard", "serve", "--port", str(free_port()), "--host", "0.0.0.0"], env=env, capture_output=True, text=True, timeout=30)
        check("without a password, binding beyond 127.0.0.1 is refused at start", refused.returncode != 0 and "password" in (refused.stdout + refused.stderr).lower())

        local = Server(env)
        try:
            check("without a password the server starts on 127.0.0.1", local.wait())
            check("without a password no login is asked on 127.0.0.1", request(local.port, "GET", "/")[0] == 200)
        finally:
            out = local.stop()
        check("without a password only 127.0.0.1 is served, and the start line says why", "127.0.0.1" in out and "password" in out.lower() and not re.search(r"http://(?!127\.0\.0\.1)\d", out))

        short = subprocess.run([sys.executable, "-m", "agent_dashboard", "password"], env=env, input="abc\n", capture_output=True, text=True, timeout=30)
        check("a too short password is refused", short.returncode != 0 and not (data / "auth.json").exists())
        done = subprocess.run([sys.executable, "-m", "agent_dashboard", "password"], env=env, input="correct horse battery\n", capture_output=True, text=True, timeout=30)
        stored = (data / "auth.json").read_text() if (data / "auth.json").exists() else ""
        check("the password command stores a hash, never the password", done.returncode == 0 and "scrypt" in stored and "correct horse" not in stored)
        if os.name != "nt":
            check("the password file is readable by its owner only", (data / "auth.json").stat().st_mode & 0o077 == 0)

        storm = """
import threading
from agent_dashboard import auth
results = []
def go():
    results.append(auth.attempt("10.0.0.9", "wrong guess"))
threads = [threading.Thread(target=go) for _ in range(40)]
[t.start() for t in threads]
[t.join() for t in threads]
print(results.count("wrong"), results.count("blocked"), auth.attempt("10.0.0.9", "correct horse battery"))
"""
        out = subprocess.run([sys.executable, "-c", storm], env=env, capture_output=True, text=True, timeout=120).stdout.split()
        check("H3: forty wrong passwords at once count as forty: at most five are checked, the rest wait", out[:2] == ["5", "35"] and out[2] == "blocked")
        odd = subprocess.run([sys.executable, "-c", "from agent_dashboard import auth; print(auth.valid('ad_session=1.x.\u00e9\u00e9'))"], env=env, capture_output=True, text=True)
        check("L1: a cookie with odd characters is no session, not an error", odd.returncode == 0 and odd.stdout.strip() == "False")

        server = Server(env)
        try:
            check("with a password the server starts", server.wait())
            port = server.port
            code, headers, _ = request(port, "GET", "/t/x/y?m=1")
            check("a page without a session goes to the login, keeping where it was going", code == 303 and headers.get("Location") == "/login?next=%2Ft%2Fx%2Fy%3Fm%3D1")
            check("data without a session is refused", request(port, "GET", "/commands")[0] == 401 and request(port, "GET", "/app.js")[0] == 401)
            code, _, page = request(port, "GET", "/login")
            check("the login page is served without a session", code == 200 and 'type="password"' in page)
            check("the app manifest and icons load without a session", request(port, "GET", "/manifest.webmanifest")[0] == 200 and request(port, "GET", "/icon-192.png")[0] == 200)
            try:
                big = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                big.request("POST", "/login", body=b"password=" + b"x" * 3_000_000, headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/x-www-form-urlencoded"})
                refused_big = big.getresponse().status
            except OSError as exc:
                refused_big = type(exc).__name__
            check("a refused post with a large body still gets its 403, not a broken connection", refused_big == 403)
            import psutil

            def post_raw(path, size, origin=True):
                try:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/x-www-form-urlencoded"}
                    if origin:
                        headers["Origin"] = f"http://127.0.0.1:{port}"
                    c.request("POST", path, body=b"x" * size, headers=headers)
                    return c.getresponse().status
                except OSError as exc:
                    return type(exc).__name__

            server_process = psutil.Process(server.proc.pid)
            before = server_process.memory_info().rss
            answer = post_raw("/topic", 60_000_000)  # Origin set as a script can: no session
            grown = (server_process.memory_info().rss - before) / 1e6
            check(f"Z1: a 60 MB post without a session is refused without being held in memory (grew {grown:.0f} MB)", answer == 401 and grown < 20)
            check("Z1: a login form larger than 64 KB is refused", post_raw("/login", 200_000) in (400, 403, 413))
            check("a login posted from another site is refused", request(port, "POST", "/login", {"password": "correct horse battery"}, origin=False)[0] == 403)
            code, headers, page = request(port, "POST", "/login", {"password": "wrong", "next": "/"})
            check("a wrong password is refused without a cookie", code == 401 and "Set-Cookie" not in headers and 'type="password"' in page)
            code, headers, _ = request(port, "POST", "/login", {"password": "correct horse battery", "next": "/c/general"})
            cookie = headers.get("Set-Cookie", "")
            check("the right password sets a session cookie and goes on", code == 303 and headers.get("Location") == "/c/general" and cookie.startswith("ad_session="))
            check("the session cookie is HttpOnly and SameSite", "HttpOnly" in cookie and "SameSite=Lax" in cookie)
            session = cookie.split(";")[0]
            check("with the session the pages load", request(port, "GET", "/", cookie=session)[0] == 200)
            forged = session[:-4] + ("AAAA" if not session.endswith("AAAA") else "BBBB")
            check("a changed cookie is no session", request(port, "GET", "/", cookie=forged)[0] == 303)
            code, headers, _ = request(port, "POST", "/login", {"password": "correct horse battery", "next": "//evil.example.com/x"})
            check("next never leads to another site", code == 303 and headers.get("Location") == "/")
            code, headers, _ = request(port, "POST", "/logout", {}, cookie=session)
            check("logging out clears the cookie", code == 303 and "Max-Age=0" in headers.get("Set-Cookie", ""))
            for _ in range(5):
                request(port, "POST", "/login", {"password": "nope"})
            check("after five wrong passwords the login waits, even for the right one", request(port, "POST", "/login", {"password": "correct horse battery"})[0] == 429)
        finally:
            server.stop()

        again = subprocess.run([sys.executable, "-m", "agent_dashboard", "password"], env=env, input="another long password\n", capture_output=True, text=True, timeout=30)
        server = Server(env)
        try:
            server.wait()
            check("a new password ends the old sessions", again.returncode == 0 and request(server.port, "GET", "/", cookie=session)[0] == 303)
        finally:
            server.stop()

        good = (data / "auth.json").read_text()
        (data / "auth.json").write_text(good[: len(good) // 2])
        broken = Server(env)
        try:
            broken.wait()
            check("H4: a damaged auth.json keeps everything behind the login", request(broken.port, "GET", "/")[0] == 303 and request(broken.port, "POST", "/login", {"password": "another long password"})[0] in (401, 503))
        finally:
            broken.stop()
        refused = subprocess.run([sys.executable, "-m", "agent_dashboard", "serve", "--port", str(free_port()), "--host", "0.0.0.0"], env=env, capture_output=True, text=True, timeout=30)
        check("H4: a damaged auth.json does not open other addresses either", refused.returncode != 0)
        (data / "auth.json").write_text(good)

        late_tailscale(tmp, data, env)

        wide = Server(env, "--host", "0.0.0.0")
        try:
            started = wide.wait()
            check("with a password, binding to every address is allowed", started)
            answer = request(wide.port, "GET", "/")[0] if started else None
            check("on every address a page still needs the login", answer == 303)
        except OSError as exc:
            check(f"on every address a page still needs the login ({type(exc).__name__})", False)
            started = False
        finally:
            out = wide.stop()
        if not started:
            print("server output:\n" + out[-1500:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
