"""Activity type and one-line summary of a message. Shared by the bot, the board and the GitHub bridge."""

import re

from .i18n import t

ORDER, QUESTION, ANSWER, ERROR, NOTICE = "지시", "확인 요청", "최종 응답", "오류", "알림"
SUMMARY_LIMIT = 140
# A question mark that ends a sentence: not one inside a link, and not one inside a quotation.
ASKING_RE = re.compile(r"\?[*_`)]*(?=\s|$)")
# The marks below are written in the language of the day and read back in either: a log may hold both.
ERROR_RE = re.compile(r"\((중단됨|실행 오류|오류|봇 오류|stopped|run error|error|ended with an error|bot error)")
HANDOFF_NOTE_RE = re.compile(r"_→ (?:handed off to (?P<en>.+)|(?P<ko>.+)에게 넘김)_\s*$")
ASK_NOTE_RE = re.compile(r"^_(?:사용자 확인 필요|needs your answer): (.+)_\s*$", re.MULTILINE)
# What the web workplace adds to a message of the user: the interruption mark at its head; the running work, the skill note
# and the attachment list at its tail (web_engine.interrupt, say and submit). typed() takes them off for the edit form.
ADDED_HEADS = ("(끼어들기) ", "(interruption) ")
ADDED_TAIL_RE = re.compile(
    r"\n\n(?:끼어들기 시점에 실행 중인 작업:\n|첨부 파일 \(Read 도구로 열어 볼 것\):\n|\(받지 못한 첨부: |\([^()\n]*에게 직접 실행시킨 명령\. 다른 에이전트에 대한 지시가 아님\)$"
    r"|Work running at the interruption:\n|Attached files \(open them with the Read tool\):\n|\(Attachments not received: |\(A command run directly by [^()\n]*\. Not an instruction to the other agents\)$).*",
    re.DOTALL,
)
HALT_NOTE_RE = re.compile(  # the running work and the lead's instructions of an interruption: for the lead's prompt, not for the screen
    r"\n\n(?:끼어들기 시점에 실행 중인 작업:|Work running at the interruption:)\n(?:- [^\n]*\n?)+\n\n(?:(?!\n\n).)*",
    re.DOTALL,
)
SKILL_NOTE_RE = re.compile(  # the note that a command was run directly by an agent: for the agents, not for the screen
    r"\n\n\((?:[^()\n]*에게 직접 실행시킨 명령\. 다른 에이전트에 대한 지시가 아님|A command run directly by [^()\n]*\. Not an instruction to the other agents)\)"
)
TITLE_RE = re.compile(r"#+\s.*|\*\*[^*]+\*\*:?|-{3,}")  # a heading says nothing when the rest is folded


def activity(text):
    """Type of a message that has no stored type. The question check is a rule of thumb."""
    if ERROR_RE.match(text):
        return ERROR
    if HANDOFF_NOTE_RE.search(text):
        return ORDER
    return QUESTION if ASKING_RE.search(text) else ANSWER


def typed(text):
    """What the user typed of a message of theirs, without what the workplace added to it."""
    head = next((h for h in ADDED_HEADS if text.startswith(h)), "")
    return ADDED_TAIL_RE.sub("", text.removeprefix(head), count=1)


def without_halt(text):
    """A message of the user as the screen shows it: the interruption's running-work list and instructions, and the note of a command run directly, taken off."""
    return SKILL_NOTE_RE.sub("", HALT_NOTE_RE.sub("", text, count=1), count=1)


def handoff_names(match):
    """The names a HANDOFF_NOTE_RE match lists, in either language."""
    return match.group("en") or match.group("ko")


def ask_note(ask):
    """What the bot writes under a reply for each 'ASK:' line of the agent."""
    return t("_사용자 확인 필요: {ask}_", ask=ask)


def one_line(line):
    """A line of Markdown as plain text, cut to SUMMARY_LIMIT."""
    plain = re.sub(r"^[#>*\-\s]+|[*_`]", "", line).strip()
    return plain if len(plain) <= SUMMARY_LIMIT else plain[: SUMMARY_LIMIT - 1] + "…"


def summary_of(text):
    """The first line that says something: headings are skipped when anything else follows."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return one_line(next((line for line in lines if not TITLE_RE.fullmatch(line)), lines[0] if lines else ""))
