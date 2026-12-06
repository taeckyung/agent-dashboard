"""The one place claude processes are started, read and ended. A remote runner would replace this module."""

import asyncio
import json
import os
import signal
import subprocess

import psutil

STREAM_LIMIT = 32 * 1024 * 1024  # bytes of one stream-json line
# A process group of its own, so kill() can also end what the process starts.
GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}


async def start(cmd, cwd, env=None):
    """Start a streaming claude turn: output and errors on one pipe, read with read_stream(). env: added to the environment."""
    pipe = asyncio.subprocess.PIPE
    full = {**os.environ, **env} if env else None
    return await asyncio.create_subprocess_exec(*cmd, cwd=cwd, env=full, stdin=pipe, stdout=pipe, stderr=asyncio.subprocess.STDOUT, limit=STREAM_LIMIT, **GROUP)


async def call(cmd, cwd, data, timeout, errors=False):
    """One short claude call: send data, return its output (with errors mixed in when errors is True).

    Raises asyncio.TimeoutError after timeout seconds. A call that times out or is cancelled is killed with its children.
    """
    pipe = asyncio.subprocess.PIPE
    stderr = asyncio.subprocess.STDOUT if errors else asyncio.subprocess.DEVNULL
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, stdin=pipe, stdout=pipe, stderr=stderr, **GROUP)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), timeout)
        return out
    finally:
        if proc.returncode is None:
            kill(proc)


async def feed(proc, prompt):
    """Send the prompt and close stdin: claude -p reads it whole before it starts."""
    proc.stdin.write(prompt.encode())
    await proc.stdin.drain()
    proc.stdin.close()


async def read_stream(proc, progress):
    """Parse stream-json lines. Returns (result event or None, tail of non-JSON output)."""
    buf, result, junk = "", None, []
    async for raw in proc.stdout:
        try:
            ev = json.loads(raw)
        except ValueError:
            junk.append(raw.decode(errors="replace"))
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            result = ev
        elif ev.get("type") == "stream_event" and not ev.get("parent_tool_use_id"):
            inner = ev.get("event") or {}
            block, delta = inner.get("content_block") or {}, inner.get("delta") or {}
            if inner.get("type") == "message_start":
                buf = ""
            elif inner.get("type") == "content_block_start" and block.get("type") == "tool_use":
                await progress(buf, block.get("name"))
            elif delta.get("type") == "text_delta":
                buf += delta.get("text", "")
                await progress(buf, None)
    await proc.wait()
    return result, "".join(junk)[-500:]


def kill(proc):
    """End a claude process together with what it started: shell commands of its tools, its permission server.

    Claude Code runs a tool's command in a session of its own, so killing the group of the process is not
    enough: the tree under it is collected first (psutil, on every OS) and each process in it is killed.
    """
    if hasattr(proc, "stop"):  # a turn of the SDK engine: interrupted first, its process killed when that does not end it
        return proc.stop()
    try:
        root = psutil.Process(proc.pid)
        tree = [*root.children(recursive=True), root]
    except psutil.Error:
        tree = []
    for each in tree:
        try:
            each.kill()
        except psutil.Error:
            pass
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # start() gives each process a group of its own
        except (ProcessLookupError, PermissionError):
            pass
