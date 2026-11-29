"""What /setup and /settings check and save: claude, the work folder, the password, the language and the role set."""

import asyncio
import shutil
from pathlib import Path

from . import auth, runner, store
from .i18n import LANGUAGES, t

VERSION_TIMEOUT, LOGIN_TIMEOUT = 15, 60  # seconds


async def claude_status():
    """{"path", "version", "logged_in": True/False/None, "why"} of the claude the dashboard would run."""
    command = store.claude_cmd()
    if len(command) == 1:  # one path: found as a file or on PATH
        found = command[0] if Path(command[0]).is_file() else shutil.which(command[0])
        command = [found] if found else []
    path = " ".join(command) or None
    status = {"path": path, "version": None, "logged_in": None, "why": ""}
    if not path:
        return status
    cwd = store.WORK_DIR / "setup"
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        out = await runner.call([*command, "--version"], cwd, b"", VERSION_TIMEOUT, errors=True)
        status["version"] = out.decode(errors="replace").strip().split()[0] if out.strip() else "?"
        # '/usage' is answered by the CLI itself (no model call); without a login it says so.
        out = await runner.call([*command, "-p", "--output-format", "json"], cwd, b"/usage", LOGIN_TIMEOUT, errors=True)
        text = out.decode(errors="replace").lower()
        status["logged_in"] = not ("/login" in text or "not logged in" in text or "invalid api key" in text)
    except (OSError, asyncio.TimeoutError) as exc:
        status["why"] = type(exc).__name__
    return status


def check(fields, first):
    """Errors of a posted form, as a list of texts. first: the /setup form (a password there needs no current one)."""
    one = lambda key: (fields.get(key) or [""])[0].strip()
    errors = []
    claude = one("claude_bin")
    if claude and not Path(claude).expanduser().is_file():
        errors.append(t("실행 파일이 없음: {path}", path=claude))
    folder = one("cwd")
    if folder:
        from .web_engine import refused_folder

        path = Path(folder).expanduser()
        if not path.is_dir():
            errors.append(t("폴더가 없음: {path}", path=folder))
        elif refused_folder(path):
            errors.append(refused_folder(path))
    password = (fields.get("password") or [""])[0]
    if password:
        if password != (fields.get("again") or [""])[0]:
            errors.append(t("두 비밀번호가 다름."))
        elif len(password) < auth.MIN_LENGTH:
            errors.append(t("비밀번호는 8자 이상."))
        elif not first and auth.required() and not auth.check_password((fields.get("current") or [""])[0], auth.load().get("hash", "")):
            errors.append(t("현재 비밀번호가 맞지 않음."))
    if one("language") not in LANGUAGES:
        errors.append(t("모르는 언어: {value}", value=one("language")))
    bundle = one("bundle")
    if (first or one("replace_roles")) and bundle not in store.BUNDLES:
        errors.append(t("모르는 역할 묶음: {value}", value=bundle))
    return errors


def save(fields, first):
    """Store a checked form. Returns True when a password was set (the caller signs the user in)."""
    one = lambda key: (fields.get(key) or [""])[0].strip()
    folder = one("cwd")
    store.apply(
        **({} if not one("claude_bin") and isinstance(store.CFG.get("claude_bin"), list) else {"claude_bin": str(Path(one("claude_bin")).expanduser()) if one("claude_bin") else ""}),  # an empty field keeps a list from config.yaml
        default_cwd=str(Path(folder).expanduser().resolve()) if folder else "",
        language=one("language"),
        setup_done=True,
    )
    if first or one("replace_roles"):
        store.install_bundle(one("bundle"))
    password = (fields.get("password") or [""])[0]
    if password:
        auth.set_password(password)
    return bool(password)
