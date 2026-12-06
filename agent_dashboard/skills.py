"""Slash commands and skills: what the input box offers after '/', and the skills made in the web workplace.

The names come from Claude Code itself (the first line a run prints lists them), so the menu shows what an
agent can really run. Descriptions are read from the files those names come from, as far as they are found.
"""

import datetime as dt
import json
import re
import shutil
import time
from pathlib import Path

from . import runner
from . import store
from .i18n import t
from .store import AGENTS, CFG, COMMANDS, WORK_DIR

SKILLS_DIR = Path(CFG.get("skills_dir") or "~/.claude/skills").expanduser()  # personal skills: one folder each, with a SKILL.md
NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
NAME_MAX, DESC_MAX, BODY_MAX = 40, 300, 20000
MARK = ".made-in-web"  # a file in the folder of a skill that was made here: only those are changed or removed here
SLASH_RE = re.compile(r"/([\w:-]+)(\s.*)?", re.DOTALL)  # "/name args": one word after the slash, so a path is not a command
FRESH = 600  # seconds the list read from Claude Code is used before it is read again
# Commands the workplace answers itself. The first four replace Claude Code's own, which would act on a throwaway process.
OWN = {
    "model": "이 세션의 모델 지정. 이름 없이 쓰면 현재 값, '기본'은 해제",
    "effort": "이 세션의 추론 강도 (low, medium, high, xhigh, max)",
    "compact": "@이름 에이전트의 세션 압축",
    "clear": "이 세션의 에이전트 세션을 모두 초기화",
    "stop": "진행 중인 작업 중단",
    "usage": "지금의 사용량과 초기화 시각",
    "btw": "@이름 곁가지 질문: 진행 중인 작업을 멈추지 않고 답만 받음",
    "agents": "에이전트 목록과 이 주제의 배정",
    "plan": "계획 모드로 실행: 계획을 먼저 받고 승인",
    "assign": "이 주제에 에이전트 배정 (이름1 이름2)",
    "cwd": "이 주제의 작업 폴더. 경로 없이 쓰면 현재 값, 'reset'은 해제",
    "rewind": "@이름 에이전트의 마지막 턴 이전으로 파일 되돌리기",
    "help": "명령 사용법",
}
CACHE = {"at": 0.0, "names": [], "skills": set(), "plugins": [], "notes": {}}


def front(path):
    """(name, description) from the front matter of a skill or command file. Missing parts are empty."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return "", ""
    block = re.match(r"---\s*\n(.*?)\n---", text, re.DOTALL)
    found = dict(re.findall(r"^(name|description):[ \t]*(.*)$", block.group(1), re.MULTILINE)) if block else {}
    clean = lambda value: " ".join(value.strip().strip("\"'").split())
    return clean(found.get("name", "")), clean(found.get("description", ""))


def notes(plugins):
    """Descriptions by command name, from the folders the names come from: personal, project, and each plugin."""
    out = {}
    roots = [SKILLS_DIR, Path(store.DEFAULT_CWD or WORK_DIR) / ".claude" / "skills"]
    for root in roots:
        for file in root.glob("*/SKILL.md"):
            out.setdefault(file.parent.name, front(file)[1])
    for root in (Path("~/.claude/commands").expanduser(), Path(store.DEFAULT_CWD or WORK_DIR) / ".claude" / "commands"):
        for file in root.glob("*.md"):
            out.setdefault(file.stem, front(file)[1])
    for plugin in plugins:
        base, name = Path(str(plugin.get("path") or "")), plugin.get("name")
        if not name or not base.is_dir():
            continue
        for file in [*base.glob("SKILL.md"), *base.glob("skills/**/SKILL.md")]:
            given, text = front(file)
            out.setdefault(f"{name}:{given or (name if file.parent == base else file.parent.name)}", text)
        for file in base.glob("commands/*.md"):
            out.setdefault(f"{name}:{file.stem}", front(file)[1])
    return out


async def refresh():
    """Ask Claude Code what it has. '/usage' is answered by the CLI itself: no model call, no cost."""
    cwd = Path(store.DEFAULT_CWD or WORK_DIR)
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        out = await runner.call([*store.claude_cmd(), "-p", "--output-format", "stream-json", "--verbose"], cwd, b"/usage", 60)
    except Exception as exc:
        print(f"command list not read: {exc!r}", flush=True)
        return
    for raw in out.splitlines():
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("subtype") == "init" and isinstance(event.get("slash_commands"), list):
            plugins = [p for p in event.get("plugins") or [] if isinstance(p, dict)]
            CACHE.update(at=time.monotonic(), names=[str(n) for n in event["slash_commands"]], skills={str(n) for n in event.get("skills") or []}, plugins=plugins)
            CACHE["notes"] = notes(plugins)
            return


def catalog():
    """What '/' offers: the workplace's own commands, then what Claude Code listed. Cached; refresh() fills it."""
    rows = [{"name": name, "desc": t(desc), "kind": t("명령")} for name, desc in OWN.items()]
    mine = made()
    for name in dict.fromkeys([*CACHE["names"], *mine]):  # a skill made a moment ago is offered before the next refresh
        if name in COMMANDS:
            continue
        kind = t("내 스킬") if name in mine else t("스킬") if name in CACHE["skills"] else "Claude Code"
        rows.append({"name": name, "desc": CACHE["notes"].get(name) or (front(SKILLS_DIR / name / "SKILL.md")[1] if name in mine else ""), "kind": kind})
    return rows


