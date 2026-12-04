"""Configuration, agent definitions and saved state shared by the bot's modules."""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import yaml

PKG = Path(__file__).resolve().parent  # the code; nothing is written here
BASE = Path(os.environ.get("AGENT_DASHBOARD_HOME") or Path.home() / ".agent-dashboard").expanduser().resolve()  # the data
BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
if os.name != "nt":
    BASE.chmod(0o700)  # logs, state and keys: the owner's alone, also where home folders are open to others


def claude_cmd():
    """The command that starts Claude Code: the claude_bin path, or claude_bin as a list (e.g. [python, cli.js] on Windows,
    where a .cmd shim would break arguments that hold line breaks), or the claude found on PATH."""
    value = CFG.get("claude_bin")
    return [str(part) for part in value] if isinstance(value, list) and value else [CLAUDE]


def private_dir(name):
    """A folder under BASE for secrets, owner-only."""
    path = BASE / name
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def write_private(path, text):
    """Write a file only its owner can read: the mode is set when it is created, never after."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    tmp.replace(path)
CONFIG_FILE = BASE / "config.yaml"  # optional: every key has a default
SETTINGS_FILE = BASE / "settings.json"  # what /setup and /settings saved; wins over config.yaml for the keys it holds, unless empty
WEB_KEYS = ("claude_bin", "default_cwd", "language", "setup_done")  # the keys the web pages change
YAML_CFG = (yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) if CONFIG_FILE.exists() else None) or {}


def merged(saved):
    """config.yaml, then what the web saved on top. An empty web value means "not set here": it never hides config.yaml's
    (a claude field left empty in /setup must not hide a claude_bin list added to config.yaml later)."""
    return {**YAML_CFG, **{key: value for key, value in saved.items() if value != ""}}


CFG = merged(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {})
LANG = CFG.get("language") or "en"  # en or ko: the pages, the notes and the agents' instructions
SETUP_DONE = bool(CFG.get("setup_done") or CONFIG_FILE.exists())  # a hand-written config.yaml counts as set up
ALLOWED_USERS = set(CFG.get("allowed_users") or [])  # Slack member IDs; only the Slack front reads this
LOG_DIR = Path(CFG.get("log_dir") or BASE / "logs").expanduser()
WORK_DIR = Path(CFG.get("work_dir") or BASE / "work").expanduser()
DEFAULT_CWD = CFG.get("default_cwd")
INBOX = WORK_DIR / "inbox"  # files the user attached in Slack
INBOX.mkdir(parents=True, exist_ok=True)
MAX_ATTACHMENT = 20 * 1024 * 1024
UPLOAD_DIRS = [Path(d).expanduser() for d in CFG.get("upload_dirs", [])]
MAX_ROUNDS = int(CFG.get("max_rounds", 10))
ROUTER = CFG.get("router", True)
ROUTER_MODEL = CFG.get("router_model", "haiku")
CLAUDE = (CFG.get("claude_bin") if isinstance(CFG.get("claude_bin"), str) else None) or shutil.which("claude") or "claude"
AGY_HOME_BIN = Path.home() / ".local" / "bin" / "agy"  # where agy's installer puts it, often not on a service's PATH
AGY = (CFG.get("agy_bin") if isinstance(CFG.get("agy_bin"), str) else None) or shutil.which("agy") or (str(AGY_HOME_BIN) if AGY_HOME_BIN.exists() else None)
AGY_PREFIX = "gemini-"  # models run by agy; every other model by Claude Code
AGY_TIMEOUT = 60  # seconds for 'agy models'
STATE_FILE = BASE / "state.json"
AGENTS_FILE = BASE / "agents.json"
TOOLS = ["Read", "Glob", "Grep", "WebSearch", "WebFetch", "Edit", "Write", "Bash"]
NAME_RE = re.compile(r"[\w-]{1,20}")
NEW = "__new__"
MODELS = ["opus", "sonnet", "haiku"]
DEFAULT_MODEL = "__default__"
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
RESET = ("기본", "default")  # value that drops a per-thread /model / /effort choice
MODEL_RE = re.compile(r"[A-Za-z0-9][\w.\[\]-]*")
MAX_BUDGET = CFG.get("max_budget_usd")  # per claude run, not per session
MAX_TURNS = CFG.get("max_turns")
UPDATE_LIMIT = 3000  # bytes; chat.update rejects longer text with msg_too_long
LIVE_CHUNK = 900  # characters per live message; Korean is 3 bytes each
HEARTBEAT = 30  # seconds of silence before the live message shows elapsed time
STREAM_INTERVAL = float(CFG.get("stream_interval_sec", 3))
SUMMARY_MODEL = CFG.get("summary_model", "haiku")
SUMMARY_INTERVAL = float(CFG.get("summary_interval_sec", 20))
UPLOAD_RE = re.compile(r"^UPLOAD:\s*(.+?)\s*$", re.MULTILINE)
INSTANCE_RE = re.compile(r"[\w-]+(#[1-9])?")  # agent name, optionally a numbered copy
HANDOFF_RE = re.compile(r"^HANDOFF:\s*(.+?)\s*$", re.MULTILINE)
ASK_RE = re.compile(r"^ASK:\s*(.+?)\s*$", re.MULTILINE)  # what the agent needs from the user to go on
MENTION_RE = re.compile(r"@([\w-]+(?:#[1-9])?)(?![\w#])")
SKILL_RE = re.compile(r"(/[\w:-]+)(.*)", re.DOTALL)  # "/skill args"
TARGET_RE = re.compile(r"\s*@(모두|all|[\w-]+(?:#[1-9])?)(?![\w#])")
# Commands the bot answers itself, as "/name". clear, compact, model and effort win over Claude Code's own,
# which would act on one throwaway process.
COMMANDS = ("agents", "assign", "cwd", "stop", "model", "effort", "usage", "clear", "compact", "plan", "btw", "help")
THREAD_ONLY = ("/model", "/effort", "/clear", "/compact")
PLAN_RE = re.compile(r"/plan\s+(.+)", re.DOTALL)


DEFAULTS = PKG / "defaults"  # role sets: one folder per language, each an agents.json and agents/*.md
BUNDLES = ("en", "ko")


def install_bundle(bundle):
    """Replace the roles with a bundled set. Role files of agents not in the set are kept under agents/_deleted."""
    source = DEFAULTS / bundle
    roles = BASE / "agents"
    trash = roles / "_deleted"
    roles.mkdir(exist_ok=True)
    for old in roles.glob("*.md"):
        new = source / "agents" / old.name
        if not new.exists() or new.read_bytes() != old.read_bytes():  # gone from the set, or changed by the user: kept
            trash.mkdir(exist_ok=True)
            shutil.copy(old, trash / old.name)
        if not new.exists():
            old.unlink()
    for role in (source / "agents").glob("*.md"):
        shutil.copy(role, roles / role.name)
    shutil.copy(source / "agents.json", AGENTS_FILE)
    AGENTS.clear()
    AGENTS.update(json.loads(AGENTS_FILE.read_text(encoding="utf-8")))
    pick_roles()


def load_agents():
    """agents.json is the source of truth once it exists. The first run seeds it from config.yaml, else from the role set of LANG."""
    if AGENTS_FILE.exists():
        return json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    if CFG.get("agents"):  # role files come from the set of LANG where it has them, else from role_text()'s fallback
        roles = BASE / "agents"
        roles.mkdir(exist_ok=True)
        for name in CFG["agents"]:
            bundled = DEFAULTS / (LANG if LANG in BUNDLES else "en") / "agents" / f"{name}.md"
            if bundled.exists() and not (roles / bundled.name).exists():
                shutil.copy(bundled, roles / bundled.name)
        return dict(CFG["agents"])
    install_bundle(LANG if LANG in BUNDLES else "en")
    return dict(AGENTS)


def pick_roles():
    """LEAD answers unaddressed messages first; SUMMARY_AGENTS' running turns are shown as a summary on the web.
    config.yaml may name them; otherwise the agents marked "lead" and "summary" in agents.json."""
    global LEAD, SUMMARY_AGENTS
    LEAD = CFG.get("lead") or next((n for n, a in AGENTS.items() if a.get("lead")), next(iter(AGENTS), ""))
    SUMMARY_AGENTS = CFG.get("summary_agents") or [n for n, a in AGENTS.items() if a.get("summary")]


AGENTS = {}
LEAD, SUMMARY_AGENTS = "", []
AGENTS.update(load_agents())
pick_roles()


def apply(**changes):
    """Save settings from the web (keys of WEB_KEYS) and use them at once."""
    global CLAUDE, DEFAULT_CWD, LANG, SETUP_DONE
    saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
    saved.update({k: v for k, v in changes.items() if k in WEB_KEYS})
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)
    CFG.clear()
    CFG.update(merged(saved))
    CLAUDE = (CFG.get("claude_bin") if isinstance(CFG.get("claude_bin"), str) else None) or shutil.which("claude") or "claude"
    DEFAULT_CWD = CFG.get("default_cwd") or None
    LANG = CFG.get("language") or "en"
    SETUP_DONE = bool(CFG.get("setup_done") or CONFIG_FILE.exists())


def save_agents():
    tmp = AGENTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(AGENTS, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(AGENTS_FILE)


def base(name):
    """Agent behind an instance id: '연구원#2' is a second copy of '연구원'."""
    return name.split("#")[0]


def asks_user(name, members):
    """Whether the agent asks the user itself: only the lead does, when it is in the channel. Otherwise (no lead, or a channel without it) everyone does."""
    return not LEAD or LEAD not in members or base(name) == LEAD


def role_text(name):
    """The role file of an agent; one line naming the role when the file is missing (an agent defined in config.yaml only)."""
    path = role_path(name)
    return path.read_text(encoding="utf-8").strip() if path.exists() else f"Role: {name}."


def role_path(name):
    return BASE / "agents" / f"{name}.md"


def load_state():
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    for key in ("channels", "sessions", "threads", "cursors", "cwd", "overrides", "engines"):
        state.setdefault(key, {})
    return state


STATE = load_state()


def engine_of(model):
    """"agy" for a Gemini model, "claude" for every other (and for no model: Claude Code's default)."""
    return "agy" if model and model.startswith(AGY_PREFIX) else "claude"


AGY_MODELS = None  # the Gemini models agy offered: asked until it gives some (e.g. once signed in), then kept
AGY_RETRY = 300  # seconds between asks while agy gives none
AGY_ASKED = 0.0  # time.monotonic() of the last ask that gave none


def models():
    """The models to choose from: Claude Code's aliases, then the Gemini models of 'agy models'. Without agy, the aliases."""
    global AGY_MODELS, AGY_ASKED
    if AGY_MODELS is None and AGY and (not AGY_ASKED or time.monotonic() - AGY_ASKED > AGY_RETRY):
        found = []
        try:
            out = subprocess.run([AGY, "models"], capture_output=True, text=True, timeout=AGY_TIMEOUT, stdin=subprocess.DEVNULL).stdout
            found = [line.split()[0] for line in out.splitlines() if line.startswith(AGY_PREFIX)]
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"agy models failed: {exc!r}", flush=True)
        if found:
            AGY_MODELS = found
        else:
            AGY_ASKED = time.monotonic()
    return MODELS + (AGY_MODELS or [])


STATE_LOCK = threading.RLock()  # save_state is called from the event loop and from HTTP threads


def save_state():
    """Write STATE whole. One writer at a time, each with a temporary file of its own: two writers once shared one name,
    and the second found it gone (FileNotFoundError), which lost the message being recorded."""
    with STATE_LOCK:
        data = json.dumps(STATE, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=STATE_FILE.parent, prefix=STATE_FILE.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, STATE_FILE)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def record(channel_name, thread, speaker, text, kind=None):
    """Append one message to the thread transcript and to the markdown log. kind is the activity type the board reads."""
    STATE["threads"].setdefault(thread, []).append([speaker, text])
    save_state()
    day = dt.datetime.fromtimestamp(float(thread)).strftime("%Y-%m-%d")
    path = LOG_DIR / channel_name / f"{day}_{thread}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"### {speaker} ({stamp}){f' [{kind}]' if kind else ''}\n\n{text}\n\n")
