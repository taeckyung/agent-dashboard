"""Standard Markdown to Slack mrkdwn, and splitting long text into messages."""

import re
import unicodedata

CHUNK = 3500
TABLE_WIDTH = 56  # display columns; wider tables are rendered as lists


def _width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _table(lines):
    """Markdown table -> Slack text. Slack has no table syntax.

    Small tables become an aligned monospace block. Wide tables (or ones with links)
    become one titled bullet list per row, which stays readable in a narrow thread.
    """
    rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in lines]
    rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
    cols = max(len(r) for r in rows)
    rows = [r + [""] * (cols - len(r)) for r in rows]
    plain = [[c.replace("**", "").replace("`", "") for c in r] for r in rows]
    widths = [max(_width(r[i]) for r in plain) for i in range(cols)]
    if sum(widths) + 3 * (cols - 1) <= TABLE_WIDTH and not any("](" in c for r in rows for c in r):
        body = [" | ".join(c + " " * (widths[i] - _width(c)) for i, c in enumerate(r)).rstrip() for r in plain]
        return ["```", *body, "```"]
    header, out = plain[0], []
    for row in rows[1:]:
        title = _inline(row[0].replace("**", ""))
        if cols == 2:
            out.append(f"• *{title}*: {_inline(row[1])}")
            continue
        out.append(f"*{title}*")
        out += [f"• {h}: {_inline(c)}" for h, c in zip(header[1:], row[1:]) if c]
        out.append("")
    return out[:-1] if out and out[-1] == "" else out or [" / ".join(header)]


def _inline(text):
    """Convert inline Markdown outside code spans.

    Slack only renders *bold* next to a space or punctuation, so a zero-width space
    is inserted where a marker touches a letter (e.g. Korean particles: **굵게**는).
    """
    parts = re.split(r"(`[^`]*`)", text)
    for i in range(0, len(parts), 2):
        t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", parts[i])
        t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: "\x02\x00" + (m.group(1) or m.group(2)) + "\x00\x02", t)
        t = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)", "\x02_\\1_\x02", t)
        t = re.sub(r"~~(.+?)~~", "\x02~\\1~\x02", t).replace("\x00", "*")
        t = re.sub(r"(?<=\w)\x02|\x02(?=\w)", "\u200b", t)
        parts[i] = t.replace("\x02", "")
    return "".join(parts)


def to_mrkdwn(text):
    """Convert standard Markdown to Slack mrkdwn. Code blocks pass through unchanged."""
    out, table, fenced = [], [], False
    for line in text.split("\n") + [""]:
        is_row = not fenced and line.lstrip().startswith("|")
        if table and not is_row:
            out += _table(table)
            table = []
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append("```")
        elif fenced:
            out.append(line)
        elif is_row:
            table.append(line)
        elif m := re.match(r"\s*#{1,6}\s+(.*)", line):
            out.append("*" + m.group(1).replace("**", "").strip() + "*")
        elif re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):
            out.append("──────────")
        else:
            line = re.sub(r"^(\s*)[-*+]\s+", lambda m: m.group(1) + "• ", line)
            out.append(_inline(line))
    return "\n".join(out[:-1])


def chunks(text, size=CHUNK):
    """Split on line boundaries, closing and reopening a code block cut by the split."""
    out, cur, fenced = [], [], False
    lines = [line[i : i + size] for line in text.split("\n") for i in range(0, max(len(line), 1), size)]
    for line in lines:
        if cur and sum(len(x) + 1 for x in cur) + len(line) > size:
            out.append("\n".join(cur + (["```"] if fenced else [])))
            cur = ["```"] if fenced else []
        if line.startswith("```"):
            fenced = not fenced
        cur.append(line)
    return out + ["\n".join(cur)]