def stale():
    return not CACHE["names"] or time.monotonic() - CACHE["at"] > FRESH


def kind(text):
    """What '/name args' is: "command" for the workplace's own, "skill" for a known skill or Claude Code command.

    None for anything else, a plain message: '/tmp 폴더 정리해줘' is something to say, not something to run.
    """
    match = SLASH_RE.fullmatch(text.strip())
    if not match:
        return None
    name = match.group(1)
    if name in COMMANDS:
        return "command"
    return "skill" if name in CACHE["names"] or name in made() else None


def made():
    """Names of the skills made here, as they are on disk now."""
    return sorted(p.parent.name for p in SKILLS_DIR.glob(f"*/{MARK}") if (p.parent / "SKILL.md").is_file()) if SKILLS_DIR.is_dir() else []


def read(name):
    """(description, body) of a skill made here, or None."""
    if name not in made():
        return None
    text = (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")
    return front(SKILLS_DIR / name / "SKILL.md")[1], re.sub(r"\A---\s*\n.*?\n---\s*\n?", "", text, count=1, flags=re.DOTALL).strip()


def check(name, desc, body, new):
    """Why these cannot be saved, or None."""
    if not NAME_RE.fullmatch(name) or len(name) > NAME_MAX:
        return t("이름은 영문 소문자, 숫자, 하이픈만 ({n}자까지).", n=NAME_MAX)
    if not desc.strip() or not body.strip():
        return t("설명과 내용을 모두 적을 것.")
    if len(desc) > DESC_MAX or len(body) > BODY_MAX:
        return t("설명은 {desc}자, 내용은 {body}자까지.", desc=DESC_MAX, body=f"{BODY_MAX:,}")
    target = SKILLS_DIR / name
    if target.parent.resolve() != SKILLS_DIR.resolve():  # cannot happen with the name rule: checked all the same
        return t("저장 위치가 스킬 폴더 밖임.")
    taken = target.exists() or target.is_symlink() or name in COMMANDS or name in CACHE["names"] or name in AGENTS
    if new and taken:
        return t("'{name}'은 이미 있는 스킬이나 명령 이름임. 덮어쓰지 않음.", name=name)
    if not new and name not in made():
        return t("여기서 만든 스킬만 고칠 수 있음.")
    return None


def save(name, desc, body, new=True):
    """Write a skill as Claude Code reads it: a folder with a SKILL.md. Returns a note when it is refused."""
    name, desc, body = name.strip(), " ".join(desc.split()), body.replace("\r\n", "\n").strip()
    problem = check(name, desc, body, new)
    if problem:
        return problem
    folder = SKILLS_DIR / name
    folder.mkdir(parents=True, exist_ok=not new)
    (folder / MARK).touch()
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {json.dumps(desc, ensure_ascii=False)}\n---\n\n{body}\n", encoding="utf-8")
    CACHE["at"] = 0.0  # read the list again soon
    return None


def remove(name):
    """Put a skill made here into the skills' trash folder. Nothing is deleted. Returns a note when it is refused."""
    if name not in made():
        return t("여기서 만든 스킬만 지울 수 있음.")
    trash = SKILLS_DIR / ".trash"
    trash.mkdir(exist_ok=True)
    shutil.move(str(SKILLS_DIR / name), str(trash / f"{name}-{dt.datetime.now():%Y%m%d-%H%M%S}"))
    CACHE["names"] = [n for n in CACHE["names"] if n != name]
    CACHE["at"] = 0.0
    return None
