"""Control lines (HANDOFF, ASK, UPLOAD, STOP) and where they stand in a reply.

Only the end of a reply holds orders: the run of control lines and blank lines it ends with (its end block).
A HANDOFF or ASK line anywhere else, outside a code block, is stray: the harness asks the agent about it once.
"""

import re

from .i18n import t

CONTROL_RE = re.compile(r"^(HANDOFF|ASK|UPLOAD|STOP):")
ASKED_RE = re.compile(r"^(HANDOFF|ASK):")  # the stray lines the harness asks about
ORDER_RE = re.compile(r"^(HANDOFF|ASK|UPLOAD):")  # the lines taken out of a reply before it is stored
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
NOTE_LIMIT = 300  # characters of the agent's answer kept in the note under its reply


def code_lines(lines, first):
    """Indexes of the lines inside closed code blocks. A block opened in an earlier message ends at the last message (first);
    a block never closed holds nothing."""
    code, opened = set(), None  # opened: (index, fence) of the block not closed yet
    for i, line in enumerate(lines):
        if i == first:
            opened = None
        fence = FENCE_RE.match(line)
        if opened is None and fence:
            opened = (i, fence.group(1))
        elif opened and fence and fence.group(1)[0] == opened[1][0] and len(fence.group(1)) >= len(opened[1]) and not line.strip().strip(fence.group(1)[0]):
            code.update(range(opened[0], i + 1))
            opened = None
    return code


def first_line(text, start):
    """Index of the first line of the last message, which begins at character start of text (at most its end)."""
    start = min(start, len(text))
    return text.count("\n", 0, start) + (start > 0 and text[start - 1] != "\n")


def end_start(lines, first=0):
    """Index of the first line of the end block. It never reaches above the last message (first)."""
    start = len(lines)
    while start > first and (not lines[start - 1].strip() or CONTROL_RE.match(lines[start - 1])):
        start -= 1
    return start


def end_block(text, start=0):
    """The end block of text: the last lines of its last message (from character start) that are control lines or blank."""
    lines = text.split("\n")
    return "\n".join(lines[end_start(lines, first_line(text, start)) :])


def stray(text, start=0):
    """HANDOFF and ASK lines of text outside the end block of its last message (from character start) and outside code blocks."""
    lines, first = text.split("\n"), first_line(text, start)
    code = code_lines(lines, first)
    return [line.strip() for i, line in enumerate(lines[: end_start(lines, first)]) if i not in code and ASKED_RE.match(line)]


def without_orders(text):
    """text without its HANDOFF, ASK and UPLOAD lines, the lines themselves removed. Code blocks stay as written."""
    lines = text.split("\n")
    code = code_lines(lines, 0)
    return "\n".join(line for i, line in enumerate(lines) if i in code or not ORDER_RE.match(line)).strip()


def question(lines):
    """What the harness asks the agent about its stray lines."""
    return t(
        "(하네스 확인) 방금 답변에서 다음 제어 줄이 답변 끝이 아닌 곳에 있었음:\n{lines}\n"
        "제어 줄은 답변 맨 끝에 있을 때만 지시로 처리됨. 의도한 넘김이나 질문이면 한 줄로 답하고 그 제어 줄을 답의 맨 끝에 다시 적을 것. "
        "의도한 것이 아니면 제어 줄 없이 한 줄로 답할 것.",
        lines="\n".join(lines),
    )


def note(answer):
    """The agent's answer to the harness, as one line under its reply; None when the question failed."""
    if answer is None:
        return t("_제어 줄 확인 실패: 답변 끝의 제어 줄만 따름_")
    body = " ".join(line.strip() for line in answer.split("\n") if line.strip() and not CONTROL_RE.match(line))
    return t("_제어 줄 확인: {answer}_", answer=body[:NOTE_LIMIT] or "-")
