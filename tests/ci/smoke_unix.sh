#!/bin/sh
# The system install for real, on a throwaway CI runner with passwordless sudo (Linux, macOS). Never run it on a machine
# you care about: it makes the account agent-dashboard, /opt/agent-dashboard and a system service, and removes them again.
#   sh tests/ci/smoke_unix.sh
# Prints PASS/FAIL per check and exits non-zero when any check fails.
set -u

PORT=18999
FAILED=0
HERE=$(cd "$(dirname "$0")/../.." && pwd)
OS=$(uname -s)
if [ "$OS" = Darwin ]; then HOME_DIR=/Users/agent-dashboard; else HOME_DIR=/home/agent-dashboard; fi

check() {  # check "name" command...
    name=$1
    shift
    if "$@" >/dev/null 2>&1; then echo "PASS $name"; else echo "FAIL $name"; FAILED=1; fi
}

http_code() {
    curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$1/" 2>/dev/null
}

wait_for() {  # wait_for PORT CODE: up to 60 s for the server to answer with CODE
    i=0
    while [ $i -lt 60 ]; do
        [ "$(http_code "$1")" = "$2" ] && return 0
        sleep 1
        i=$((i + 1))
    done
    return 1
}

as_root_limited() {  # as_root_limited SECONDS LOGFILE command...: run as root, killed after SECONDS; output in LOGFILE
    secs=$1
    log=$2
    shift 2
    sudo python3 -c '
import subprocess, sys
try:
    done = subprocess.run(sys.argv[3:], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=int(sys.argv[1]))
    out, code = done.stdout + done.stderr, done.returncode
except subprocess.TimeoutExpired as exc:  # its output may come as bytes even with text=True
    text = lambda part: part.decode(errors="replace") if isinstance(part, bytes) else (part or "")
    out, code = "TIMEOUT after " + sys.argv[1] + " s\n" + text(exc.stdout) + text(exc.stderr), 124
open(sys.argv[2], "w").write(out)
sys.exit(code)' "$secs" "$log" "$@"
    code=$?
    cat "$log"
    return $code
}

refused_with() {  # refused_with LOGFILE TEXT: the command failed, and for the expected reason
    grep -q "$2" "$1" && ! grep -q "^TIMEOUT" "$1"
}

tree_root_alone() {  # every file and folder under the path is root's and writable by root only (links are skipped)
    sudo python3 -c '
import os, stat, sys
bad = []
for folder, dirs, files in os.walk(sys.argv[1]):
    for name in [folder, *(os.path.join(folder, n) for n in dirs + files)]:
        s = os.lstat(name)
        if not stat.S_ISLNK(s.st_mode) and (s.st_uid != 0 or s.st_mode & 0o022):
            bad.append(name)
print("\n".join(bad[:20]))
sys.exit(1 if bad else 0)' "$1"
}

owned_by_root_alone() {  # the path is root's and no one else can write it
    sudo python3 -c 'import os, sys; s = os.lstat(sys.argv[1]); sys.exit(s.st_uid != 0 or s.st_mode & 0o022)' "$1"
}

echo "== sudo's own words, which check_account relies on (C locale)"
if [ "$OS" = Darwin ]; then  # dscl: sysadminctl may ask for a password
    for kv in "UserShell /bin/zsh" "UniqueID 690" "PrimaryGroupID 20" "NFSHomeDirectory /Users/smokeplain"; do
        sudo dscl . -create /Users/smokeplain $kv
    done
    sudo dscl . -create /Users/smokeplain Password '*'  # quoted: a bare * would turn into the file names here
else
    sudo useradd -m smokeplain
fi
sudo env LC_ALL=C LANG=C sudo -l -U smokeplain 2>&1 | tee /tmp/sudo-plain.txt
check "sudo -l -U says 'is not allowed to run sudo' for an account without rights" grep -q "is not allowed to run sudo" /tmp/sudo-plain.txt
sudo env LC_ALL=C LANG=C sudo -l -U "$(id -un)" 2>&1 | tee /tmp/sudo-admin.txt
check "sudo -l -U does not say it for an account with rights" sh -c '! grep -q "is not allowed to run sudo" /tmp/sudo-admin.txt'

echo "== /opt open to every account (as GitHub's Ubuntu runners have it): the install must refuse, before it builds anything"
sudo chmod 0777 /opt
ls -ld /opt
as_root_limited 120 /tmp/refuse-opt.txt sh "$HERE/install.sh" --no-login
check "the install refuses while /opt is writable by others, for that reason" refused_with /tmp/refuse-opt.txt "is not closed to other accounts"
check "nothing was made in /opt by the refused install" sh -c '[ ! -e /opt/agent-dashboard ]'
echo "== /opt as an ordinary system has it: root's, 755, no ACL"
if command -v setfacl >/dev/null 2>&1; then sudo setfacl -b /opt; fi
sudo chmod 0755 /opt
ls -ld /opt

echo "== install (stdin closed: the Claude Code question is answered 'no')"
sudo sh "$HERE/install.sh" --no-login --port "$PORT" </dev/null 2>&1 | tee /tmp/install.log
check "install.sh finishes" grep -q "agent-dashboard runs as agent-dashboard" /tmp/install.log
check "the account exists" id agent-dashboard
check "the account is in no admin group" sh -c '! id -nG agent-dashboard | grep -Eqw "sudo|wheel|admin|root|docker|lxd|libvirt|disk"'
if [ "$OS" = Darwin ]; then
    check "the account's password is locked (dscl Password *)" sh -c 'dscl . -read /Users/agent-dashboard Password | grep -q "Password: \*"'
    check "the account is hidden" sh -c 'dscl . -read /Users/agent-dashboard IsHidden | grep -q 1'
