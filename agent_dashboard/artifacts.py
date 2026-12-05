"""Files the agents hand over: what kind each is, and how much of one may be shown inside a page."""

import re
import shutil
import subprocess
from pathlib import Path

from .i18n import t

IMAGE, PDF, MARKDOWN, HTML, TEXT, OTHER = "이미지", "PDF", "Markdown", "HTML", "텍스트", "파일"
KINDS = {
    IMAGE: (".png", ".jpg", ".jpeg", ".gif", ".webp"),
    PDF: (".pdf",),
    MARKDOWN: (".md", ".markdown"),
    HTML: (".html", ".htm"),
    TEXT: (".txt", ".log", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".svg", ".tex", ".bib",
           ".py", ".js", ".mjs", ".ts", ".css", ".sh", ".sql", ".c", ".h", ".cpp", ".java", ".go", ".rs", ".rb", ".diff", ".patch"),
}  # by the name only: a file is never run or sniffed. An .svg is shown as its text, not drawn.
MUTOOL = shutil.which("mutool")  # MuPDF draws PDF pages as images; without it a PDF is shown in its frame only
PDF_PAGE_LIMIT = 200  # pages of a PDF drawn as images for a phone; the rest is behind the download link
PDF_DPI = 150  # sharp on a phone screen at its full width
PREVIEW_LIMIT = 300_000  # bytes of a text shown in the panel; the rest is behind the download link
# What a page of an agent may do when it is shown in the frame: run its own inline scripts and styles, load nothing
# from anywhere (not from this server either), and stay in an origin of its own.
HTML_CSP = "sandbox allow-scripts; frame-ancestors 'self'; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:"


def kind_of(name):
    lower = name.lower()
    return next((kind for kind, endings in KINDS.items() if lower.endswith(endings)), OTHER)


def describe(number, item):
    """What the pages need about one registered file. item: its path, or {"path", "entry"} with the entry it came with."""
    path = Path(item["path"] if isinstance(item, dict) else item)
    source = str(path)
    if isinstance(item, dict) and item.get("snap") and Path(item["snap"]).is_file():  # the content as it was offered, not what the file holds now
        path = Path(item["snap"])
    size = path.stat().st_size if path.is_file() else 0
    agent = item.get("agent") if isinstance(item, dict) else None
    name = path.name.split("_", 1)[1] if agent == "사용자" and "_" in path.name else path.name  # an attachment is saved under a number and its name
    return {"n": number, "path": str(path), "source": source, "name": name, "kind": kind_of(path.name), "size": size, "entry": item.get("entry") if isinstance(item, dict) else None, "agent": agent}


def size_label(size):
    return f"{size / 1024 / 1024:.1f}MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))}KB"


def preview_text(path):
    """(text, cut) of a text file for the panel: at most PREVIEW_LIMIT bytes, never an error for odd bytes."""
    try:
        with open(path, "rb") as f:
            data = f.read(PREVIEW_LIMIT + 1)
    except OSError:
        return t("(파일을 읽지 못함)"), False
    return data[:PREVIEW_LIMIT].decode("utf-8", "replace"), len(data) > PREVIEW_LIMIT


def pdf_pages(path):
    """How many pages of a PDF are drawn as images (at most PDF_PAGE_LIMIT); 0 when MuPDF is missing or cannot read it."""
    if not MUTOOL:
        return 0
    try:
        out = subprocess.run([MUTOOL, "info", str(path)], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    found = re.search(r"^Pages:\s*(\d+)", out, re.M)
    return min(int(found.group(1)), PDF_PAGE_LIMIT) if found else 0


def pdf_page_png(path, page):
    """One page of a PDF as PNG bytes, or None for a page it does not have. Phones leave a PDF in a frame blank."""
    if not 1 <= page <= pdf_pages(path):
        return None
    try:
        done = subprocess.run([MUTOOL, "draw", "-q", "-F", "png", "-r", str(PDF_DPI), "-o", "-", str(path), str(page)], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.stdout.startswith(b"\x89PNG") else None
