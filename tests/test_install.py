"""A fresh install: an empty home, no config.yaml, no Slack packages. The server must start and serve the board.

Run: python3 tests/test_install.py
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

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


# Imports of the Slack packages fail, as on a machine where only the web part is installed.
BLOCK_SLACK = """
import sys, runpy
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("slack_bolt", "slack_sdk", "aiohttp"):
            raise ImportError(f"blocked: {name}")
sys.meta_path.insert(0, Block())
sys.argv = ["agent-dashboard", *sys.argv[1:]]
runpy.run_module("agent_dashboard", run_name="__main__")
"""


def get(port, path="/"):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as res:
            return res.status, res.read().decode()
    except OSError:
        return None, ""


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-install-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    try:
        home, bin_dir = tmp / "home", tmp / "bin"
        home.mkdir()
        bin_dir.mkdir()
        fake = bin_dir / ("claude.cmd" if os.name == "nt" else "claude")  # Windows runs no shebang script
        fake.write_text("@echo {\"type\": \"result\", \"result\": \"ok\"}\r\n" if os.name == "nt" else "#!/bin/sh\necho '{\"type\": \"result\", \"result\": \"ok\"}'\n")
        fake.chmod(0o755)
        data = home / ".agent-dashboard"
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": str(SRC), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        env.pop("AGENT_DASHBOARD_HOME", None)
        port = free_port()
        proc = subprocess.Popen([sys.executable, "-c", BLOCK_SLACK, "serve", "--port", str(port)], cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            status, page = None, ""
            for _ in range(100):
                status, page = get(port)
                if status or proc.poll() is not None:
                    break
                time.sleep(0.2)
            check("server starts with an empty home, no config.yaml and no Slack packages", status == 200)
            check("the board page is served", "<html" in page.lower())
            check("data lives in ~/.agent-dashboard", data.is_dir() and (data / "agents.json").is_file())
            check("default roles are seeded", any((data / "agents").glob("*.md")))
            check("no config.yaml is written", not (data / "config.yaml").exists())
            check("nothing is written next to the code", not list(SRC.glob("agent_dashboard/*state.json")))
            check("H5: the data folder is the owner's alone", os.name == "nt" or data.stat().st_mode & 0o077 == 0)
        finally:
            proc.kill()
            out = proc.communicate()[0]
        if FAILED:
            print(out[-3000:])

        custom = tmp / "custom"
        env2 = {**env, "AGENT_DASHBOARD_HOME": str(custom)}
        port = free_port()
        proc = subprocess.Popen([sys.executable, "-c", BLOCK_SLACK, "serve", "--port", str(port)], cwd=tmp, env=env2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            status = None
            for _ in range(100):
                status, _ = get(port)
                if status or proc.poll() is not None:
                    break
                time.sleep(0.2)
            check("AGENT_DASHBOARD_HOME moves the data folder", status == 200 and (custom / "agents.json").is_file())
        finally:
            proc.kill()
            proc.communicate()

        example = tmp / "example"
        example.mkdir()
        shutil.copy(SRC / "config.example.yaml", example / "config.yaml")
        turn = "import agent_dashboard.engine as e; print(e.store.LEAD); print(e.system_prompt(e.store.LEAD, list(e.store.AGENTS))[:40])"
        done = subprocess.run([sys.executable, "-c", turn], cwd=tmp, env={**env, "AGENT_DASHBOARD_HOME": str(example)}, capture_output=True, text=True)
        check("H2: config.example.yaml copied as it is gives a working lead with its role file", done.returncode == 0 and done.stdout.split("\n")[0] == "planner" and (example / "agents" / "planner.md").is_file())
        bare = tmp / "bare"
        bare.mkdir()
        (bare / "config.yaml").write_text("lead: boss\nagents:\n  boss:\n    tools: Read\n")
        done = subprocess.run([sys.executable, "-c", turn], cwd=tmp, env={**env, "AGENT_DASHBOARD_HOME": str(bare)}, capture_output=True, text=True)
        check("H2: agents from config.yaml without role files still get a system prompt", done.returncode == 0 and "boss" in done.stdout)

        legacy = {**env, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}  # a Windows console or a redirected service log
        speak = "from agent_dashboard import cli; cli.utf8_output(); print('공개 창구 거부: 한국어 로그')"
        done = subprocess.run([sys.executable, "-c", speak], cwd=tmp, env=legacy, capture_output=True)
        check("X1: with a cp1252 output the program still prints Korean (as UTF-8) instead of failing", done.returncode == 0 and "한국어 로그" in done.stdout.decode("utf-8", "replace"))

        listed = tmp / "listed"
        listed.mkdir()
        (listed / "fake_claude.py").write_text("import sys\nprint('9.9.9 (Claude Code)' if '--version' in sys.argv else 'ok')\n")
        (listed / "config.yaml").write_text(json.dumps({"claude_bin": [sys.executable, str(listed / "fake_claude.py")]}))
        status = "import asyncio, json; from agent_dashboard import setup, store; print(json.dumps([store.claude_cmd(), asyncio.run(setup.claude_status())['version']]))"
        done = subprocess.run([sys.executable, "-c", status], cwd=tmp, env={**env, "AGENT_DASHBOARD_HOME": str(listed)}, capture_output=True, text=True)
        got = json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 and done.stdout.strip() else None
        check("claude_bin may be a command list (Windows: python and a script, no .cmd in between), and it is what runs", got == [[sys.executable, str(listed / "fake_claude.py")], "9.9.9"])
        keep = ("from agent_dashboard import setup, setup_pages, store; "
                "page = setup_pages.render({'path': 'x', 'version': '1', 'logged_in': True, 'why': ''}, False); "
                "setup.save({'claude_bin': [''], 'cwd': [''], 'language': ['en']}, False); "
                "print(store.claude_cmd()[-1].endswith('fake_claude.py'), 'fake_claude.py' in page)")
        done = subprocess.run([sys.executable, "-c", keep], cwd=tmp, env={**env, "AGENT_DASHBOARD_HOME": str(listed)}, capture_output=True, text=True)
        check("saving /settings with the claude field left empty keeps a claude_bin list from config.yaml, and the page shows it", done.stdout.split() == ["True", "True"])

        after = tmp / "after-setup"  # Y1: /setup first (claude left empty), then a list in config.yaml, as the Windows advice says
        after.mkdir()
        (after / "settings.json").write_text(json.dumps({"claude_bin": "", "setup_done": True}))
        (after / "config.yaml").write_text(json.dumps({"claude_bin": [sys.executable, "cli.js"]}))
        order = ("from agent_dashboard import store; first = store.claude_cmd(); store.apply(claude_bin=''); "
                 "print(first == store.claude_cmd() == [__import__('sys').executable, 'cli.js'])")
        done = subprocess.run([sys.executable, "-c", order], cwd=tmp, env={**env, "AGENT_DASHBOARD_HOME": str(after)}, capture_output=True, text=True)
        check("Y1: an empty claude field saved by /setup does not hide a claude_bin list added to config.yaml later", done.stdout.strip() == "True")

        no_lookup = ("import socket\n"
                     "def boom(*a): raise SystemExit('getfqdn called')\n"
                     "socket.getfqdn = boom\n"
                     "from agent_dashboard import web\n"
                     "server = web.Server(('127.0.0.1', 0), web.Handler); server.server_close(); print('bound')")
        done = subprocess.run([sys.executable, "-c", no_lookup], cwd=tmp, env=env, capture_output=True, text=True)
        check("binding asks no reverse DNS lookup (it can stall a 0.0.0.0 start for long on macOS)", done.stdout.strip() == "bound")

        probe = "import sys, agent_dashboard.store as s; print(s.CLAUDE)"
        out = subprocess.run([sys.executable, "-c", probe], cwd=tmp, env=env, capture_output=True, text=True).stdout.strip()
        check("claude is found on PATH when no claude_bin is set", os.path.normcase(out) == os.path.normcase(str(fake)))  # Windows may say claude.CMD
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
