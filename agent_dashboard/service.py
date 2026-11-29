"""agent-dashboard service install|uninstall: start the web workplace at login.

Linux: a systemd user unit. macOS: a launchd agent. Windows: a scheduled task at logon running a launcher script.
Every path comes from this machine at install time: the python running now, the data folder, the current PATH.
"""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from . import store

NAME = "agent-dashboard"
LABEL = "dev.agent-dashboard"  # launchd label


def serve_command(port=None, hosts=()):
    cmd = [sys.executable, "-m", "agent_dashboard", "serve"]
    if port:
        cmd += ["--port", str(port)]
    for host in hosts:
        cmd += ["--host", host]
    return cmd


def systemd_unit_path():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "systemd" / "user" / f"{NAME}.service"


def quoted(value):
    """A systemd value in double quotes, so spaces stay inside it."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def systemd_unit(cmd):
    return (
        "[Unit]\nDescription=agent-dashboard web workplace\nAfter=network-online.target\n\n"
        "[Service]\n"
        f"Environment={quoted(f'AGENT_DASHBOARD_HOME={store.BASE}')}\n"
        f"Environment={quoted('PATH=' + os.environ.get('PATH', ''))}\n"
        f"ExecStart={' '.join(arg if arg and not any(c in arg for c in ' \"\\') else quoted(arg) for arg in cmd)}\n"
        "Restart=on-failure\nRestartSec=5\n\n"
        "[Install]\nWantedBy=default.target\n"
    )


def launchd_path():
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def launchd_plist(cmd):
    log = str(store.BASE / "service.log")
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": cmd,
        "EnvironmentVariables": {"AGENT_DASHBOARD_HOME": str(store.BASE), "PATH": os.environ.get("PATH", "")},
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def windows_launcher_path():
    return store.BASE / f"{NAME}-service.cmd"


def windows_launcher(cmd):
    args = " ".join(cmd[1:])
    return (
        "@echo off\r\n"
        'set "PYTHONUTF8=1"\r\n'  # UTF-8 for output and files: service.log takes Korean words a cp1252 default cannot write
        f'set "AGENT_DASHBOARD_HOME={store.BASE}"\r\n'
        f'set "PATH={os.environ.get("PATH", "")}"\r\n'
        f'"{cmd[0]}" {args} >> "{store.BASE / "service.log"}" 2>&1\r\n'
    )


def run(cmd, start):
    """Run a service manager command, or only show it when start is False."""
    print(("$ " if start else "would run: ") + " ".join(cmd))
    if start:
        subprocess.run(cmd, check=True)


def install(system, port=None, hosts=(), start=True):
    cmd = serve_command(port, hosts)
    if system.startswith("linux"):
        path = systemd_unit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(systemd_unit(cmd), encoding="utf-8")
        print(f"wrote {path}")
        run(["systemctl", "--user", "daemon-reload"], start)
        run(["systemctl", "--user", "enable", NAME], start)
        run(["systemctl", "--user", "restart", NAME], start)  # a running one restarts, so a changed unit takes effect
        print(f"To keep it running after you log out: loginctl enable-linger {os.environ.get('USER', '$USER')}")
    elif system == "darwin":
        path = launchd_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(launchd_plist(cmd))
        print(f"wrote {path}")
        domain = f"gui/{os.getuid() if hasattr(os, 'getuid') else 0}"
        print(("$ " if start else "would run: ") + f"launchctl bootout {domain}/{LABEL} (an earlier copy, if any)")
        if start:
            subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)  # not loaded: fails, and that is fine
        run(["launchctl", "bootstrap", domain, str(path)], start)
    elif system == "win32":
        path = windows_launcher_path()
        path.write_text(windows_launcher(cmd), encoding="utf-8")
        print(f"wrote {path}")
        run(["schtasks", "/Create", "/TN", NAME, "/SC", "ONLOGON", "/RL", "LIMITED", "/F", "/TR", f'"{path}"'], start)
        run(["schtasks", "/Run", "/TN", NAME], start)
    else:
        raise SystemExit(f"no service support for {system}: run 'agent-dashboard serve' yourself")


def uninstall(system, start=True):
    if system.startswith("linux"):
        path = systemd_unit_path()
        run(["systemctl", "--user", "disable", "--now", NAME], start and path.exists())
        path.unlink(missing_ok=True)
        run(["systemctl", "--user", "daemon-reload"], start)
    elif system == "darwin":
        path = launchd_path()
        run(["launchctl", "bootout", f"gui/{os.getuid() if hasattr(os, 'getuid') else 0}", str(path)], start and path.exists())
        path.unlink(missing_ok=True)
    elif system == "win32":
        run(["schtasks", "/Delete", "/TN", NAME, "/F"], start and shutil.which("schtasks") is not None)
        windows_launcher_path().unlink(missing_ok=True)
    else:
        raise SystemExit(f"no service support for {system}")
    print("removed")
