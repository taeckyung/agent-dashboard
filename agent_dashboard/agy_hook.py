"""PreToolUse hook of the Antigravity CLI (agy): the agy counterpart of permission_server.py.

agy reads one JSON object on stdin ({"toolCall": {"id", "name", "args"}, "conversationId", ...}) and expects one on
stdout: {"decision": "auto_approve"} runs the tool, {"decision": "deny", "reason": ...} refuses it. "allow" is not used:
in -p mode agy's own permission check refuses the tool after it.

The hook is registered once for the whole account (ensure_hook), so it also sees agy runs the dashboard did not start.
Those carry no AGENT_DASHBOARD_RUN and get {"decision": "ask"}: agy goes on as if there were no hook. So does every run
once this install is moved or removed (hook_entry). agent-dashboard uninstall takes the entry out (remove_hook).
Environment of a dashboard run: AGY_TOOLS (the agent's tools, as Claude Code names them), PERM_PORT, PERM_TOKEN_FILE and PERM_CONTEXT (as for permission_server.py; no token file: a run with fixed tools,
nothing else is asked).
Standard library only, so it starts with any python3.
"""

import json
import os
import shlex
import socket
import subprocess
import sys
from pathlib import Path

try:
    from . import guard
except ImportError:
    _here = str(Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)
    import guard

# The agy tools each Claude Code tool name of an agent's list stands for. Glob, Grep and WebFetch have none: agy does
# that with run_command, which is Bash.
AGY_TOOLS = {"Read": ("read_file",), "Edit": ("edit_file",), "Write": ("write_file",), "Bash": ("run_command",), "WebSearch": ("search_web",)}
RUN_MARK = "AGENT_DASHBOARD_RUN"
HOOKS_FILE = Path.home() / ".gemini" / "config" / "hooks.json"  # agy's hooks of this account (a workspace file would be the user's)
HOOK_NAME = "agent-dashboard"
HOOK_TIMEOUT = 3600  # seconds agy waits for the hook: a person answering an approval
ASK = '{"decision": "ask"}'


def hook_entry():
    """The hook's entry in agy's hooks file. agy runs the command with a shell: when this python or this script is gone
    (the install was moved or removed) or the script fails, the command answers "ask" instead of failing, which would
    block every tool. The script prints its answer only at its end, so a failure leaves nothing before the "ask"."""
    python, script = sys.executable, str(Path(__file__).resolve())
    if os.name == "nt":  # not wrapped: Windows is outside what agy runs were tested on, so a failing hook blocks there
        command = subprocess.list2cmdline([python, script])
    else:
        py, sc = shlex.quote(python), shlex.quote(script)
        command = f"[ -x {py} ] && [ -f {sc} ] && {py} {sc} || echo '{ASK}'"
    return {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT}]}]}


def read_hooks():
    """agy's hooks as a dict ({} when there is no file), None when the file is not a JSON object."""
    try:
        hooks = json.loads(HOOKS_FILE.read_text(encoding="utf-8")) if HOOKS_FILE.exists() else {}
    except ValueError:
        return None
    return hooks if isinstance(hooks, dict) else None


def write_hooks(hooks):
    HOOKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HOOKS_FILE.with_name(HOOKS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(hooks, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(HOOKS_FILE)


def ensure_hook():
    """Put this hook in agy's hooks, keeping the hooks already there. False when the file is not JSON: it is left alone."""
    hooks = read_hooks()
    if hooks is None:
        print(f"agy hooks file is not a JSON object, left as it is: {HOOKS_FILE}", flush=True)
        return False
    if hooks.get(HOOK_NAME) != hook_entry():
        write_hooks({**hooks, HOOK_NAME: hook_entry()})
    return True


def remove_hook():
    """Take this hook out of agy's hooks; the other hooks stay. Returns whether there was one to take out."""
    hooks = read_hooks()
    if not hooks or HOOK_NAME not in hooks:
        return False
    write_hooks({key: value for key, value in hooks.items() if key != HOOK_NAME})
    return True


def ask_bot(request, env):
    """Blocks until the dashboard answers. Any failure is a denial: nothing runs unasked."""
    try:
        with socket.create_connection(("127.0.0.1", int(env["PERM_PORT"]))) as sock:
            token = open(env["PERM_TOKEN_FILE"], encoding="utf-8").read().strip()
            sock.sendall(json.dumps({**request, "token": token}, ensure_ascii=False).encode() + b"\n")
            reply = sock.makefile("rb").readline()
        decision = json.loads(reply)
        if decision.get("behavior") not in ("allow", "deny"):
            raise ValueError(f"unexpected answer: {decision}")
        return decision
    except Exception as exc:
        return {"behavior": "deny", "message": f"승인 창구에 연결하지 못함: {exc!r}"}


def decide(event, env):
    """The hook's answer to one tool call."""
    if RUN_MARK not in env:
        return {"decision": "ask"}
    call = event.get("toolCall") or {}
    name = call.get("name") or ""
    allowed = [tool.strip() for tool in env.get("AGY_TOOLS", "").split(",")]
    in_list = any(name in AGY_TOOLS.get(tool, ()) for tool in allowed)
    if not env.get("PERM_TOKEN_FILE"):
        return {"decision": "auto_approve"} if in_list else {"decision": "deny", "reason": f"{name} is not one of the tools of this run"}
    request = {**json.loads(env.get("PERM_CONTEXT") or "{}"), "tool_name": name, "input": call.get("args") or {}, "tool_use_id": call.get("id") or ""}
    if in_list and guard.check(request) is None:
        return {"decision": "auto_approve"}
    answer = ask_bot(request, env)
    if answer["behavior"] == "allow":
        return {"decision": "auto_approve"}
    return {"decision": "deny", "reason": answer.get("message") or "denied"}


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    sys.stdout.write(json.dumps(decide(event if isinstance(event, dict) else {}, os.environ), ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
