"""sudo sh install.sh, past the venv: finish-install --system makes the account, the link and the system service;
update and uninstall act on what install.json recorded.

Nothing real is created: fake id/useradd/sudo/systemctl/launchctl/dscl/install/chown on PATH log their arguments,
the program sits in a venv standing in for /opt/agent-dashboard/venv, and --root puts the unit, plist and link
under a temporary folder.

Run: python3 tests/test_system_install.py
"""

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
FAILED = []

FAKE = r'''#!/bin/sh
name=$(basename "$0")
echo "$name $*" >> "$FAKE_LOG"
case "$name" in
  id)
    if [ "$1" = "-u" ]; then [ -n "$FAKE_USER_EXISTS" ] && { echo "${FAKE_UID:-1001}"; exit 0; }; exit 1; fi
    if [ "$1" = "-nG" ] && [ -n "$FAKE_ID_FAILS" ]; then exit 1; fi
    if [ "$1" = "-nG" ]; then echo "${FAKE_GROUPS:-agent-dashboard}"; exit 0; fi
    if [ "$1" = "-gn" ]; then echo "${FAKE_GROUP:-agent-dashboard}"; exit 0; fi
    ;;
  sudo)
    case "$*" in *antigravity-oauth-token*) [ -z "$FAKE_AGY" ] && exit 0; shift 3; HOME="$FAKE_HOME" exec "$1" "$2" "$3" "$4" "$FAKE_AGY" "${FAKE_WAIT:-$6}";; esac  # run for real, with a stand-in agy
    case "$*" in *trustedWorkspaces*) [ -z "$FAKE_HOME" ] && exit 0; shift 3; HOME="$FAKE_HOME" exec "$@";; esac  # run for real, in a stand-in home
    case "$*" in *"command -v claude"*) [ -n "$FAKE_NO_CLAUDE" ] && exit 1; exit 0;; esac
    case "$*" in *"command -v agy"*) [ -n "$FAKE_NO_AGY" ] && exit 1; exit 0;; esac
    case "$*" in *"claude auth status"*) [ -n "$FAKE_CLAUDE_LOGGED_OUT" ] && { echo '{"loggedIn": false}'; exit 1; }; echo '{"loggedIn": true, "email": "alice@example.com"}'; exit 0;; esac
    if [ "$1" = "-l" ]; then
      [ -n "$FAKE_SUDO_BROKEN" ] && exit 1
      if [ -n "$FAKE_SUDOERS" ]; then
        if [ "$LC_ALL" = "C" ]; then echo "User $3 may run the following commands on fakehost:"; else echo "$3 사용자는 fakehost에서 다음 명령을 실행할 수 있습니다:"; fi
        echo "    (ALL) ALL"; exit 0
      fi
      if [ "$LC_ALL" = "C" ]; then echo "User $3 is not allowed to run sudo on fakehost."; else echo "$3 사용자는 fakehost에서 sudo를 실행할 수 없습니다."; fi
      exit 1
    fi
    ;;
  dscl)
    case "$*" in *"-list /Users UniqueID"*) printf 'root 0\nalice 501\nsvc 600\n';; esac
    ;;
esac
exit 0
'''
COMMANDS = ("id", "useradd", "sudo", "systemctl", "launchctl", "dscl", "createhomedir", "install", "chown")


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


SITE = next(p for p in sys.path if p.endswith("site-packages"))  # where this python finds pyyaml, psutil and the rest


def setup(tmp):
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    for name in COMMANDS:
        (bin_dir / name).write_text(FAKE)
        (bin_dir / name).chmod(0o755)
    venv = tmp / "opt" / "agent-dashboard" / "venv"  # stands in for /opt/agent-dashboard/venv
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    return bin_dir, venv


def run(tmp, bin_dir, venv, *args, extra_env=None, stdin=""):
    log = tmp / "calls.log"
    log.unlink(missing_ok=True)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": f"{SRC}{os.pathsep}{SITE}", "FAKE_LOG": str(log), "HOME": str(tmp / "roothome"), **(extra_env or {})}
    feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}  # None: no terminal to answer from
    done = subprocess.run([str(venv / "bin" / "python"), "-m", "agent_dashboard", *args], env=env, capture_output=True, text=True, timeout=60, **feed)
    calls = log.read_text().splitlines() if log.exists() else []
    return done, calls


