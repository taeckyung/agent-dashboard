"""sudo agent-dashboard service install --system: run the dashboard as a dedicated account without privileges.

install.sh puts the program in a venv owned by root (/opt/agent-dashboard/venv) and calls this from it. This then makes
the account (no password, in no group that gives root), installs Claude Code and Antigravity CLI (agy) for it, makes a data folder only it can
read, and a system service (systemd unit or LaunchDaemon) that runs the root-owned program as that account. The account
cannot change the program it runs, so root may run the same program (agent-dashboard update) without risk.
Standard library only, and no import of store: run as root, nothing may land in root's own home.
"""

import os
import plistlib
import shlex
import stat
import subprocess
import sys
from pathlib import Path

NAME = "agent-dashboard"
LABEL = "dev.agent-dashboard"
# An account in any of these can become root (sudo, or a daemon or device that gives root): refused.
ADMIN_GROUPS = {"sudo", "wheel", "admin", "root", "docker", "lxd", "libvirt", "disk"}
CLAUDE_INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"  # Claude Code's own installer, run as the account
AGY_INSTALL = "curl -fsSL https://antigravity.google/cli/install.sh | bash"  # Antigravity CLI's own installer: ~/.local/bin/agy
# Run by the account (argv[1]: the folder to trust). agy asks about a folder missing from trustedWorkspaces, and a yes
# there goes on into its chat. Settings that are not what is expected are left alone (non-zero exit).
AGY_TRUST = """import json, sys
from pathlib import Path
path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
try:
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
except ValueError:
    data = None
folders = data.get("trustedWorkspaces", []) if isinstance(data, dict) else None
if not isinstance(folders, list):
    sys.exit(f"{path} is not what was expected: left as it is")
if sys.argv[1] not in folders:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps({**data, "trustedWorkspaces": [*folders, sys.argv[1]]}, indent=2, ensure_ascii=False), encoding="utf-8")
    if path.exists():
        tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)
"""


AGY_LOGIN_WAIT = 600  # seconds to sign in before agy's screen is closed anyway
# Run by the account (argv: agy, seconds to wait). agy has no login-only command (its headless mode never starts a
# sign-in), so its screen opens and is closed once the token file is there. Exit 0: signed in.
AGY_LOGIN = r"""import os, subprocess, sys, time
from pathlib import Path
token = Path.home() / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
signed_in = lambda: token.is_file() and token.stat().st_size > 0
if signed_in():
    print("Antigravity CLI is signed in already.")
    sys.exit(0)
os.chdir(Path.home())
screen = subprocess.Popen([sys.argv[1]])
deadline = time.monotonic() + float(sys.argv[2])
while screen.poll() is None and not signed_in() and time.monotonic() < deadline:
    time.sleep(0.5)
if screen.poll() is None:
    if signed_in():
        time.sleep(3)  # let agy finish writing what goes with the sign-in
    screen.terminate()
    try:
        screen.wait(10)
    except subprocess.TimeoutExpired:
        screen.kill()
        screen.wait()
    if sys.stdin.isatty():  # a closed screen cannot put the terminal back itself
        subprocess.run(["stty", "sane"])
        print("\033[<u\033[?1000l\033[?1006l\033[?2004l\033[?1049l\033[?25h", flush=True)
sys.exit(0 if signed_in() else 1)
"""


class Refused(SystemExit):
    pass


