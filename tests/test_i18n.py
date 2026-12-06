"""English install: every page of a session's life shows no Korean. Korean install: the same pages are in Korean.

Run: python3 tests/test_i18n.py   (starts real servers on 127.0.0.1 with a fake claude that answers in English)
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
from urllib.parse import urlencode, urlsplit

SRC = Path(__file__).resolve().parent.parent
FAILED = []
HANGUL = re.compile(r"[가-힣]+")

FAKE = r'''import json, sys
args = sys.argv[1:]
if "--version" in args:
    print("2.1.0 (Claude Code)"); sys.exit(0)
prompt = sys.stdin.read()
if "--json-schema" in args:
    schema = json.loads(args[args.index("--json-schema") + 1])
    if "title" in schema.get("properties", {}):
        print(json.dumps({"type": "result", "result": "", "structured_output": {"title": "Release plan"}})); sys.exit(0)
    names = schema["properties"]["agents"]["items"]["enum"]
    print(json.dumps({"type": "result", "result": "", "structured_output": {"agents": names[:1]}})); sys.exit(0)
if "--output-format" in args and args[args.index("--output-format") + 1] == "json":
    print(json.dumps({"type": "result", "result": "- writing the plan", "is_error": False})); sys.exit(0)
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s1", "slash_commands": [], "skills": [], "plugins": []}), flush=True)
reply = "The plan is ready.\n\n```\nmake release\n```\n\napi_key = abcd1234secret\n\nShould I start now?\n\nASK: Start now? | yes | no"
print(json.dumps({"type": "result", "result": reply, "session_id": "s1", "is_error": False}), flush=True)
'''


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fake_claude(folder):
    script = folder / "fake_claude.py"
    script.write_text(FAKE)
    if os.name == "nt":
        launcher = folder / "claude.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
    else:
        launcher = folder / "claude"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return launcher


class Web:
    def __init__(self, env):
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, "-m", "agent_dashboard", "serve", "--port", str(self.port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(150):
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.2)
        raise SystemExit(self.proc.communicate()[0])

    def go(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None:
            headers |= {"Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://127.0.0.1:{self.port}"}
        conn.request(method, path, body=urlencode(body).encode() if body is not None else None, headers=headers)
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), res.read().decode(errors="replace")

    def stop(self):
        self.proc.kill()
        return self.proc.communicate()[0]


def life_of_a_session(web, language):
    """Set up, make a topic and a session, let the agent answer, and return {page name: html}."""
    web.go("POST", "/setup", {"claude_bin": "", "cwd": "", "language": language, "bundle": language})
    web.go("POST", "/topic", {"name": "general"})
    code, headers, _ = web.go("POST", "/new", {"channel": "general", "text": "Plan the release @all"})
    session = urlsplit(headers.get("Location", "")).path
    for _ in range(100):  # until the agents have answered and nothing runs
        page = web.go("GET", session)[2]
        if "Start now?" in page and 'class="working"' not in page:
            break
        time.sleep(0.2)
    paths = {
        "inbox": "/", "home": "/?home=1", "topic": "/?topic=general", "topic settings": "/c/general", "search": "/?q=release",
        "session": session, "flow": session + "?tab=flow", "files": session + "?tab=files", "session settings": session + "?tab=set",
        "skills": "/skills", "settings": "/settings", "roles": "/roles",
    }
    return {name: web.go("GET", path)[2] for name, path in paths.items()}, session


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-i18n-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    try:
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        fake_claude(bin_dir)
        for language in ("en", "ko"):
            home = tmp / language
            (home / "home").mkdir(parents=True)
            env = {**os.environ, "AGENT_DASHBOARD_HOME": str(home / "data"), "HOME": str(home / "home"), "USERPROFILE": str(home / "home"), "PYTHONPATH": str(SRC), "AGENT_DASHBOARD_CLAUDE_ENGINE": "cli",  # the fake claude speaks claude -p, not the SDK protocol
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
            web = Web(env)
            try:
                pages, session = life_of_a_session(web, language)
                check(f"{language}: the agent answered in the session", "Start now?" in pages["session"])
                if language == "en":
                    for name, page in pages.items():
                        found = sorted(set(HANGUL.findall(page)))
                        check(f"en: no Korean on the {name} page" + (f" (found {found[:8]})" if found else ""), not found and "<html" in page)
                    check("M5: without a Slack bot's state there is no import page and no link to it", 'href="/import"' not in pages["inbox"] and web.go("GET", "/import")[0] == 404)
                    check("en: the page tells app.js its English words", 'data-t="{&quot;' in pages["inbox"] and 'lang="en"' in pages["inbox"])
                    roles = json.loads((home / "data" / "agents.json").read_text())
                    check("en: the agents carry English names and the lead is the planner", "planner" in roles and "기획자" not in roles)
                    log = next((home / "data" / "logs" / "general").glob("*.md")).read_text(encoding="utf-8")
                    probe = "import asyncio; from agent_dashboard import engine, skills; print([r['desc'] for r in skills.catalog() if r['name'] == 'btw'][0]); print(engine.help_text()); print(asyncio.run(engine.cmd_btw('general', '1.0', '/btw')))"
                    words = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
                    check("en: /btw is in English in the / menu, the help and its usage note", words.returncode == 0 and "/btw" in words.stdout and "side question" in words.stdout and not HANGUL.search(words.stdout))
                    masked = subprocess.run([sys.executable, "-c", "from agent_dashboard import redact; print(redact.redact('token=abcd1234efgh'))"], env=env, capture_output=True, text=True).stdout
                    check("M6: what hides a secret is written in English", "token=" in masked and not HANGUL.search(masked))
                    bodies = "\n".join(line for line in log.splitlines() if not line.startswith("### "))  # headings hold speaker ids and kinds the board reads back
                    check("en: what the dashboard writes into the log is in English", not HANGUL.search(bodies) and "needs your answer" in bodies)
                else:
                    check("ko: the pages are in Korean", all(HANGUL.search(page) for page in pages.values()) and 'lang="ko"' in pages["inbox"] and "push_on" in pages["inbox"])
            finally:
                out = web.stop()
                if FAILED:
                    print(out[-2000:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