else
    check "the account has no usable password" sh -c 'sudo getent shadow agent-dashboard | cut -d: -f2 | grep -Eq "^(!|\*)"'
fi
check "/opt/agent-dashboard is root's alone" owned_by_root_alone /opt/agent-dashboard
check "the venv is root's alone" owned_by_root_alone /opt/agent-dashboard/venv
check "the source copy is root's alone" owned_by_root_alone /opt/agent-dashboard/src
sudo ls -la /opt/agent-dashboard /opt/agent-dashboard/src /opt/agent-dashboard/venv 2>&1 | head -40 > /tmp/opt-after-install.txt
check "every file under /opt/agent-dashboard is root's and writable by root only" tree_root_alone /opt/agent-dashboard
check "the account cannot write into the venv" sh -c '! sudo -u agent-dashboard touch /opt/agent-dashboard/venv/smoke-written'
check "the account cannot write into the installed package" sh -c '! sudo -u agent-dashboard sh -c "touch /opt/agent-dashboard/venv/lib/python3*/site-packages/agent_dashboard/smoke-written"'
check "the account cannot write into the source copy" sh -c '! sudo -u agent-dashboard touch /opt/agent-dashboard/src/smoke-written' 
check "the command is linked from /usr/local/bin into /opt" sh -c '[ "$(readlink /usr/local/bin/agent-dashboard)" = /opt/agent-dashboard/venv/bin/agent-dashboard ]'
check "the data folder is the account's, mode 700" sh -c "sudo python3 -c 'import os, pwd, sys; s = os.stat(sys.argv[1]); sys.exit(pwd.getpwuid(s.st_uid).pw_name != \"agent-dashboard\" or s.st_mode & 0o777 != 0o700)' $HOME_DIR/.agent-dashboard"
check "the dashboard answers on 127.0.0.1 (303 to /setup)" wait_for "$PORT" 303
if [ "$OS" = Darwin ]; then
    check "the LaunchDaemon is loaded" sudo launchctl print system/dev.agent-dashboard
    check "the LaunchDaemon runs as the account" sh -c 'sudo launchctl print system/dev.agent-dashboard | grep -q "username = agent-dashboard"'
else
    check "the service is active" systemctl is-active --quiet agent-dashboard
    check "the service runs as the account" sh -c '[ "$(systemctl show -p User --value agent-dashboard)" = agent-dashboard ]'
    check "the service has NoNewPrivileges" sh -c '[ "$(systemctl show -p NoNewPrivileges --value agent-dashboard)" = yes ]'
    check "the server process is the account's" sh -c 'ps -o user= -p "$(systemctl show -p MainPID --value agent-dashboard)" | grep -q agent-dashboard'
fi

echo "== refusals"
sudo usermod -aG sudo smokeplain 2>/dev/null || sudo dseditgroup -o edit -a smokeplain -t user admin 2>/dev/null || true
as_root_limited 120 /tmp/refuse-admin.txt /opt/agent-dashboard/venv/bin/agent-dashboard service install --system --user smokeplain --no-login
check "an existing account in an admin group is refused, for that reason" refused_with /tmp/refuse-admin.txt "refusing account smokeplain"
as_root_limited 20 /tmp/refuse-root.txt /usr/local/bin/agent-dashboard serve --port 18990
check "serve as root refuses to start, for that reason" refused_with /tmp/refuse-root.txt "refusing to run as root"

echo "== run again with another port: the service restarts on it"
sudo sh "$HERE/install.sh" --no-login --port 18998 </dev/null >/tmp/install2.log 2>&1
check "the dashboard answers on the new port" wait_for 18998 303

echo "== update"
sudo agent-dashboard update </dev/null 2>&1 | tee /tmp/update.log
check "update finishes" grep -q "^updated" /tmp/update.log
check "the dashboard answers after the update" wait_for 18998 303
check "the program is still root's alone after the update" owned_by_root_alone /opt/agent-dashboard/venv

echo "== uninstall"
sudo agent-dashboard uninstall </dev/null 2>&1 | tee /tmp/uninstall.log
check "the program folder is gone" sh -c '[ ! -e /opt/agent-dashboard ]'
check "the command link is gone" sh -c '[ ! -e /usr/local/bin/agent-dashboard ] && [ ! -L /usr/local/bin/agent-dashboard ]'
if [ "$OS" = Darwin ]; then
    check "the LaunchDaemon is gone" sh -c '! sudo launchctl print system/dev.agent-dashboard'
else
    check "the unit is gone" sh -c '[ ! -e /etc/systemd/system/agent-dashboard.service ]'
fi
check "the account stays" id agent-dashboard
check "the data folder stays" sudo test -d "$HOME_DIR/.agent-dashboard"
check "nothing answers on the port any more" sh -c '[ "$(http_code 18998)" != 303 ]'

if [ $FAILED -ne 0 ]; then
    echo "== for the diagnosis: the first install's log and the folders it left"
    head -60 /tmp/install.log
    echo "-- /opt right after the first install:"
    cat /tmp/opt-after-install.txt
    echo "SOME CHECKS FAILED"
    exit 1
fi
echo "ALL PASSED"
