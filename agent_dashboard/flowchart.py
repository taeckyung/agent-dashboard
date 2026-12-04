"""The picture of a session's handoffs: one column per speaker, one row per message, an arrow per handoff."""

import html

from .board import USER, is_reply, reply_key
from .store import base
from .i18n import t

WIDTH, ROW, LABEL = 900, 40, 34  # pixels of the picture and of a row; characters of a row's text
LEFT, RIGHT = 100, 70  # room for the time before the first column and after the last one
INK, MID, SOFT, LINE, ACCENT = "#1D1C1D", "#6F6E73", "#7C7B80", "#E3E3E6", "#00449E"


def esc(text):
    return html.escape(str(text), quote=True)


def letter(name):
    return t("나") if name == USER else name[:1]


def row_text(thread, entry):
    """What a row says: a reply's digest on one line once made, the message's first line otherwise."""
    made = thread.get("digests", {}).get(reply_key(entry["text"])) if is_reply(entry) else None
    return " · ".join(line.strip().removeprefix("- ").strip() for line in made.splitlines() if line.strip()) if made else entry["summary"]


def flow_rows(thread):
    """Rows of the picture: (time, speaker, targets, text, waits for the user). The text is whole: the picture cuts it to its row."""
    entries, waits = thread["entries"], {item["key"].split(":")[0] for item in thread["pending"] if item.get("key")}
    rows = []
    for i, e in enumerate(entries):
        targets = [base(t) for t in e["targets"]]
        if e["speaker"] == USER and i + 1 < len(entries) and entries[i + 1]["speaker"] != USER:
            targets = [base(entries[i + 1]["speaker"])]  # an order goes to whoever answered it
        rows.append((e["time"][11:], base(e["speaker"]), targets, row_text(thread, e), str(i) in waits))
    return rows


def node(at, y, name, fill, ink, stroke=None):
    """A speaker's square with its first letter: who it is can be read without looking up at the names."""
    border = f' stroke="{stroke}" stroke-width="1.4"' if stroke else ""
    return (
        f'<rect x="{at - 10:.0f}" y="{y - 10}" width="20" height="20" rx="5" fill="{fill}"{border}/>'
        f'<text x="{at:.0f}" y="{y + 4}" text-anchor="middle" font-size="11" font-weight="700" fill="{ink}">{esc(letter(name))}</text>'
    )


def flow_row(n, row, x, link, chosen):
    """One message as a row. The whole row is a link that opens the message in the panel."""
    time, speaker, targets, text, need = row
    text = text if len(text) <= LABEL else text[: LABEL - 1] + "…"
    y, user = 8 + ROW * n + ROW // 2 + 4, speaker == USER
    color, bold = (ACCENT if need else INK if user else MID), 700 if user or need else 400
    out = [f'<rect class="hit" x="0" y="{y - ROW // 2 - 4}" width="{WIDTH}" height="{ROW}" fill="{"#EDF2FA" if chosen else "transparent"}"/>']
    out += [f'<line x1="0" y1="{y - ROW // 2 - 4}" x2="{WIDTH}" y2="{y - ROW // 2 - 4}" stroke="{LINE}"/>'] if user and n else []
    out.append(f'<text x="20" y="{y + 4}" font-size="12" fill="{SOFT}">{esc(time)}</text>')
    label = lambda at, yy, anchor: f'<text x="{at:.0f}" y="{yy}" text-anchor="{anchor}" font-size="13" font-weight="{bold}" fill="{color}" stroke="#fff" stroke-width="4" paint-order="stroke">{esc(text)}</text>'
    ends = [(t, x[t]) for t in targets if t in x and t != speaker]
    for target, end in ends:
        way = 1 if end > x[speaker] else -1
        out.append(f'<line x1="{x[speaker] + 12 * way:.0f}" y1="{y}" x2="{end - 20 * way:.0f}" y2="{y}" stroke="{color}" stroke-width="{2 if bold == 700 else 1.4}"/>')
        out.append(f'<path class="arrow" d="M{end - 13 * way:.0f} {y} l{-9 * way} -4.5 v9 z" fill="{color}"/>')
        out.append(node(end, y, target, "#fff", color, color))
    if ends:
        out.append(label(min(x[speaker], *(end for _, end in ends)) + 20, y - 7, "start"))
    else:
        left = x[speaker] > WIDTH * 0.6
        out.append(label(x[speaker] + (-18 if left else 18), y + 4.5, "end" if left else "start"))
    fill, ink = (INK, "#fff") if user else (ACCENT, "#fff") if need else ("#DDDEE1", "#454447")
    return f'<a class="frow" href="{esc(link)}">{"".join(out)}{node(x[speaker], y, speaker, fill, ink)}</a>'


def flow_svg(thread, opened=None):
    """The names are a strip of their own, so the page can keep them in view while the rows scroll."""
    rows = flow_rows(thread)
    lanes = list(dict.fromkeys([USER, *(r[1] for r in rows), *(t for r in rows for t in r[2])]))
    gap = (WIDTH - LEFT - RIGHT) / max(len(lanes) - 1, 1)
    x = {name: LEFT + gap * i for i, name in enumerate(lanes)}
    height = ROW * len(rows) + 16
    names = "".join(
        f'<rect x="{at - 14:.0f}" y="6" width="28" height="28" rx="6" fill="{INK if name == USER else "#DDDEE1"}"/>'
        f'<text x="{at:.0f}" y="25" text-anchor="middle" font-size="13" font-weight="800" fill="{"#fff" if name == USER else "#454447"}">{esc(letter(name))}</text>'
        f'<text x="{at:.0f}" y="50" text-anchor="middle" font-size="12.5" font-weight="700" fill="{INK}">{esc(t("나") if name == USER else name)}</text>'
        for name, at in x.items()
    )
    lines = "".join(f'<line x1="{at:.0f}" y1="0" x2="{at:.0f}" y2="{height}" stroke="{LINE}"/>' for at in x.values())
    body = "".join(flow_row(n, row, x, f'{thread["url"]}?tab=flow&m={n}', n == opened) for n, row in enumerate(rows))
    return (
        f'<div class="flow-head"><svg viewBox="0 0 {WIDTH} 58" width="{WIDTH}" height="58">{names}</svg></div>'
        f'<svg viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}">{lines}{body}</svg>'
    )


def flow_list(thread, opened=None):
    """The handoffs as lines of text, for screens too narrow for the picture. Each line opens its message."""
    rows = []
    for n, (time, speaker, targets, text, need) in enumerate(flow_rows(thread)):
        who = (t("나") if speaker == USER else speaker) + (f" → {', '.join(targets)}" if targets else "")
        kind = ("need" if need else "me" if speaker == USER else "") + (" sel" if n == opened else "")
        rows.append(f'<li class="{kind}"><a href="{esc(thread["url"])}?tab=flow&amp;m={n}"><span class="time">{esc(time)}</span><b>{esc(who)}</b><span>{esc(text)}</span></a></li>')
    return f'<ol class="flow-list">{"".join(rows)}</ol>'
