#!/bin/sh
# agent-dashboard installer (Linux, macOS).
#   sudo sh install.sh [--user NAME] [--port N] [--host ADDR] [--yes] [--no-login]
#       an account of its own without privileges, a system service; the program in /opt/agent-dashboard (root's)
#   sh install.sh --user-install [--port N] [--host ADDR]
#       your own account, no sudo: the program in ~/.local/share/agent-dashboard, a service of your own
#   sudo sh install.sh --uninstall   |   sh install.sh --user-install --uninstall
#       the same as agent-dashboard uninstall: the service, the command and the program go; the data stays
# Afterwards: agent-dashboard update | agent-dashboard uninstall (with sudo for a system install).
# Run from a checkout it installs that checkout; run on its own it fetches the repository below.
set -eu

REPO_URL="https://github.com/taeckyung/agent-dashboard.git"  # the GitHub repository to fetch when run outside a checkout

MODE=system
if [ "${1:-}" = "--user-install" ]; then
    MODE=user
    shift
fi

if [ "$MODE" = system ] && [ "$(id -u)" -ne 0 ]; then
    echo "The system install needs sudo: sudo sh install.sh   (or, for your own account only: sh install.sh --user-install)" >&2
    exit 1
fi
if [ "$MODE" = user ] && [ "$(id -u)" -eq 0 ]; then
    echo "--user-install is for your own account: run it without sudo" >&2
    exit 1
fi

if [ "$MODE" = system ]; then
    BASE=/opt/agent-dashboard
else
    BASE="${XDG_DATA_HOME:-$HOME/.local/share}/agent-dashboard"
fi
if [ "${1:-}" = "--uninstall" ]; then
    [ -x "$BASE/venv/bin/agent-dashboard" ] || { echo "nothing installed in $BASE" >&2; exit 1; }
    exec "$BASE/venv/bin/agent-dashboard" uninstall
fi

PYTHON=""
for candidate in python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
        PYTHON=$(command -v "$candidate")
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "agent-dashboard needs Python 3.12 or newer, with venv." >&2
    echo "  Debian/Ubuntu: sudo apt install python3.12 python3.12-venv" >&2
    echo "  Fedora:        sudo dnf install python3.12" >&2
    echo "  macOS:         brew install python@3.12  (or the installer from python.org)" >&2
    exit 1
fi

if [ "$MODE" = system ]; then
    umask 022  # root's program: readable by the service account, writable by root only
    # Every folder above must be root's and closed to others (or sticky, like /tmp): else they could swap the install folder.
    "$PYTHON" -c '
import os, stat, sys
from pathlib import Path
above = Path(sys.argv[1]).parent.resolve()
for folder in [above, *above.parents]:
    s = os.stat(folder)
    if s.st_uid != 0 or (s.st_mode & 0o022 and not s.st_mode & stat.S_ISVTX):
        sys.exit(f"{folder} is not closed to other accounts, so they could replace {sys.argv[1]}: fix it first (chown root, chmod 755, setfacl -b)")
' "$BASE" || exit 1
    if [ -e "$BASE" ]; then  # left by an earlier install: it must be root's alone, or files planted in it would run as root
        "$PYTHON" -c 'import os, sys; s = os.lstat(sys.argv[1]); sys.exit(s.st_uid != 0 or s.st_mode & 0o022)' "$BASE" || {
            echo "$BASE exists but is not owned by root alone: remove it, then run this again" >&2
            exit 1
        }
    fi
    rm -rf "$BASE/venv"  # made afresh: nothing of an earlier venv is kept
fi
mkdir -p "$BASE"
if [ "$MODE" = system ]; then  # a default ACL inherited from above would make the whole tree writable by others, whatever the umask
    if command -v setfacl >/dev/null 2>&1; then setfacl -b "$BASE"; fi
    chmod 0755 "$BASE"
fi

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=""
if [ -f "$HERE/pyproject.toml" ] && [ -d "$HERE/agent_dashboard" ]; then
    SOURCE="$HERE"
    if [ "$MODE" = system ]; then  # root's own copy: update builds from it, never from a folder another account could change
        rm -rf "$BASE/src"
        mkdir "$BASE/src"
        cp -R "$HERE/pyproject.toml" "$HERE/README.md" "$HERE/LICENSE" "$HERE/agent_dashboard" "$BASE/src/"
        SOURCE="$BASE/src"
    fi
elif [ -n "$REPO_URL" ]; then
    command -v git >/dev/null 2>&1 || { echo "git is needed to fetch $REPO_URL" >&2; exit 1; }
    rm -rf "$BASE/src"
    git clone --depth 1 "$REPO_URL" "$BASE/src"
    SOURCE="$BASE/src"
    REPO="$REPO_URL"
else
    echo "Run install.sh from a checkout of the repository (git clone, then sh install.sh): no repository address is set in it yet." >&2
    exit 1
fi

"$PYTHON" -m venv "$BASE/venv"
"$BASE/venv/bin/python" -m pip install --quiet --upgrade pip
"$BASE/venv/bin/python" -m pip install --quiet "$SOURCE"

if [ "$MODE" = system ]; then
    exec "$BASE/venv/bin/agent-dashboard" finish-install --system --source "$SOURCE" --repo "$REPO" "$@"
fi
exec "$BASE/venv/bin/agent-dashboard" finish-install --source "$SOURCE" --repo "$REPO" "$@"
