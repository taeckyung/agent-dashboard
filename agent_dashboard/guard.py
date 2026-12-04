"""Tool scope guard shared by approvals.py and agy_hook.py.

Standard library only so agy_hook.py can import it with any python3.
File tools, web tools, orchestration tools, and non-perm MCP tools are always allowed;
every shell command is allowed too (user decision 2026-12-04).
"""

FILE_TOOLS = {
    "Edit": "file_path",
    "Write": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
    "Read": "file_path",
    "Glob": "path",
    "Grep": "path",
    "edit_file": "Path",
    "write_file": "Path",
    "read_file": "Path",
}
SHELL_TOOLS = {"Bash": "command", "run_command": "CommandLine"}
AUTO_ALLOW_TOOLS = {
    *FILE_TOOLS,
    "WebFetch",
    "WebSearch",
    "search_web",
    "Skill",
    "Agent",
    "Task",
    "TodoWrite",
    "ToolSearch",
}

def check(request, translate=None):
    """Reason to withhold auto-allow for a tool request, or None to allow it."""
    tr = translate or (lambda s, **kw: s.format(**kw) if kw else s)
    tool = request.get("tool_name")
    if tool in AUTO_ALLOW_TOOLS or (isinstance(tool, str) and tool.startswith("mcp__") and not tool.startswith("mcp__perm__")):
        return None
    if tool not in SHELL_TOOLS:
        return tr("자동 허용은 파일 작업, 명령 실행, 웹/MCP 도구만 포함함. {tool}은 포함되지 않음.", tool=tool)
    return None
