"""What install.sh and install.ps1 hand over to, and agent-dashboard update / uninstall.

An install is a folder (BASE) holding the venv, and the source when it came from GitHub:
  system (sudo sh install.sh):          /opt/agent-dashboard, owned by root; command linked in /usr/local/bin
  user   (sh install.sh --user-install): ~/.local/share/agent-dashboard; command linked in ~/.local/bin
  Windows (install.ps1):                %LOCALAPPDATA%\\agent-dashboard; command shim in WindowsApps
BASE/install.json records how it was made, so update and uninstall need no arguments.
Standard library only, and no import of store: run as root, nothing may land in root's own home.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import system_service

NAME = "agent-dashboard"
RECORD = "install.json"


def base():
    """The install folder: the parent of the venv this runs from."""
    return Path(sys.prefix).parent


def link_path(mode, root=None):
    if mode == "system":
        return Path(root or "/") / "usr" / "local" / "bin" / NAME
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Microsoft" / "WindowsApps" / f"{NAME}.cmd"
    return Path.home() / ".local" / "bin" / NAME


def program():
    return Path(sys.prefix) / ("Scripts" if os.name == "nt" else "bin") / (f"{NAME}.exe" if os.name == "nt" else NAME)


def make_link(mode, root=None):
    """The command on PATH: a symlink, or on Windows a .cmd shim in a folder that is on PATH by default."""
    path = link_path(mode, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.exists():
        if not ours(path):
            raise SystemExit(f"{path} exists and is not this install's command: move it away, then run the installer again")
        path.unlink()
    if os.name == "nt":
        path.write_text(f'@"{program()}" %*\r\n', encoding="utf-8")
    else:
        path.symlink_to(program())
    print(f"linked {path} -> {program()}")
    folders = os.environ.get("PATH", "").split(os.pathsep)
    if str(path.parent) not in folders:
        print(f"note: {path.parent} is not on your PATH; add it, or run {program()} directly")
    return path


def ours(path):
    """True for a command link (or Windows shim) that points into this install."""
    if path.is_symlink():
        return Path(os.readlink(path)).is_relative_to(base())
    try:
        return path.suffix == ".cmd" and str(base()) in path.read_text(encoding="utf-8")
    except OSError:
        return False


def write_record(record):
    path = base() / RECORD
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    path.chmod(0o644)
    return path


def read_record():
    path = base() / RECORD
    if not path.exists():
        raise SystemExit(f"{path} not found: this copy was not installed with install.sh or install.ps1, so update and uninstall do not apply")
    return json.loads(path.read_text(encoding="utf-8"))


def finish(mode, source, repo="", user=NAME, port=None, hosts=(), yes=False, login=True, root=None, platform=sys.platform):
    """After install.sh made the venv: record the install, link the command, set up the service."""
    if mode == "system":
        system_service.preflight("linux" if platform.startswith("linux") else platform, root)
    record = {"mode": mode, "source": str(source), "repo": repo, "user": user if mode == "system" else "", "port": port, "hosts": list(hosts), "platform": platform}
    write_record(record)
    make_link(mode, root)
    if mode == "system":
        system_service.install(platform, user, port, hosts, yes, login, root)
    else:
        from . import service  # the user's own install: store and its data folder belong to this user

        service.install(platform, port, hosts, start=root is None)


def check_source(record, root):
    """A system install updates from root's copy in BASE/src only: a checkout elsewhere may be writable by another account,
    and building it runs its code as root."""
    if record["mode"] != "system":
        return
    src = base() / "src"
    if Path(record["source"]).resolve() != src.resolve():
        raise SystemExit(f"this system install was made from {record['source']}, not from {src}: run 'sudo sh install.sh' from the checkout again instead of update")
    for path in [src, *src.rglob("*")]:
        if path.is_symlink():  # the source needs none, and its target may be a file another account can change
            raise SystemExit(f"refusing to update: {path} is a link. Run 'sudo sh install.sh' from the checkout again.")
    if root is None:
        for path in [src, *src.rglob("*")]:
            if system_service.writable_by_others(path):
                raise SystemExit(f"refusing to update: {path} is not root's alone. Run 'sudo sh install.sh' from the checkout again.")


def fetch(record):
    """The source to install from: the checkout it came from (a user install), or BASE/src (root's copy, or the repository)."""
    if not record.get("repo"):
        return record["source"]
    src = base() / "src"
    if (src / ".git").is_dir():
        subprocess.run(["git", "-C", str(src), "pull", "--ff-only"], check=True)
    else:
        shutil.rmtree(src, ignore_errors=True)
        subprocess.run(["git", "clone", "--depth", "1", record["repo"], str(src)], check=True)
    return str(src)


def restart(record, root=None):
    platform, mode = record.get("platform", sys.platform), record["mode"]
    if root is not None:
        print("staged install: no service to restart")
        return
    if mode == "system":
        cmd = ["launchctl", "kickstart", "-k", f"system/{system_service.LABEL}"] if platform == "darwin" else ["systemctl", "restart", NAME]
    elif platform == "darwin":
        cmd = ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/dev.agent-dashboard"]
    elif platform == "win32":
        subprocess.run(["schtasks", "/End", "/TN", NAME], check=False)
        cmd = ["schtasks", "/Run", "/TN", NAME]
    else:
        cmd = ["systemctl", "--user", "restart", NAME]
    print("$ " + " ".join(cmd))
    subprocess.run(cmd, check=False)


def need_root(record, root):
    if record["mode"] == "system" and root is None and os.geteuid() != 0:
        raise SystemExit("this is a system install: run it with sudo")


def update(root=None):
    """Install again from the same source (pulling the repository first), then restart the service."""
    record = read_record()
    need_root(record, root)
    check_source(record, root)
    if record["mode"] == "system":  # as install.sh does: the service account reads root's program, never writes it
        os.umask(0o022)
    source = fetch(record)
    print(f"$ {sys.executable} -m pip install --upgrade {source}")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", source], check=True)
    restart(record, root)
    print("updated")


def uninstall(root=None):
    """Remove the service, the command and the program. The data (and on a system install, the account) stay."""
    record = read_record()
    need_root(record, root)
    platform = record.get("platform", sys.platform)
    if record["mode"] == "system":
        system_service.uninstall(platform, root)
    else:
        from . import agy_hook, service

        service.uninstall(platform, start=root is None)
        if agy_hook.remove_hook():  # a system install's hook is in its account's home: its command answers "ask" once the program is gone
            print(f"removed the dashboard's hook from {agy_hook.HOOKS_FILE}")
    path = link_path(record["mode"], root)
    if path.is_symlink() or path.exists():
        path.unlink()
        print(f"removed {path}")
    folder = base()
    if os.name == "nt":  # the running python is inside it: Windows will not delete an open file
        print(f"delete {folder} yourself once this window is closed")
    else:
        shutil.rmtree(folder, ignore_errors=True)
        print(f"removed {folder}")
    print("the data folder is kept" + (f", and so is the account {record['user']}" if record["mode"] == "system" else ""))
