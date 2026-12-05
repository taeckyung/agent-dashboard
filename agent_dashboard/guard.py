"""Tool scope guard shared by approvals.py and agy_hook.py.

Standard library only so agy_hook.py can import it with any python3.
Every tool is allowed without asking except questions and plan approval, which approvals.decide() puts to the user
before it comes here (user decision 2026-12-05). The permission server's own tools (mcp__perm__) are not allowed.
"""


def check(request, translate=None):
    """Reason to withhold auto-allow for a tool request, or None to allow it."""
    tr = translate or (lambda s, **kw: s.format(**kw) if kw else s)
    tool = request.get("tool_name")
    if isinstance(tool, str) and tool.startswith("mcp__perm__"):
        return tr("승인 창구의 도구는 자동 허용하지 않음: {tool}", tool=tool)
    return None