def sh(cmd, check=True, capture=False, stdin=None):
    """Run one command, showing it first."""
    print("$ " + " ".join(shlex.quote(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=check, text=True, capture_output=capture, stdin=stdin)


def as_user(user, *cmd, check=True, capture=False):
    """A command run as the account, with its own HOME."""
    return sh(["sudo", "-u", user, "-H", *cmd], check=check, capture=capture)


def home_of(user, system):
    try:
        import pwd  # POSIX only; the system install is too

        return Path(pwd.getpwnam(user).pw_dir)
    except (ImportError, KeyError):  # not created yet (or a staged install): where the account will live
        return Path("/Users" if system == "darwin" else "/home") / user


def paths(user, system):
    home = home_of(user, system)
    venv = Path(sys.prefix)  # the venv install.sh made and runs this from
    return {"home": home, "venv": venv, "data": home / f".{NAME}", "bin": venv / "bin" / NAME, "local_bin": home / ".local" / "bin"}


def writable_by_others(path, owner=0):
    """True when someone other than owner could change path. A link's own mode is always 777 and means nothing: only its
    owner counts (changing a link takes write access to its folder, which is checked as a folder)."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        return info.st_uid != owner
    return info.st_uid != owner or bool(info.st_mode & 0o022)


def check_program(where, owner=0):
    """The program the service runs must be root's alone: an account that could change it would get root at the next update.
    Checked: the install folder, the venv, its bin and the command, and every site-packages with the package in it."""
    venv = where["venv"]
    paths = [venv.parent, venv, venv / "bin", where["bin"]]
    for site in sorted(venv.glob("lib*/python*/site-packages")):
        paths += [site.parent.parent, site.parent, site, site / "agent_dashboard"]
    for folder in venv.parent.resolve().parents:  # anyone who can write a folder above could swap the install folder for their own
        info = folder.stat()
        if info.st_uid not in (0, owner) or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
            raise Refused(f"refusing: {folder} is writable by other accounts, so they could replace {venv.parent}. Fix its owner or mode first.")
    for path in paths:
        if not path.exists():
            continue
        if not writable_by_others(path, owner):
            continue
        raise Refused(f"refusing: {path} must be owned by root and writable by root only. Install with install.sh, which makes {venv.parent} that way.")


def check_account(user):
    """Refuse root, uid 0 under any name, accounts in a group that gives root, and accounts sudoers lets run sudo.
    Anything that cannot be read counts as a refusal. Returns True when the account exists already."""
    if user == "root":
        raise Refused("refusing to run the dashboard as root: pick an account without privileges (--user)")
    uid = subprocess.run(["id", "-u", user], capture_output=True, text=True)
    if uid.returncode != 0:
        return False
    if uid.stdout.strip() == "0":
        raise Refused(f"refusing account {user}: its uid is 0, so it is root under another name. Use another --user.")
    groups = subprocess.run(["id", "-nG", user], capture_output=True, text=True)
    if groups.returncode != 0 or not groups.stdout.split():
        raise Refused(f"refusing account {user}: its groups could not be read")
    bad = set(groups.stdout.split()) & ADMIN_GROUPS
    if bad:
        raise Refused(f"refusing account {user}: it is in {', '.join(sorted(bad))}, so the agents could become root. Use another --user.")
    # In the C locale sudo answers in English whatever the system's language; only its plain "not allowed" lets the account
    # pass. Its exit status is not used: it differs between sudo versions for an account without rights.
    allowed = subprocess.run(["sudo", "-l", "-U", user], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C", "LANG": "C"})
    if "is not allowed to run sudo" not in allowed.stdout + allowed.stderr:
        raise Refused(f"refusing account {user}: sudoers lets it run sudo (or that could not be checked). Use another --user.")
    return True


def create_account(user, system, home):
    if system == "darwin":
        taken = subprocess.run(["dscl", ".", "-list", "/Users", "UniqueID"], capture_output=True, text=True).stdout.split()
        ids = {int(v) for v in taken[1::2] if v.isdigit()}
        uid = next(n for n in range(601, 1000) if n not in ids)
        record = f"/Users/{user}"
        for key, value in (("Password", "*"), ("UserShell", "/bin/zsh"), ("RealName", "agent-dashboard service"), ("UniqueID", str(uid)), ("PrimaryGroupID", "20"), ("NFSHomeDirectory", str(home)), ("IsHidden", "1")):
            sh(["dscl", ".", "-create", record, key, value])
        sh(["createhomedir", "-c", "-u", user])
    else:  # no password is set: the account cannot log in with one
        sh(["useradd", "--create-home", "--shell", "/bin/bash", "--user-group", user])


def group_of(user, system, created):
    if created:
        return "staff" if system == "darwin" else user
    return subprocess.run(["id", "-gn", user], capture_output=True, text=True).stdout.strip() or user


def ensure_claude(user, yes, where):
    found = as_user(user, "bash", "-lc", f"command -v claude || test -x {where['local_bin'] / 'claude'}", check=False, capture=True).returncode == 0
    if found:
        return True
    print(f"Claude Code is not installed for {user}.", flush=True)
    if not yes:
        try:
            answer = input(f"Install it now for {user} with its official installer? [y/N] ").strip().lower()
        except EOFError:  # no terminal to answer from: the safe answer
            answer = ""
        if answer not in ("y", "yes"):
            print(f"Skipped. Install it later as {user}: sudo -u {user} -H bash -lc '{CLAUDE_INSTALL}'")
            return False
    as_user(user, "bash", "-lc", CLAUDE_INSTALL)
    return True


def ensure_agy(user, yes, where):
    found = as_user(user, "bash", "-lc", f"command -v agy || test -x {where['local_bin'] / 'agy'}", check=False, capture=True).returncode == 0
    if found:
        return True
    print(f"Antigravity CLI is not installed for {user}.", flush=True)
    if not yes:
        try:
            answer = input(f"Install it now for {user} with its official installer? [y/N] ").strip().lower()
        except EOFError:  # no terminal to answer from: the safe answer
            answer = ""
        if answer not in ("y", "yes"):
            print(f"Skipped. Install it later as {user}: sudo -u {user} -H bash -lc '{AGY_INSTALL}'")
            return False
    as_user(user, "bash", "-lc", AGY_INSTALL)
    return True


def python_as_user(user, where, what, script, *args):
    """One of the scripts above, run by the account with root's python: described, not shown in full."""
    cmd = ["sudo", "-u", user, "-H", str(where["venv"] / "bin" / "python"), "-I", "-c"]
    print(f"$ {' '.join(cmd)} <{what}>", flush=True)
    return subprocess.run([*cmd, script, *args], check=False).returncode == 0


def trust_home_for_agy(user, where):
    """True when agy's login screen, which opens in the account's home, will not ask whether to trust it."""
    return python_as_user(user, where, "trust the home folder in agy's settings", AGY_TRUST, str(where["home"]))


def systemd_unit(user, group, where, cmd):
    q = lambda value: '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    path = f"{where['local_bin']}:{where['venv'] / 'bin'}:/usr/local/bin:/usr/bin:/bin"
    return (
        "[Unit]\nDescription=agent-dashboard web workplace\nAfter=network-online.target\nWants=network-online.target\n\n"
        "[Service]\n"
        f"User={user}\nGroup={group}\nWorkingDirectory={where['home']}\n"
        f"Environment={q('AGENT_DASHBOARD_HOME=' + str(where['data']))}\nEnvironment={q('PATH=' + path)}\n"
        f"ExecStart={' '.join(arg if arg and not any(c in arg for c in ' \"\\') else q(arg) for arg in cmd)}\n"
        "NoNewPrivileges=yes\nPrivateTmp=yes\nProtectSystem=full\n"
        "Restart=on-failure\nRestartSec=5\n\n"
        "[Install]\nWantedBy=multi-user.target\n"
    )


def launch_daemon(user, where, cmd):
    return plistlib.dumps({
        "Label": LABEL,
        "UserName": user,
        "ProgramArguments": cmd,
        "WorkingDirectory": str(where["home"]),
        "EnvironmentVariables": {"AGENT_DASHBOARD_HOME": str(where["data"]), "HOME": str(where["home"]), "PATH": f"{where['local_bin']}:{where['venv'] / 'bin'}:/usr/local/bin:/usr/bin:/bin"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(where["data"] / "service.log"),
        "StandardErrorPath": str(where["data"] / "service.log"),
    })


def unit_file(system, root):
    if system == "darwin":
        return root / "Library" / "LaunchDaemons" / f"{LABEL}.plist"
    return root / "etc" / "systemd" / "system" / f"{NAME}.service"


def write_root_file(path, data):
    """A service definition: owned by root, readable by everyone, writable by root only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    tmp.chmod(0o644)
    tmp.replace(path)
    print(f"wrote {path}")


def start_service(system, path):
    if system == "darwin":
        sh(["chown", "root:wheel", str(path)])
        sh(["launchctl", "bootout", f"system/{LABEL}"], check=False, capture=True)  # an earlier copy; not loaded is fine
        sh(["launchctl", "bootstrap", "system", str(path)])
    else:
        sh(["systemctl", "daemon-reload"])
        sh(["systemctl", "enable", NAME])
        sh(["systemctl", "restart", NAME])  # starts it, or restarts a running one so a changed unit (port, --host) takes effect


def preflight(system, root):
    if system == "win32":
        raise Refused("The system install is not supported on Windows in v0.1: use 'agent-dashboard service install' for your own account.")
    if system not in ("linux", "darwin") and not system.startswith("linux"):
        raise Refused(f"no system install for {system}")
    if sys.version_info < (3, 12):
        raise Refused("agent-dashboard needs Python 3.12 or newer")
    if root is None and os.geteuid() != 0:
        raise Refused("the system install creates an account and a system service: run it with sudo")


def install(system, user=NAME, port=None, hosts=(), yes=False, login=True, root=None):
    """The system service for the program in this venv, in order. root: a folder standing in for / (a staged install, for tests)."""
    system = "linux" if system.startswith("linux") else system
    preflight(system, root)
    where = paths(user, system)
    if root is None:
        check_program(where)
    created = not check_account(user)
    if created:
        create_account(user, system, where["home"])
    group = group_of(user, system, created)
    have_claude = ensure_claude(user, yes, where)
    have_agy = ensure_agy(user, yes, where)
    as_user(user, "install", "-d", "-m", "0700", str(where["data"]))  # made by the account itself: no root write in its home
    cmd = [str(where["bin"]), "serve", *(["--port", str(port)] if port else []), *(a for h in hosts for a in ("--host", h))]
    path = unit_file(system, Path(root or "/"))
    write_root_file(path, launch_daemon(user, where, cmd) if system == "darwin" else systemd_unit(user, group, where, cmd))
    start_service(system, path)
    if login and have_claude:
        print(f"\nLog Claude Code in for {user}: sign in with the URL it shows.", flush=True)
        claude = ["sudo", "-u", user, "-i", str(where["local_bin"] / "claude"), "auth"]
        sh([*claude, "login"], check=False)
        if sh([*claude, "status"], check=False, capture=True).returncode != 0:  # captured: it names the account
            print(f"Claude Code is not logged in for {user}. Log in later with: {' '.join([*claude, 'login'])}")
    if login and have_agy:
        ask = "" if trust_home_for_agy(user, where) else " If it asks whether to trust the folder, answer yes."
        print(f"\nLog Antigravity CLI in for {user}: in the screen that opens, pick a login method and sign in in a browser (open the URL it prints).{ask} The screen closes by itself once you are signed in.", flush=True)
        agy = str(where["local_bin"] / "agy")
        if not python_as_user(user, where, "agy's sign-in, closed when it is done", AGY_LOGIN, agy, str(AGY_LOGIN_WAIT)):
            print(f"Antigravity CLI is not logged in for {user}. Log in later with: sudo -u {user} -i {agy}")
    url = f"http://127.0.0.1:{port or 8787}"
    password = ["sudo", "-u", user, "-H", NAME, "password"]
    print(f"\nagent-dashboard runs as {user}: open {url}")
    print(f"Until a dashboard password is set, every account on this machine can open {url} and run the agents.")
    if login:
        print("Set the dashboard password now (8 characters or more):", flush=True)
        sh(password, check=False)
    print(f"Set or change it any time with: {' '.join(password)}  (then restart the service to listen beyond 127.0.0.1)")


def uninstall(system, root=None):
    """Remove the service only. The account and its data stay."""
    system = "linux" if system.startswith("linux") else system
    preflight(system, root)
    path = unit_file(system, Path(root or "/"))
    if system == "darwin":
        sh(["launchctl", "bootout", f"system/{LABEL}"], check=False)
    else:
        sh(["systemctl", "disable", "--now", NAME], check=False)
    path.unlink(missing_ok=True)
    if system != "darwin":
        sh(["systemctl", "daemon-reload"])
    print("removed the service; the account and its data are kept (delete them yourself if you no longer need them)")
