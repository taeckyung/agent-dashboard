"""sh install.sh --user-install, for real, in a temporary home: venv, link, user service, then update and uninstall.

Only the service manager (systemctl, launchctl) is a fake that logs its arguments. pip really installs from this
checkout, so the test needs the package index (or a pip cache) for the dependencies.
Also: the system install refuses without sudo, a copy outside a checkout with no repository address stops, and
install.ps1 (not run here: no PowerShell) has the same shape.

Run: python3 tests/test_installer.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
FAILED = []
FAKE = '#!/bin/sh\necho "$(basename "$0") $*" >> "$FAKE_LOG"\nexit 0\n'


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        FAILED.append(name)


def main():
    if os.name == "nt":
        print("SKIP install.sh is for Linux and macOS")
        sys.exit(0)
    tmp = Path(tempfile.mkdtemp(prefix="agent-dashboard-installer-")).resolve()  # as the code sees it: /private/var on macOS, long names on Windows
    try:
        home, bin_dir, log = tmp / "home", tmp / "bin", tmp / "calls.log"
        home.mkdir()
        bin_dir.mkdir()
        for name in ("systemctl", "launchctl"):
            (bin_dir / name).write_text(FAKE)
            (bin_dir / name).chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "AGENT_DASHBOARD", "PYTHON", "VIRTUAL_ENV"))}
        # Without the folders that hold a real agent-dashboard: once the test's own link is gone (or was never made),
        # "agent-dashboard uninstall" would find the machine's install on PATH and delete it.
        path = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if d and not (Path(d) / "agent-dashboard").exists())
        env |= {"HOME": str(home), "PATH": f"{bin_dir}{os.pathsep}{home / '.local' / 'bin'}{os.pathsep}{path}", "FAKE_LOG": str(log)}
        base = home / ".local" / "share" / "agent-dashboard"
        link = home / ".local" / "bin" / "agent-dashboard"
        darwin = sys.platform == "darwin"
        unit = home / ("Library/LaunchAgents/dev.agent-dashboard.plist" if darwin else ".config/systemd/user/agent-dashboard.service")

        refused = subprocess.run(["sh", str(SRC / "install.sh")], env=env, capture_output=True, text=True, timeout=60)
        check("the system install without sudo stops at once and names the user install", refused.returncode != 0 and "sudo" in refused.stderr and "--user-install" in refused.stderr)

        done = subprocess.run(["sh", str(SRC / "install.sh"), "--user-install", "--port", "18998"], env=env, capture_output=True, text=True, timeout=600)
        check("the user install succeeds" + ("" if done.returncode == 0 else f": {done.stderr[-800:]}"), done.returncode == 0)
        check("the program is in a venv under ~/.local/share/agent-dashboard", (base / "venv" / "bin" / "agent-dashboard").is_file())
        check("the command is linked in ~/.local/bin", link.is_symlink() and Path(os.readlink(link)) == base / "venv" / "bin" / "agent-dashboard")
        text = unit.read_text(errors="replace") if unit.exists() else ""
        check("a service of the user's own runs that venv on the given port", str(base / "venv" / "bin" / "python") in text and "18998" in text)
        calls = log.read_text() if log.exists() else ""
        check("the service is started", ("launchctl bootstrap" in calls) if darwin else ("systemctl --user enable agent-dashboard" in calls and "systemctl --user restart agent-dashboard" in calls))
        record = json.loads((base / "install.json").read_text()) if (base / "install.json").exists() else {}
        check("install.json records a user install from this checkout", record.get("mode") == "user" and record.get("source") == str(SRC) and record.get("repo") == "")
        version = subprocess.run(["agent-dashboard", "--help"], env=env, capture_output=True, text=True)
        check("agent-dashboard runs from PATH right after the install", version.returncode == 0 and "update" in version.stdout)

        log.unlink(missing_ok=True)
        again = subprocess.run(["sh", str(SRC / "install.sh"), "--user-install", "--port", "18997"], env=env, capture_output=True, text=True, timeout=600)
        calls = log.read_text() if log.exists() else ""
        text = unit.read_text(errors="replace") if unit.exists() else ""
        check("running the user install again rewrites the service and restarts it, so the new port takes effect", again.returncode == 0 and "18997" in text and (("launchctl bootout" in calls) if darwin else ("systemctl --user restart agent-dashboard" in calls)))

        log.unlink(missing_ok=True)
        done = subprocess.run(["agent-dashboard", "update"], env=env, capture_output=True, text=True, timeout=600)
        calls = log.read_text() if log.exists() else ""
        check("update installs again from the same source and restarts the service", done.returncode == 0 and "pip install" in done.stdout and str(SRC) in done.stdout and ("kickstart" in calls if darwin else "systemctl --user restart agent-dashboard" in calls))

        data = home / ".agent-dashboard"
        hooks = home / ".gemini" / "config" / "hooks.json"  # agy's hooks: the dashboard's entry next to one of the user's
        hooks.parent.mkdir(parents=True)
        hooks.write_text(json.dumps({"mine": {"PreToolUse": []}, "agent-dashboard": {"PreToolUse": []}}))
        done = subprocess.run(["agent-dashboard", "uninstall"], env=env, capture_output=True, text=True, timeout=120)
        check("uninstall removes the service, the link and the program", done.returncode == 0 and not unit.exists() and not link.exists() and not base.exists())
        check("uninstall keeps the data folder", data.is_dir() and "kept" in done.stdout)
        check("uninstall takes the dashboard's hook out of agy's hooks, the user's stay", json.loads(hooks.read_text()) == {"mine": {"PreToolUse": []}})
        subprocess.run(["sh", str(SRC / "install.sh"), "--user-install"], env=env, capture_output=True, text=True, timeout=600)
        done = subprocess.run(["sh", str(SRC / "install.sh"), "--user-install", "--uninstall"], env=env, capture_output=True, text=True, timeout=120)
        check("install.sh --uninstall does what agent-dashboard uninstall does", done.returncode == 0 and not unit.exists() and not link.exists() and not base.exists() and data.is_dir())

        alone = tmp / "alone"
        alone.mkdir()
        original = (SRC / "install.sh").read_text()
        (alone / "install.sh").write_text(original.replace(original.split("REPO_URL=", 1)[1].split("\n", 1)[0], '""'))
        done = subprocess.run(["sh", str(alone / "install.sh"), "--user-install"], env=env, capture_output=True, text=True, timeout=60)
        check("outside a checkout with no repository address set, install.sh stops and says why", done.returncode != 0 and "checkout" in done.stderr and not (base / "venv").exists())
        (alone / "install.sh").write_text(original.replace(original.split("REPO_URL=", 1)[1].split("\n", 1)[0], f'"{SRC}"'))  # this checkout as the repository: no network
        done = subprocess.run(["sh", str(alone / "install.sh"), "--user-install"], env=env, capture_output=True, text=True, timeout=600)
        record = json.loads((base / "install.json").read_text()) if (base / "install.json").exists() else {}
        check("run on its own, install.sh clones the repository into ~/.local/share/agent-dashboard/src and installs it" + ("" if done.returncode == 0 else f": {done.stderr[-500:]}"),
              done.returncode == 0 and (base / "src" / ".git").is_dir() and record.get("repo") == str(SRC) and record.get("source") == str(base / "src"))
        subprocess.run(["agent-dashboard", "uninstall"], env=env, capture_output=True, text=True, timeout=120)

        script = (SRC / "install.sh").read_text()
        top = [line for line in script.splitlines() if line.startswith("REPO_URL=")]
        check("install.sh: the repository address is one variable near the top, set to the public repository", len(top) == 1 and script.index("REPO_URL=") < script.index("PYTHON=") and "github.com/taeckyung/agent-dashboard" in top[0])
        system = script[script.index('if [ "$MODE" = system ]; then\n    BASE='):]
        check("install.sh: the system install puts root's program in /opt/agent-dashboard with umask 022 (the service account reads, never writes)", 'BASE=/opt/agent-dashboard' in system and "umask 022" in script)
        check("install.sh: the system install never runs anything as the service account before finish-install", "sudo -u" not in script)
        check("install.sh refuses a system install under a folder others can write (non-sticky), before it builds anything", "S_ISVTX" in script and script.index("S_ISVTX") < script.index('-m venv "$BASE/venv"'))
        check("install.sh drops inherited ACLs on the folder it makes, so the tree follows umask 022", 'setfacl -b' in script)
        check("T1: install.sh copies a checkout into root's /opt/agent-dashboard/src and installs from that copy", 'cp -R' in script and '"$BASE/src"' in script and script.index('"$BASE/src"') < script.index('pip install --quiet "$SOURCE"'))
        check("T2: install.sh refuses an /opt/agent-dashboard it does not own alone, and makes the venv afresh", "st_uid" in script and 'rm -rf "$BASE/venv"' in script)
        check("install.sh: no package index name is installed (only a checkout or the repository)", "pip install --quiet agent-dashboard" not in script and "pip install --quiet \"$SOURCE\"" in script)
        ps1 = (SRC / "install.ps1").read_text() if (SRC / "install.ps1").exists() else ""
        check("install.ps1: one repository variable at the top, Python 3.12+ through py, a venv in LOCALAPPDATA, then finish-install",
              ps1.count("$RepoUrl = ") == 1 and '"3.12"' in ps1 and "LOCALAPPDATA" in ps1 and "finish-install" in ps1 and "pip install --quiet agent-dashboard" not in ps1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