def index(calls, start):
    return next((i for i, c in enumerate(calls) if c.startswith(start)), -1)


def main():
    if os.name == "nt":
        print("SKIP the system install is for Linux and macOS (Windows installs for the user only, with install.ps1)")
        sys.exit(0)
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-system-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    try:
        bin_dir, venv = setup(tmp)
        root = tmp / "root"
        program = venv / "bin" / "agent-dashboard"
        base = ("finish-install", "--system", "--root", str(root), "--source", str(SRC), "--no-login", "--port", "8899")
        unit_path = root / "etc" / "systemd" / "system" / "agent-dashboard.service"

        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--yes", extra_env={"FAKE_NO_CLAUDE": "1"})
        check("linux: the install succeeds", done.returncode == 0)
        order = [index(calls, p) for p in ("useradd", "sudo -u agent-dashboard -H bash -lc command -v claude", "sudo -u agent-dashboard -H install -d -m 0700 /home/agent-dashboard/.agent-dashboard", "systemctl daemon-reload", "systemctl enable agent-dashboard", "systemctl restart agent-dashboard")]
        check("linux: account, Claude Code check, data folder, then the service, in that order", -1 not in order and order == sorted(order))
        check("linux: the account never installs or changes the program: no venv or pip run as it", not any(c.startswith("sudo -u agent-dashboard") and (" -m venv " in c or "/pip " in c) for c in calls))
        useradd = calls[index(calls, "useradd")] if index(calls, "useradd") >= 0 else ""
        check("linux: the account gets a home and a shell, no password and no admin group", "--create-home" in useradd and "--shell /bin/bash" in useradd and "agent-dashboard" in useradd and not any(w in useradd for w in ("-p ", "--password", "-G", "sudo", "wheel")))
        check("linux: a missing Claude Code is installed as the account, after --yes", any(c.startswith("sudo -u agent-dashboard -H bash -lc") and "claude.ai/install.sh" in c for c in calls))
        unit = unit_path.read_text() if unit_path.exists() else ""
        check("linux: the system unit runs as the account with no new privileges", "User=agent-dashboard" in unit and "NoNewPrivileges=yes" in unit and "WantedBy=multi-user.target" in unit)
        check("linux: the unit runs root's program (the venv in /opt) with the account's data folder and the port", f"ExecStart={program} serve --port 8899" in unit and 'Environment="AGENT_DASHBOARD_HOME=/home/agent-dashboard/.agent-dashboard"' in unit)
        check("linux: the unit file is readable by everyone and written by root only", unit_path.exists() and unit_path.stat().st_mode & 0o777 == 0o644)
        link = root / "usr" / "local" / "bin" / "agent-dashboard"
        check("linux: the command is linked in /usr/local/bin to root's program", link.is_symlink() and os.readlink(link) == str(program))
        record = json.loads((venv.parent / "install.json").read_text()) if (venv.parent / "install.json").exists() else {}
        check("linux: install.json records the mode, the source, the account and the port", record.get("mode") == "system" and record.get("source") == str(SRC) and record.get("user") == "agent-dashboard" and record.get("port") == 8899)
        check("linux: the end says where to open it, that every account can until a password is set, and how to set one", "http://127.0.0.1:8899" in done.stdout and "every account" in done.stdout and "sudo -u agent-dashboard -H agent-dashboard password" in done.stdout)

        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "worker sudo docker"})
        check("an existing account in the sudo group is refused, and nothing is installed", done.returncode != 0 and "sudo" in (done.stdout + done.stderr) and index(calls, "systemctl") == -1 and index(calls, "useradd") == -1)
        for group in ("wheel", "admin", "root", "docker", "lxd", "libvirt", "disk"):
            done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": f"worker {group}"})
            check(f"an existing account in {group} is refused", done.returncode != 0 and group in (done.stdout + done.stderr))
        for lang in ("C", "ko_KR.UTF-8"):
            done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "worker", "FAKE_SUDOERS": "1", "LC_ALL": lang, "LANG": lang})
            check(f"R1: an account given sudo by name in sudoers is refused, whatever the locale ({lang})", done.returncode != 0 and "sudo" in (done.stdout + done.stderr))
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "worker", "FAKE_SUDO_BROKEN": "1"})
        check("R1: when sudo -l gives no answer, the account is refused", done.returncode != 0)
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "worker", "FAKE_GROUP": "worker", "LC_ALL": "ko_KR.UTF-8"})
        check("R1: an account sudo says is not allowed passes, in a non-English locale too", done.returncode == 0)
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "toor", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "toor", "FAKE_UID": "0"})
        check("an account with uid 0 under another name is refused", done.returncode != 0)
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_ID_FAILS": "1"})
        check("when the groups cannot be read, the account is refused", done.returncode != 0)
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "root")
        check("root is refused as the service account", done.returncode != 0)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--user", "worker", extra_env={"FAKE_USER_EXISTS": "1", "FAKE_GROUPS": "worker users", "FAKE_GROUP": "worker"})
        inside = [c for c in calls if "/home/worker" in c and not c.startswith(("sudo ", "id "))]
        check("an existing plain account is used as it is: not created again", done.returncode == 0 and index(calls, "useradd") == -1 and "User=worker" in unit_path.read_text())
        check("nothing inside the account's home is made by root: the account makes its data folder itself", inside == [] and any(c.startswith("sudo -u worker -H install -d -m 0700 /home/worker/.agent-dashboard") for c in calls))

        done8, calls8 = run(tmp, bin_dir, venv, *base, "--platform", "linux", extra_env={"FAKE_NO_CLAUDE": "1"}, stdin=None)
        check("with no terminal to answer, the Claude Code install is skipped, not an error", done8.returncode == 0 and not any("claude.ai/install.sh" in c for c in calls8))
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", stdin="n\n", extra_env={"FAKE_NO_CLAUDE": "1"})
        check("without --yes the Claude Code install is asked first, and a no skips it", "Claude Code" in done.stdout and not any("claude.ai/install.sh" in c for c in calls) and done.returncode == 0)

        agy_install = "antigravity.google/cli/install.sh"
        installs = lambda calls: any(agy_install in c for c in calls)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux")
        check("agy: when the account has it already, nothing is asked or installed", done.returncode == 0 and index(calls, "sudo -u agent-dashboard -H bash -lc command -v agy") >= 0 and not installs(calls) and "Antigravity CLI is not installed" not in done.stdout)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", stdin="y\n", extra_env={"FAKE_NO_AGY": "1"})
        check("agy: when missing, a yes installs it as the account with the official installer", done.returncode == 0 and "Antigravity CLI is not installed" in done.stdout and any(c.startswith("sudo -u agent-dashboard -H bash -lc curl") and agy_install in c for c in calls))
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", stdin="n\n", extra_env={"FAKE_NO_AGY": "1"})
        check("agy: when missing, a no skips it and says how to install it later", done.returncode == 0 and not installs(calls) and "Install it later" in done.stdout and agy_install in done.stdout)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", stdin=None, extra_env={"FAKE_NO_AGY": "1"})
        check("agy: with no terminal to answer, the install is skipped, not an error", done.returncode == 0 and "Antigravity CLI is not installed" in done.stdout and not installs(calls))
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--yes", extra_env={"FAKE_NO_AGY": "1"})
        check("agy: --yes installs it without asking", done.returncode == 0 and installs(calls) and "[y/N]" not in done.stdout)
        check("agy: --no-login opens no agy login", not any(c.startswith("sudo -u agent-dashboard -i ") or "antigravity-oauth-token" in c for c in calls))

        with_login = tuple(a for a in base if a != "--no-login") + ("--platform", "linux")
        claude_login = "sudo -u agent-dashboard -i /home/agent-dashboard/.local/bin/claude auth login"
        claude_status = "sudo -u agent-dashboard -i /home/agent-dashboard/.local/bin/claude auth status"
        retry = "Log in later with: sudo -u agent-dashboard -i /home/agent-dashboard/.local/bin/claude auth login"
        agy_at = lambda calls: next((i for i, c in enumerate(calls) if "antigravity-oauth-token" in c), -1)  # the agy login step
        agy_later = "sudo -u agent-dashboard -i /home/agent-dashboard/.local/bin/agy"
        password = "sudo -u agent-dashboard -H agent-dashboard password"
        done, calls = run(tmp, bin_dir, venv, *with_login)
        order = [index(calls, "systemctl restart agent-dashboard"), index(calls, claude_login), agy_at(calls), index(calls, password)]
        check("login: service, Claude Code login, agy login, then the dashboard password, in that order", done.returncode == 0 and -1 not in order and order == sorted(order) and "Log Antigravity CLI in for agent-dashboard" in done.stdout)
        check("login: Claude Code signs in with 'auth login', not in its chat screen, and the result is checked before agy", 0 <= index(calls, claude_login) < index(calls, claude_status) < agy_at(calls) and "sudo -u agent-dashboard -i /home/agent-dashboard/.local/bin/claude" not in calls and "/login" not in done.stdout)
        check("login: a successful login gives no retry advice, and the account's details are not printed", retry not in done.stdout and "alice@example.com" not in done.stdout)
        trusting = lambda calls: next((i for i, c in enumerate(calls) if "trustedWorkspaces" in c), -1)
        check("trust: the account's home is trusted as the account, before agy's screen opens", 0 <= trusting(calls) < agy_at(calls) and any(c.startswith(f"sudo -u agent-dashboard -H {venv / 'bin' / 'python'} -I -c") for c in calls))
        check("trust: agy's message then asks for the sign-in only: no trust answer, no /exit", "answer yes" not in done.stdout and "/exit" not in done.stdout)

        def trust(name, before):
            """A login install whose trust step really runs, on a stand-in home holding `before` as agy's settings."""
            home = tmp / f"agyhome-{name}"
            settings = home / ".gemini" / "antigravity-cli" / "settings.json"
            home.mkdir()
            if before is not None:
                settings.parent.mkdir(parents=True)
                settings.write_text(before)
                settings.chmod(0o600)
            done, _ = run(tmp, bin_dir, venv, *with_login, extra_env={"FAKE_HOME": str(home)})
            return done, settings

        trusted = "/home/agent-dashboard"
        done, settings = trust("none", None)
        check("trust: with no settings file, one is made for the account alone, trusting its home", done.returncode == 0 and settings.exists() and json.loads(settings.read_text()) == {"trustedWorkspaces": [trusted]} and settings.stat().st_mode & 0o777 == 0o600)
        done, settings = trust("other", '{"model": "x", "trustedWorkspaces": ["/srv/work"]}')
        check("trust: other keys and folders are kept, the home is added", done.returncode == 0 and json.loads(settings.read_text()) == {"model": "x", "trustedWorkspaces": ["/srv/work", trusted]} and settings.stat().st_mode & 0o777 == 0o600)
        already = '{"trustedWorkspaces":["/home/agent-dashboard"]}'
        done, settings = trust("already", already)
        check("trust: a home trusted already leaves the file as it is", done.returncode == 0 and settings.read_text() == already and "answer yes" not in done.stdout)
        for name, broken in (("json", "{not json"), ("shape", '{"trustedWorkspaces": "/srv/work"}'), ("list", "[1]")):
            done, settings = trust(name, broken)
            check(f"trust: settings that cannot be read safely ({name}) are not overwritten; the person is told to answer yes", done.returncode == 0 and settings.read_text() == broken and "answer yes" in done.stdout and "Traceback" not in done.stdout + done.stderr)
        done, calls = run(tmp, bin_dir, venv, *with_login, stdin="n\n", extra_env={"FAKE_NO_AGY": "1"})
        check("trust: nothing is written when there is no agy", done.returncode == 0 and trusting(calls) == -1)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux")
        check("trust: nothing is written with --no-login", done.returncode == 0 and trusting(calls) == -1)

        fake_agy = tmp / "fake-agy"  # stands in for agy's screen: it stays open until closed, unless told to quit
        fake_agy.write_text('#!/bin/sh\npwd > "$HOME/agy.cwd"\nmkdir -p "$HOME/.gemini/antigravity-cli"\n[ -n "$FAKE_SIGNS_IN" ] && echo token > "$HOME/.gemini/antigravity-cli/antigravity-oauth-token"\n[ -n "$FAKE_QUITS" ] && exit 0\nexec sleep 50\n')
        fake_agy.chmod(0o755)
        not_in = f"Antigravity CLI is not logged in for agent-dashboard. Log in later with: {agy_later}"

        def sign_in(name, token=None, **env):
            """A login install whose agy step really runs, with the stand-in agy in a stand-in home."""
            home = tmp / f"agylogin-{name}"
            home.mkdir()
            if token:
                (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
                (home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text(token)
            began = time.monotonic()
            done, calls = run(tmp, bin_dir, venv, *with_login, extra_env={"FAKE_HOME": str(home), "FAKE_AGY": str(fake_agy), **env})
            return done, calls, home, time.monotonic() - began

        done, calls, home, took = sign_in("ok", FAKE_SIGNS_IN="1")
        check("agy login: once the token file appears, agy is closed and the install goes on by itself", done.returncode == 0 and took < 40 and not_in not in done.stdout and index(calls, password) > agy_at(calls) >= 0)
        check("agy login: agy opens in the account's home, the trusted folder", (home / "agy.cwd").exists() and (home / "agy.cwd").read_text().strip() == str(home))
        done, calls, home, took = sign_in("never", FAKE_WAIT="2")
        check("agy login: with no token in time, agy is closed, the person is told how to log in later, and the install goes on", done.returncode == 0 and took < 40 and not_in in done.stdout and index(calls, password) >= 0)
        done, calls, home, took = sign_in("quit", FAKE_QUITS="1")
        check("agy login: agy left without signing in gets the same advice", done.returncode == 0 and took < 40 and not_in in done.stdout and index(calls, password) >= 0)
        done, calls, home, took = sign_in("already", token="token")
        check("agy login: an account signed in already is not asked again", done.returncode == 0 and not (home / "agy.cwd").exists() and "signed in already" in done.stdout and not_in not in done.stdout)
        done, calls = run(tmp, bin_dir, venv, *with_login, extra_env={"FAKE_CLAUDE_LOGGED_OUT": "1"})
        check("login: a failed Claude Code login says how to log in later, and the install goes on", done.returncode == 0 and retry in done.stdout and agy_at(calls) >= 0 and index(calls, password) >= 0)
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux")
        check("login: --no-login neither logs in nor asks for the status", not any(" auth " in c for c in calls))
        done, calls = run(tmp, bin_dir, venv, *with_login, stdin="y\ny\n", extra_env={"FAKE_NO_CLAUDE": "1", "FAKE_NO_AGY": "1"})
        order = [next((i for i, c in enumerate(calls) if mark in c), -1) for mark in ("claude.ai/install.sh", agy_install, "-i /home/agent-dashboard/.local/bin/claude", "antigravity-oauth-token")]
        check("login: both installs come first (Claude Code, then agy), then both logins", done.returncode == 0 and -1 not in order and order == sorted(order))
        done, calls = run(tmp, bin_dir, venv, *with_login, stdin="n\n", extra_env={"FAKE_NO_AGY": "1"})
        check("login: a declined agy gets no login; Claude Code's still opens", done.returncode == 0 and agy_at(calls) == -1 and index(calls, claude_login) >= 0)
        done, calls = run(tmp, bin_dir, venv, *with_login, stdin="n\n", extra_env={"FAKE_NO_CLAUDE": "1"})
        check("login: agy's opens even when Claude Code was declined", done.returncode == 0 and index(calls, claude_login) == -1 and agy_at(calls) >= 0)

        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "darwin", "--yes")
        check("macOS: the install succeeds", done.returncode == 0)
        check("macOS: the account is made with dscl, hidden, with a free id, in staff and in no admin group", any(c == "dscl . -create /Users/agent-dashboard UniqueID 601" for c in calls) and any("PrimaryGroupID 20" in c for c in calls) and any("IsHidden 1" in c for c in calls) and not any("admin" in c for c in calls))
        check("macOS: the account's password is locked", any(c == "dscl . -create /Users/agent-dashboard Password *" for c in calls))
        plist_path = root / "Library" / "LaunchDaemons" / "dev.agent-dashboard.plist"
        info = plistlib.loads(plist_path.read_bytes()) if plist_path.exists() else {}
        check("macOS: a LaunchDaemon runs root's program as the account", info.get("UserName") == "agent-dashboard" and info.get("ProgramArguments", [""])[0] == str(program) and info.get("RunAtLoad") is True)
        check("macOS: an earlier daemon is unloaded before the new one is loaded", 0 <= index(calls, "launchctl bootout system/dev.agent-dashboard") < index(calls, "launchctl bootstrap system"))

        tree = tmp / "tree" / "agent-dashboard"
        package = tree / "venv" / "lib" / "python3.12" / "site-packages" / "agent_dashboard"
        package.mkdir(parents=True)
        (tree / "venv" / "bin").mkdir()
        (tree / "venv" / "bin" / "agent-dashboard").write_text("")
        probe = f"from pathlib import Path; from agent_dashboard import system_service as s; v = Path({str(tree / 'venv')!r}); s.check_program({{'venv': v, 'bin': v / 'bin' / 'agent-dashboard'}}, owner={os.getuid()})"
        probe_run = lambda: subprocess.run([sys.executable, "-c", probe], env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True)
        for folder in (tree.parent, tree, *tree.rglob("*")):  # closed to others, the folder above included
            folder.chmod(0o755)
        (tree / "venv" / "lib64").symlink_to("lib")  # what venv makes on 64-bit Linux: a link's own mode is always 777
        check("T2: a program tree owned by the expected owner and writable by it alone passes, lib64 link and all", probe_run().returncode == 0)
        tree.chmod(0o777)
        check("T2: the install folder above the venv (/opt/agent-dashboard) writable by others is refused", probe_run().returncode != 0)
        tree.chmod(0o755)
        package.chmod(0o775)
        check("T2: the installed package folder writable by its group is refused", probe_run().returncode != 0)
        package.chmod(0o755)
        tree.parent.chmod(0o777)  # like /opt on GitHub's Ubuntu runners: anyone could swap /opt/agent-dashboard for their own
        check("a folder above the install folder writable by others is refused", probe_run().returncode != 0)
        tree.parent.chmod(0o1777)  # sticky, like /tmp: no one can rename or remove another's entry
        check("a sticky folder above the install folder is fine", probe_run().returncode == 0)
        tree.parent.chmod(0o755)

        foreign = root / "usr" / "local" / "bin" / "agent-dashboard"
        foreign.unlink(missing_ok=True)
        foreign.write_text("#!/bin/sh\necho someone else's program\n")
        done, _ = run(tmp, bin_dir, venv, *base, "--platform", "linux")
        check("T4: a command of the same name that is not ours is not replaced: the install stops and says so", done.returncode != 0 and "agent-dashboard" in (done.stdout + done.stderr) and foreign.read_text().startswith("#!/bin/sh\necho someone"))
        foreign.unlink()

        run(tmp, bin_dir, venv, *base, "--platform", "linux")
        done, calls = run(tmp, bin_dir, venv, *base, "--platform", "linux", "--host", "0.0.0.0")
        check("running the install again restarts the running service, so a new --host takes effect", done.returncode == 0 and index(calls, "systemctl restart agent-dashboard") > index(calls, "systemctl daemon-reload") >= 0)

        src = venv.parent / "src"  # Y2: a link in root's source copy pointing outside it
        src.mkdir(exist_ok=True)
        (tmp / "elsewhere.py").write_text("print('not root code')\n")
        (src / "planted.py").unlink(missing_ok=True)
        (src / "planted.py").symlink_to(tmp / "elsewhere.py")
        (venv.parent / "install.json").write_text(json.dumps({"mode": "system", "source": str(src), "repo": "", "user": "agent-dashboard", "platform": "linux"}))
        done, _ = run(tmp, bin_dir, venv, "update", "--root", str(root))
        check("Y2: update refuses a source copy holding a link (it could point at a file another account can change)", done.returncode != 0 and "link" in (done.stdout + done.stderr))
        (src / "planted.py").unlink()

        outside = tmp / "checkout"
        outside.mkdir()
        done, _ = run(tmp, bin_dir, venv, "finish-install", "--system", "--root", str(root), "--source", str(outside), "--no-login", "--platform", "linux")
        done, calls = run(tmp, bin_dir, venv, "update", "--root", str(root))
        check("T1: update of a system install refuses a source outside /opt/agent-dashboard/src: install.sh again instead", done.returncode != 0 and "install.sh" in (done.stdout + done.stderr) and "src" in (done.stdout + done.stderr))

        umask_probe = f"""
import json, os, sys
from pathlib import Path
from agent_dashboard import installer
base = installer.base()
(base / "src").mkdir(exist_ok=True)
(base / "install.json").write_text(json.dumps({{"mode": "system", "source": str(base / "src"), "repo": "", "user": "agent-dashboard", "platform": "linux"}}))
seen = []
def note(cmd, **kw):  # the umask in force when pip runs: read it by setting it, then put it back
    mask = os.umask(0)
    os.umask(mask)
    seen.append(mask)
installer.subprocess.run = note
os.umask(0o077)
installer.update(root={str(root)!r})
print(oct(seen[0]) if seen else "none")
"""
        done = subprocess.run([str(venv / "bin" / "python"), "-c", umask_probe], env={**os.environ, "PYTHONPATH": f"{SRC}{os.pathsep}{SITE}"}, capture_output=True, text=True)
        check("U1: update of a system install installs with umask 022, whatever root's umask is", done.stdout.strip().endswith("0o22"))

        refused = subprocess.run([str(venv / "bin" / "python"), "-c", "from agent_dashboard import system_service as s; s.check_program(s.paths('x', 'linux'))"], env={**os.environ, "PYTHONPATH": f"{SRC}{os.pathsep}{SITE}"}, capture_output=True, text=True)
        check("a program the service account could change (not root's) is refused for a system service", refused.returncode != 0 and "refusing" in (refused.stdout + refused.stderr))

        run(tmp, bin_dir, venv, *base, "--platform", "linux")
        done, _ = run(tmp, bin_dir, venv, "update")
        check("update of a system install without sudo stops at once", done.returncode != 0 and "sudo" in (done.stdout + done.stderr))
        done, calls = run(tmp, bin_dir, venv, "uninstall", "--root", str(root))
        check("uninstall removes the service, the link and the program: the account and its data stay", done.returncode == 0 and not unit_path.exists() and not link.exists() and not venv.parent.exists()
              and index(calls, "systemctl disable --now agent-dashboard") >= 0 and not any(c.startswith(("userdel", "dscl . -delete")) for c in calls) and "kept" in done.stdout)

        bin_dir2, venv = tmp / "bin", setup_venv(tmp)
        done, _ = run(tmp, bin_dir2, venv, "finish-install", "--system", "--platform", "linux", "--source", str(SRC))
        check("without sudo the system install stops at once", done.returncode != 0 and "sudo" in (done.stdout + done.stderr))
        done, _ = run(tmp, bin_dir2, venv, *base, "--platform", "win32")
        check("Windows: the system install says it is not supported in v0.1", done.returncode != 0 and "Windows" in (done.stdout + done.stderr))
        check("the system install writes nothing to the home of the user running it", not (tmp / "roothome" / ".agent-dashboard").exists())

        as_root = "import os; os.geteuid = lambda: 0; from agent_dashboard.cli import main; main(['serve'])"
        done = subprocess.run([sys.executable, "-c", as_root], env={**os.environ, "PYTHONPATH": str(SRC), "AGENT_DASHBOARD_HOME": str(tmp / "d")}, capture_output=True, text=True, timeout=30)
        check("serve run as root refuses to start", done.returncode != 0 and "root" in (done.stdout + done.stderr))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


def setup_venv(tmp):
    venv = tmp / "opt2" / "agent-dashboard" / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    return venv


if __name__ == "__main__":
    main()
