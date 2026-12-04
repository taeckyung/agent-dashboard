"""First run in the browser: /setup finds claude, takes the work folder, password, language and role set; /settings changes them.

Run: python3 tests/test_setup.py   (starts a real server on 127.0.0.1 with a fake claude)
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
from urllib.parse import quote, urlencode

SRC = Path(__file__).resolve().parent.parent
FAILED = []
HANGUL = re.compile(r"[가-힣]")


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


FAKE = """import json, os, sys
if "--version" in sys.argv:
    print("2.1.0 (Claude Code)"); sys.exit(0)
data = sys.stdin.read()
if os.environ.get("FAKE_LOGGED_OUT"):
    print("Invalid API key · Please run /login"); sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "result": "ok", "is_error": False}))
"""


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


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, ""

    def go(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None:
            headers |= {"Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://127.0.0.1:{self.port}"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        conn.request(method, path, body=urlencode(body).encode() if body is not None else None, headers=headers)
        res = conn.getresponse()
        got = dict(res.getheaders())
        if "Set-Cookie" in got:
            self.cookie = got["Set-Cookie"].split(";")[0]
        return res.status, got, res.read().decode(errors="replace")


def start(env):
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-m", "agent_dashboard", "serve", "--port", str(port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(150):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return proc, Client(port)
        except OSError:
            if proc.poll() is not None:
                break
            time.sleep(0.2)
    print(proc.communicate()[0])
    raise SystemExit("server did not start")


def roles_page(web, data):
    """The role editor: add, change and delete agents, with their tools, model and role text."""
    agents = lambda: json.loads((data / "agents.json").read_text())
    code, _, page = web.go("GET", "/roles")
    check("the roles page lists every agent with an edit link, the sidebar beside them", code == 200 and 'class="side"' in page and all('/roles?edit=' in page and name in page for name in agents()))
    check("the tool list is named for what it does: tools that run without asking, the others asked first", "묻지 않고 실행할 도구" in page and "목록 밖 도구는 실행 전에 물음" in page and "허용 도구 (" not in page)  # the page is Korean by now
    new = {"name": "analyst", "tools": ["Read", "WebSearch"], "model": "sonnet", "prompt": "Role: analyses numbers.\nOutput: tables."}
    for broken, why in (({"name": "a b"}, "a name with a space"), ({"name": "all"}, "a reserved name"), ({"name": "기획자"}, "a name already taken"), ({"prompt": "  "}, "an empty role text"), ({"model": "bad model!"}, "a model name with odd characters")):
        code, _, page = web.go("POST", "/roles", urlencode_list({**new, **broken}))
        check(f"the role editor refuses {why}", code == 400 and 'class="warn"' in page and "analyst" not in agents())
    code, headers, _ = web.go("POST", "/roles", urlencode_list(new))
    saved = agents().get("analyst", {})
    check("a new agent is saved with its tools, model and role file", code == 303 and saved.get("tools") == "Read,WebSearch" and saved.get("model") == "sonnet" and (data / "agents" / "analyst.md").read_text().startswith("Role: analyses numbers."))
    code, _, page = web.go("GET", "/roles?edit=analyst")
    check("the edit form is filled with what is saved", code == 200 and "Role: analyses numbers." in page and 'value="sonnet" selected' in page and 'value="WebSearch" checked' in page)
    code, _, _ = web.go("POST", "/roles", urlencode_list({"original": "analyst", "name": "analyst", "tools": ["Read", "Bash"], "model": "", "final": "1", "prompt": "Role: changed."}))
    saved = agents()["analyst"]
    check("changing an agent saves its new tools, the default model drops the model", code == 303 and saved["tools"] == "Read,Bash" and "model" not in saved and saved["final"] is True)
    check("the role file is rewritten", (data / "agents" / "analyst.md").read_text() == "Role: changed.\n")
    code, _, _ = web.go("POST", "/roles/analyst/delete", {})
    check("deleting an agent removes it and keeps its role file", code == 303 and "analyst" not in agents() and (data / "agents" / "_deleted" / "analyst.md").is_file())
    check("deleting an unknown agent is not found", web.go("POST", "/roles/nobody/delete", {})[0] == 404)
    code, _, page = web.go("POST", "/roles", urlencode_list({"name": "a b", "prompt": "Role: x."}))
    check("M2: a refused form with no tool ticked is shown again, not a server error", code == 400 and 'class="warn"' in page)
    lead = next(n for n, a in agents().items() if a.get("lead"))
    web.go("POST", f"/roles/{quote(lead)}/delete", {})
    page = web.go("GET", "/roles")[2]
    check("M3: deleting the lead makes another agent the lead", lead not in agents() and page.count("· " + ("진행 담당" if "진행 담당" in page else "lead")) == 1)
    for name in list(agents())[:-1]:
        web.go("POST", f"/roles/{quote(name)}/delete", {})
    last = list(agents())
    code, _, page = web.go("POST", f"/roles/{quote(last[0])}/delete", {})
    check("M3: the last agent cannot be deleted", len(last) == 1 and code == 400 and list(agents()) == last and 'class="warn"' in page)


def urlencode_list(fields):
    """Form fields with repeated keys for lists (the tool checkboxes)."""
    return [(k, v) for k, values in fields.items() for v in (values if isinstance(values, list) else [values])]


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-setup-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    data, home, bin_dir, projects = tmp / "data", tmp / "home", tmp / "bin", tmp / "home" / "projects"
    for folder in (home, bin_dir, projects):
        folder.mkdir(parents=True, exist_ok=True)
    claude = fake_claude(bin_dir)
    env = {**os.environ, "AGENT_DASHBOARD_HOME": str(data), "HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": str(SRC), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    proc, web = start({**env, "FAKE_LOGGED_OUT": "1"})
    try:
        code, headers, _ = web.go("GET", "/")
        check("a fresh install sends the first visit to /setup", code == 303 and headers.get("Location") == "/setup")
        code, _, page = web.go("GET", "/setup")
        check("the setup page finds claude on PATH and its version", code == 200 and os.path.normcase(str(claude)) in os.path.normcase(page) and "2.1.0" in page)
        check("the setup page says when claude is not logged in, and how to log in", "not logged in" in page.lower() and "claude" in page and "/login" in page)
        check("a fresh install shows the setup in English", not HANGUL.search(page))
        check("no grey line repeats its heading; the rule it adds stays", "Default folder the agents work in" not in page and "agent roles to start with" not in page and "Each topic can have its own" in page and "edit them later on the roles page" in page)
        check("push keys are made on the first start", (data / "env").is_file() and "VAPID_PRIVATE_KEY=" in (data / "env").read_text() and json.loads(web.go("GET", "/push/key")[2])["key"])

        good = {"claude_bin": "", "cwd": str(projects), "password": "correct horse battery", "again": "correct horse battery", "language": "en", "bundle": "en"}
        for broken, why in (({"cwd": str(tmp / "nope")}, "missing work folder"), ({"cwd": str(home)}, "the home folder itself"), ({"again": "different"}, "passwords that differ"), ({"password": "short", "again": "short"}, "a too short password"), ({"language": "xx"}, "an unknown language"), ({"claude_bin": str(tmp / "nope")}, "a claude path that does not exist")):
            code, _, page = web.go("POST", "/setup", {**good, **broken})
            check(f"setup refuses {why} and saves nothing", code == 400 and 'class="side"' not in page and 'class="warn"' in page and not (data / "settings.json").exists() and not (data / "auth.json").exists())
        code, headers, _ = web.go("POST", "/setup", good)
        check("setup saves and goes to the board, signed in", code == 303 and headers.get("Location") == "/" and web.cookie.startswith("ad_session="))
        saved = json.loads((data / "settings.json").read_text())
        check("setup stores the folder, language and that it is done", saved.get("default_cwd") == str(projects) and saved.get("language") == "en" and saved.get("setup_done") is True)
        check("setup installs the English role set with a lead", "planner" in json.loads((data / "agents.json").read_text()) and (data / "agents" / "planner.md").is_file() and all(p.stem.isascii() for p in (data / "agents").glob("*.md")))
        check("setup stores the password as a hash", "scrypt" in (data / "auth.json").read_text())
        code, _, page = web.go("GET", "/")
        check("after setup the board opens", code == 200 and "<html" in page)
        code, headers, _ = web.go("GET", "/setup")
        check("after setup /setup leads to /settings", code == 303 and headers.get("Location") == "/settings")
        code, _, page = web.go("GET", "/settings")
        check("/settings shows the saved values, the sidebar beside them", code == 200 and 'class="side"' in page and str(projects) in page and 'value="en" selected' in page)

        code, _, page = web.go("POST", "/settings", {"claude_bin": "", "cwd": str(projects), "language": "ko", "password": "new long password", "again": "new long password", "current": "wrong"})
        check("a new password in /settings needs the current one", code == 400 and json.loads((data / "settings.json").read_text())["language"] == "en")
        code, headers, _ = web.go("POST", "/settings", {"claude_bin": "", "cwd": str(projects), "language": "ko"})
        check("/settings changes the language at once", code == 303 and json.loads((data / "settings.json").read_text())["language"] == "ko" and HANGUL.search(web.go("GET", "/settings")[2]))
        check("changing the language keeps the roles the user has", "planner" in json.loads((data / "agents.json").read_text()))
        code, _, _ = web.go("POST", "/settings", {"claude_bin": "", "cwd": str(projects), "language": "ko", "bundle": "ko", "replace_roles": "1"})
        roles = json.loads((data / "agents.json").read_text())
        check("/settings can replace the roles with a bundled set, keeping the old files", code == 303 and "기획자" in roles and "planner" not in roles and (data / "agents" / "_deleted" / "planner.md").is_file())
        roles_page(web, data)
    finally:
        proc.kill()
        out = proc.communicate()[0]
        if FAILED:
            print(out[-3000:])
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
