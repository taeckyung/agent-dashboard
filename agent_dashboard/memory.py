"""The memory of each topic: a folder Claude Code keeps its auto memory in, shared by the sessions of the topic.

Without it Claude Code keeps memory by work folder, so topics on the same folder would share one.
A topic's memory starts as a copy of the memory its shared work folder had; that memory is never changed.
"""

import datetime as dt
import json
import re
import shutil
from pathlib import Path

from . import store
from .i18n import t
from .store import BASE

MEMORY_DIR = BASE / "memory"
ARCHIVE = "_archive"  # memories of deleted topics are moved here, never removed
INSTRUCTIONS = MEMORY_DIR / "_instructions"  # one file per topic: what every agent of the topic is told on each run
INSTRUCTIONS_LIMIT = 4000  # characters kept of a topic's instructions
TIDY_LIMIT = 15  # memory files (the index not counted) a topic keeps before the planner is told to propose tidying them
TIDY_TOLD = set()  # (topic, thread) already told: the note comes once per thread
SLUG_RE = re.compile(r"[^a-z0-9]+")
ITEM_RE = re.compile(r"[^/\\.][^/\\]*\.md")  # a file right in the folder; no path, no hidden file


def folder(topic):
    return MEMORY_DIR / topic


def projects():
    """Where Claude Code keeps a folder per work folder, with the memory it had before topics had their own."""
    return Path(store.CFG.get("claude_projects") or "~/.claude/projects").expanduser()


def settings(topic, shared=None):
    """The --settings value that points Claude Code at the topic's memory, made on first use.

    shared: the topic's work folder (its own or the default one); None for per-role default folders, with no single memory to start from.
    """
    path = folder(topic)
    if not path.exists():
        old = projects() / re.sub(r"[^a-zA-Z0-9]", "-", str(Path(shared).resolve())) / "memory" if shared else None
        if old and old.is_dir():
            shutil.copytree(old, path)
        path.mkdir(parents=True, exist_ok=True)
    return json.dumps({"autoMemoryDirectory": str(path)})


def items(topic):
    """(name, text) of each file of the topic's memory, the index first."""
    files = sorted(folder(topic).glob("*.md"), key=lambda p: (p.name != "MEMORY.md", p.name))
    return [(p.name, p.read_text(encoding="utf-8", errors="replace")) for p in files if p.is_file()]


def item(topic, name):
    """The path of an existing file of the topic's memory, or None for any other name."""
    if not ITEM_RE.fullmatch(name or ""):
        return None
    path = folder(topic) / name
    return path if path.is_file() and path.resolve().parent == folder(topic).resolve() else None


def save(topic, name, text):
    """Change an item. Returns False when there is no such item."""
    path = item(topic, name)
    if not path:
        return False
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
    return True


def delete(topic, name):
    """Delete an item and its line in the index. Returns False when there is no such item."""
    path = item(topic, name)
    if not path or name == "MEMORY.md":
        return False
    path.unlink()
    index = folder(topic) / "MEMORY.md"
    if index.is_file():
        lines = index.read_text(encoding="utf-8").splitlines(keepends=True)
        index.write_text("".join(line for line in lines if f"]({name})" not in line), encoding="utf-8")
    return True


def add(topic, slug, text, description="", kind="project"):
    """A new item with a name the code picks from slug, listed in the index. Returns its name."""
    path = folder(topic)
    path.mkdir(parents=True, exist_ok=True)
    stem = SLUG_RE.sub("-", (slug or "").lower()).strip("-")[:40] or "note"
    name, n = f"{stem}.md", 2
    while (path / name).exists():
        name, n = f"{stem}-{n}.md", n + 1
    hook = " ".join(description.split()) or text.strip().split("\n")[0][:80]
    (path / name).write_text(f"---\nname: {stem}\ndescription: {json.dumps(hook, ensure_ascii=False)}\nmetadata:\n  type: {kind}\n---\n\n{text.strip()}\n", encoding="utf-8")
    index = path / "MEMORY.md"
    before = index.read_text(encoding="utf-8") if index.is_file() else ""
    with open(index, "a", encoding="utf-8") as f:
        f.write(("\n" if before and not before.endswith("\n") else "") + f"- [{stem}]({name}) — {hook}\n")
    return name


def instructions(topic):
    """The topic's instructions, "" when it has none."""
    path = INSTRUCTIONS / f"{topic}.md"
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def set_instructions(topic, text, keep=False):
    """Keep the topic's instructions; empty text removes them. keep: the ones before are kept in <topic>.prev.md."""
    path = INSTRUCTIONS / f"{topic}.md"
    text = text.replace("\r\n", "\n").strip()[:INSTRUCTIONS_LIMIT]
    if keep and path.is_file():
        shutil.copyfile(path, INSTRUCTIONS / f"{topic}.prev.md")
    if not text:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")


def tidy_note(topic, thread):
    """The note for the planner when the topic has more than TIDY_LIMIT memory files, once per thread; "" otherwise."""
    count = sum(1 for name, _ in items(topic) if name != "MEMORY.md")
    if count <= TIDY_LIMIT or (topic, thread) in TIDY_TOLD:
        return ""
    TIDY_TOLD.add((topic, thread))
    return t(
        "이 주제의 메모리가 {count}개로 {limit}개를 넘었다. 이번 답변에서 정리안을 제안한다: "
        "비슷한 메모리는 합치고 요약하고(날짜, 사용자 발언, 이유는 남긴다), 이 주제와 무관한 일반 메모리는 '아무거나' 주제로 옮긴다. "
        "정리안은 표로 보이고 ASK 줄로 승인을 받는다. 승인 전에는 메모리 파일을 바꾸거나 지우지 않는다.",
        count=count, limit=TIDY_LIMIT,
    )


def archive(topic):
    """Move a deleted topic's memory and instructions to the archive."""
    target = MEMORY_DIR / ARCHIVE / f"{topic}_{dt.datetime.now():%Y%m%d-%H%M%S}"
    if folder(topic).exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder(topic)), str(target))
    for kept, called in ((f"{topic}.md", "_instructions.md"), (f"{topic}.prev.md", "_instructions.prev.md")):
        if (INSTRUCTIONS / kept).is_file():
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(str(INSTRUCTIONS / kept), str(target / called))
