"""Hide what looks like a secret in text that is stored or shown: the steps of the agents (tool inputs and results).

Shapes that are known are replaced; a secret with no recognisable shape passes through. This narrows what a
log can leak, it does not make a log safe to publish.
"""

import re

from .i18n import t

MASK = "[가림]"  # shown through t(): "[hidden]" in English
LIMIT = 20000  # characters looked at; what follows is dropped rather than passed on unread
SHAPES = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)"  # a key block, to its end
    r"|xox[abeoprs]-[A-Za-z0-9-]{10,400}"  # Slack
    r"|xapp-[A-Za-z0-9-]{10,400}"
    r"|sk-ant-[A-Za-z0-9_-]{10,400}|sk-[A-Za-z0-9_-]{24,400}"  # API keys of model providers
    r"|gh[pousr]_[A-Za-z0-9]{20,400}|github_pat_[A-Za-z0-9_]{20,400}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,400}"
    r"|eyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,1000}",  # a signed token (JWT)
    re.DOTALL,
)
# name = value, where the name says the value is a secret: the value goes, the name stays.
NAMED = re.compile(
    r"""(?i)((?<![\w.-])(?:[\w.-]{0,40}?(?:token|secret|passw(?:or)?d|passphrase|api[_-]?key|access[_-]?key|private[_-]?key|authorization|credential)[\w.-]{0,40})["']?\s{0,4}[=:]\s{0,4})"""
    r"""(?:Bearer\s+|Basic\s+)?("[^"\n]{4,}"?|'[^'\n]{4,}'?|[^\s"',;}{]{4,})"""  # the whole value: a repeat that ends the pattern costs no backtracking
)


def redact(text):
    if not isinstance(text, str) or not text:
        return text
    head = text[:LIMIT]  # every repeat in the patterns is bounded, and so is the text: the time stays linear in what is read
    mask = t(MASK)
    return NAMED.sub(lambda m: m.group(1) + mask, SHAPES.sub(mask, head)) + ("…" if len(text) > LIMIT else "")
