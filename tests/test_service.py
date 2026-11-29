"""agent-dashboard service install|uninstall: the start-at-login entry of this OS, written with this machine's paths.

Run: python3 tests/test_service.py   (writes into a temporary home; --no-start keeps the OS service manager out of it)
"""

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
FAILED = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


def run(env, *args):
    return subprocess.run([sys.executable, "-m", "agent_dashboard", *args], env=env, capture_output=True, text=True, timeout=60)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-service-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    home, data = tmp / "home", tmp / "data folder"  # a space, as in C:\\Users\\Jane Doe or /mnt/c/Program Files
    home.mkdir()
    env = {**os.environ, "PATH": "/opt/my tools" + os.pathsep + os.environ["PATH"], "HOME": str(home), "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "APPDATA": str(home / "AppData"), "AGENT_DASHBOARD_HOME": str(data), "PYTHONPATH": str(SRC)}
    try:
        for system in ("linux", "darwin", "win32"):
            done = run(env, "service", "install", "--no-start", "--port", "8899", "--platform", system)
            check(f"{system}: install succeeds without starting anything", done.returncode == 0)
            if system == "linux":
                unit = home / ".config" / "systemd" / "user" / "agent-dashboard.service"
                text = unit.read_text() if unit.exists() else ""
                q = lambda value: '"' + value.replace("\\", "\\\\") + '"'  # systemd: a backslash inside quotes is written twice
                python = sys.executable if not any(c in sys.executable for c in ' "\\') else q(sys.executable)
                check("linux: a systemd user unit runs this python with serve and the port", f"ExecStart={python} -m agent_dashboard serve --port 8899" in text)
                check("linux: the unit keeps the data folder and PATH of the install", f"Environment={q('AGENT_DASHBOARD_HOME=' + str(data))}" in text and 'Environment="PATH=' in text and "Restart=on-failure" in text)
                check("M4: values with spaces are quoted in the unit", q("AGENT_DASHBOARD_HOME=" + str(data)) in text and 'Environment="PATH=/opt/my tools' in text)
                check("linux: the unit starts with the user session", "WantedBy=default.target" in text)
                check("linux: install says how to keep it running after logout", "loginctl enable-linger" in done.stdout)
            elif system == "darwin":
                plist = home / "Library" / "LaunchAgents" / "dev.agent-dashboard.plist"
                info = plistlib.loads(plist.read_bytes()) if plist.exists() else {}
                check("macOS: a launchd agent runs this python with serve and the port", info.get("ProgramArguments") == [sys.executable, "-m", "agent_dashboard", "serve", "--port", "8899"])
                check("macOS: the agent starts at login, restarts, and keeps the data folder", info.get("RunAtLoad") is True and info.get("KeepAlive") is True and info.get("EnvironmentVariables", {}).get("AGENT_DASHBOARD_HOME") == str(data))
                check("macOS: its output goes to a log file in the data folder", info.get("StandardOutPath", "").startswith(str(data)))
                check("M4: macOS install unloads an earlier copy before loading", done.stdout.index("launchctl bootout") < done.stdout.index("launchctl bootstrap"))
            else:
                launcher = data / "agent-dashboard-service.cmd"
                text = launcher.read_text() if launcher.exists() else ""
                check("Windows: a launcher runs this python with serve and the port", f'"{sys.executable}" -m agent_dashboard serve --port 8899' in text and f'set "AGENT_DASHBOARD_HOME={data}"' in text)
                check("X1: the Windows launcher runs Python in UTF-8 mode, so Korean output in service.log cannot fail on cp1252", 'set "PYTHONUTF8=1"' in text)
                check("Windows: install names the scheduled task it would create", "schtasks /Create" in done.stdout and "ONLOGON" in done.stdout)
            gone = run(env, "service", "uninstall", "--no-start", "--platform", system)
            files = {"linux": home / ".config" / "systemd" / "user" / "agent-dashboard.service", "darwin": home / "Library" / "LaunchAgents" / "dev.agent-dashboard.plist", "win32": data / "agent-dashboard-service.cmd"}
            check(f"{system}: uninstall removes what install wrote", gone.returncode == 0 and not files[system].exists())
        refused = run(env, "service", "install", "--no-start", "--platform", "linux", "--host", "0.0.0.0")
        check("a service listening beyond 127.0.0.1 is refused without a password", refused.returncode != 0 and "password" in (refused.stdout + refused.stderr).lower())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
