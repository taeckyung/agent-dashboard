"""Stdio MCP server with one tool, `approve`, used as claude's --permission-prompt-tool.

Claude Code calls the tool with {"tool_name", "input", "tool_use_id"} when a tool call needs a human.
The request is forwarded over 127.0.0.1 TCP to the dashboard (web or Slack), which asks the user, and the answer is returned
as the text Claude Code expects: {"behavior": "allow", "updatedInput": {...}} or {"behavior": "deny", ...}.

Environment: PERM_PORT (port on 127.0.0.1), PERM_TOKEN_FILE (owner-only file holding the secret of this run),
PERM_CONTEXT (JSON identifying the run, informational).
Standard library only, so it starts with any python3.
"""

import json
import os
import socket
import sys
import threading

OUT = threading.Lock()
TOOL = {"name": "approve", "description": "Ask the user", "inputSchema": {"type": "object", "additionalProperties": True}}


def send(obj):
    with OUT:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def ask_bot(request):
    """Blocks until the bot answers. Any failure is a denial: nothing runs unasked."""
    try:
        with socket.create_connection(("127.0.0.1", int(os.environ["PERM_PORT"]))) as sock:
            token = open(os.environ["PERM_TOKEN_FILE"], encoding="utf-8").read().strip()
            sock.sendall(json.dumps({**request, "token": token}, ensure_ascii=False).encode() + b"\n")
            reply = sock.makefile("rb").readline()
        decision = json.loads(reply)
        if decision.get("behavior") not in ("allow", "deny"):
            raise ValueError(f"unexpected answer: {decision}")
        return decision
    except Exception as exc:
        return {"behavior": "deny", "message": f"승인 창구에 연결하지 못함: {exc!r}"}


def call(mid, arguments):
    request = {**json.loads(os.environ.get("PERM_CONTEXT", "{}")), **arguments}
    text = json.dumps(ask_bot(request), ensure_ascii=False)
    send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}]}})


def main():
    for line in sys.stdin:
        msg = json.loads(line)
        method, mid = msg.get("method"), msg.get("id")
        if method == "initialize":
            version = msg["params"].get("protocolVersion", "2024-11-05")
            info = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "perm", "version": "1"}}
            send({"jsonrpc": "2.0", "id": mid, "result": info})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [TOOL]}})
        elif method == "tools/call":  # one thread each: parallel tool calls wait for their answers side by side
            threading.Thread(target=call, args=(mid, msg["params"].get("arguments") or {}), daemon=True).start()
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}})
    # stdin closed: claude is gone. Daemon threads still waiting die with the process, which closes their sockets.


if __name__ == "__main__":
    main()
