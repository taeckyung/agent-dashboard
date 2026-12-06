"""A topic with more than memory.TIDY_LIMIT memory files tells the planner once per thread to propose tidying them.

Run: python3 tests/test_memory_tidy.py
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ["AGENT_DASHBOARD_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_dashboard import memory  # noqa: E402

FAILED = []


def check(label, ok):
    print(("ok   " if ok else "FAIL ") + label)
    if not ok:
        FAILED.append(label)


def fill(topic, count):
    path = memory.folder(topic)
    path.mkdir(parents=True, exist_ok=True)
    (path / "MEMORY.md").write_text("# index\n", encoding="utf-8")
    for n in range(count):
        (path / f"m{n}.md").write_text(f"memory {n}\n", encoding="utf-8")


check("the limit is 15", memory.TIDY_LIMIT == 15)
fill("full", 15)
check("15 files (index not counted): no note", memory.tidy_note("full", "t1") == "")
fill("over", 16)
note = memory.tidy_note("over", "t1")
check("16 files: a note that asks for approval with ASK", "ASK" in note and "16" in note)
check("the same thread gets no second note", memory.tidy_note("over", "t1") == "")
check("another thread of the topic gets its own note", memory.tidy_note("over", "t2") != "")
check("a topic without a folder: no note", memory.tidy_note("none", "t1") == "")
print("FAILED:", FAILED if FAILED else "none")
sys.exit(1 if FAILED else 0)
