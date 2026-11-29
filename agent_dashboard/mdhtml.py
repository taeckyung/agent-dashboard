"""Markdown to HTML for the messages the agents write. Small on purpose: what the logs use, nothing else.

Safety rule: every character of the source is HTML-escaped before any tag is added, and the only attribute
written from the source is the href of a link, which must start with http:// or https:// and holds no quote.
"""

import html
import re

from .i18n import t

FENCE_RE = re.compile(r"^\s*```")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
ITEM_RE = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")
RULE_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
TABLE_RULE_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
URL = r"https?://(?:(?!&quot;|&#x27;|&lt;|&gt;)[^\s()\x00])+"  # in escaped text: stops at a quote or an angle bracket
LINK_RE = re.compile(rf"\[([^\]\n]+)\]\(({URL}(?:\([^\s()]*\))?[^\s()\x00]*)\)")
BARE_RE = re.compile(rf"(?<![\w/\x00]){URL}")
SLACK_LINK_RE = re.compile(r"<(https?://[^|>\s]+)(?:\|([^>\n]*))?>")  # what Slack makes of a link the user typed
CODE_RE = re.compile(r"`([^`\n]+)`")
MAX_DEPTH = 3
COPY = lambda: (  # the copy icon of a code block; app.js copies the text of the block next to it
    f'<button class="icon copy" type="button" title="{t("복사")}" aria-label="{t("코드 복사")}"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg></button>'
)


def esc(text):
    return html.escape(text, quote=True)


def inline(text):
    """One line of text: code, links, bold, italic. Finished pieces are parked so later rules cannot reach into them."""
    kept = []

    def park(piece):
        kept.append(piece)
        return f"\x00{len(kept) - 1}\x00"

    def anchor(url, label):
        return park(f'<a href="{url}" target="_blank" rel="noopener noreferrer">{label}</a>')

    text = text.replace("\x00", "")
    text = SLACK_LINK_RE.sub(lambda m: f"[{m.group(2) or m.group(1)}]({m.group(1)})", text)
    text = CODE_RE.sub(lambda m: park(f"<code>{esc(m.group(1))}</code>"), text)
    text = esc(text)
    text = LINK_RE.sub(lambda m: anchor(m.group(2), m.group(1)), text)
    text = BARE_RE.sub(lambda m: anchor(m.group(0).rstrip(".,;:!?"), m.group(0).rstrip(".,;:!?")) + m.group(0)[len(m.group(0).rstrip(".,;:!?")) :], text)
    text = re.sub(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?![\s*])([^*\n]+?)(?<![\s*])\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w_])_(?![\s_])([^_\n]+?)(?<![\s_])_(?![\w_])", r"<i>\1</i>", text)
    for _ in range(3):  # a parked piece may sit inside another one (code inside a link label)
        text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return text.replace("\x00", "")


def cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def table(lines):
    head, body = cells(lines[0]), [cells(line) for line in lines[2:]]
    rows = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in body)
    return f'<table><thead><tr>{"".join(f"<th>{inline(c)}</th>" for c in head)}</tr></thead><tbody>{rows}</tbody></table>'


def items(lines):
    """A run of list lines. Nesting is drawn by indent classes, not by nested lists."""
    out, tag = [], None
    for line in lines:
        indent, mark, text = ITEM_RE.match(line).groups()
        kind = "ul" if mark in "-*+" else "ol"
        if kind != tag:
            out.append((f"</{tag}>" if tag else "") + f"<{kind}>")
            tag = kind
        depth = min(len(indent.expandtabs(2)) // 2, MAX_DEPTH)
        value = f' value="{int(mark[:-1])}"' if kind == "ol" else ""
        out.append(f'<li class="d{depth}"{value}>{inline(text)}</li>')
    return "".join(out) + f"</{tag}>"


def render(source):
    """HTML of a Markdown text: headings, lists, tables, code blocks, quotes, rules and paragraphs."""
    lines, out, i = source.replace("\r\n", "\n").split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        if FENCE_RE.match(line):
            end = next((j for j in range(i + 1, len(lines)) if FENCE_RE.match(lines[j])), len(lines))
            out.append(f'<div class="codebox">{COPY()}<pre class="code">{esc(chr(10).join(lines[i + 1 : end]))}</pre></div>')
            i = end + 1
        elif "|" in line and i + 1 < len(lines) and TABLE_RULE_RE.match(lines[i + 1]) and "-" in lines[i + 1]:
            end = next((j for j in range(i + 2, len(lines)) if "|" not in lines[j]), len(lines))
            out.append(table(lines[i:end]))
            i = end
        elif HEADING_RE.match(line):
            marks, text = HEADING_RE.match(line).groups()
            out.append(f'<div class="h h{min(len(marks), 4)}">{inline(text)}</div>')
            i += 1
        elif RULE_RE.match(line):
            out.append("<hr>")
            i += 1
        elif ITEM_RE.match(line):
            end = next((j for j in range(i, len(lines)) if not ITEM_RE.match(lines[j])), len(lines))
            out.append(items(lines[i:end]))
            i = end
        elif line.lstrip().startswith(">"):
            end = next((j for j in range(i, len(lines)) if not lines[j].lstrip().startswith(">")), len(lines))
            out.append("<blockquote>" + "<br>".join(inline(q.lstrip()[1:].lstrip()) for q in lines[i:end]) + "</blockquote>")
            i = end
        elif not line.strip():
            i += 1
        else:
            plain = lambda j: lines[j].strip() and not (FENCE_RE.match(lines[j]) or HEADING_RE.match(lines[j]) or ITEM_RE.match(lines[j]) or RULE_RE.match(lines[j]) or lines[j].lstrip().startswith(">"))
            end = next((j for j in range(i + 1, len(lines)) if not plain(j)), len(lines))
            out.append("<p>" + "<br>".join(inline(t) for t in lines[i:end]) + "</p>")
            i = end
    return "".join(out)
