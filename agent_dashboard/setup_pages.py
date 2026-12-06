"""The /setup and /settings pages (one form, filled with what is saved now) and the role editor at /roles."""

from urllib.parse import quote

from . import auth, push, store
from .i18n import t
from .pages import browser_settings, esc, logout_form, page, settings_head

NAMES = {"en": "영어", "ko": "한국어"}  # shown through t(): "English"/"Korean" on an English page


def options(chosen, values):
    return "".join(f'<option value="{v}"{" selected" if v == chosen else ""}>{esc(t(NAMES[v]))}</option>' for v in values)


def claude_part(status):
    if status["path"]:
        found = t("찾음: {path} (버전 {version})", path=status["path"], version=status["version"] or "?")
    else:
        found = t("찾지 못함. Claude Code를 설치하거나 아래에 실행 파일 경로를 적을 것.")
    if status["logged_in"] is True:
        login = t("로그인됨")
    elif status["logged_in"] is False:
        login = t("로그인되지 않음 (not logged in). 서버의 터미널에서 claude를 실행하고 /login 할 것.")
    else:
        login = t("로그인 상태를 확인하지 못함: {why}", why=status["why"] or "-") if status["path"] else ""
    listed = store.CFG.get("claude_bin") if isinstance(store.CFG.get("claude_bin"), list) else None
    claude = "" if listed else store.CFG.get("claude_bin") or ""  # a list from config.yaml is shown, and kept when the field stays empty
    return (
        f'<h2>Claude Code</h2><p class="hint">{esc(found)}</p>{f"<p class=hint>{esc(login)}</p>" if login else ""}'
        f'<label>{esc(t("실행 파일 경로 (비우면 PATH에서 찾음)"))} <input name="claude_bin" value="{esc(claude)}" placeholder="{esc(" ".join(map(str, listed)) if listed else "")}"></label>'
    )


def password_part(first):
    keep = "" if first or not auth.required() else t("비우면 지금 비밀번호를 유지함.")
    current = f'<label>{esc(t("현재 비밀번호"))} <input type="password" name="current" autocomplete="current-password"></label>' if keep else ""
    return (
        f'<h2>{esc(t("비밀번호"))}</h2><p class="hint">{esc(t("비우면 이 컴퓨터(127.0.0.1)에서만 열림. 정하면 Tailscale 주소에서도 열리고 로그인이 필요함."))} {esc(keep)}</p>'
        f'{current}<label>{esc(t("비밀번호 (8자 이상)"))} <input type="password" name="password" autocomplete="new-password"></label>'
        f'<label>{esc(t("비밀번호 확인"))} <input type="password" name="again" autocomplete="new-password"></label>'
    )


def card(inner):
    """One group of settings, boxed."""
    return f'<section class="card">{inner}</section>'


def render(status, first, errors=(), fields=None, side=""):
    """status: setup.claude_status(). fields: what was posted, shown again after an error. side: the sidebar, left of the form (none on first run)."""
    one = lambda key, default="": ((fields or {}).get(key) or [default])[0]
    language = one("language", store.LANG)
    bundle = one("bundle", language if language in store.BUNDLES else "en")
    replace = "" if first else f'<label class="line"><input type="checkbox" name="replace_roles" value="1"> {esc(t("지금 역할을 이 묶음으로 바꾸기 (지금 역할 파일은 agents/_deleted에 보관)"))}</label>'
    keys = t("알림 키 준비됨. 사이드바의 설정에서 알림을 켤 수 있음.") if push.ready() else t("알림 키를 만들지 못함 (pywebpush 없음).")
    local = f'<h2>{esc(t("알림"))}</h2><p class="hint">{esc(keys)}</p>' if first else browser_settings(push.ready())
    title = t("처음 설정") if first else t("설정")
    form = (
        "".join(f'<p class="warn">{esc(e)}</p>' for e in errors)
        + f'<form class="skillform sets" method="post" action="{"/setup" if first else "/settings"}">{f"<h1>{esc(title)}</h1>" if first else ""}'
        + card(claude_part(status))
        + card(
            f'<h2>{esc(t("작업 폴더"))}</h2><p class="hint">{esc(t("주제마다 따로 정할 수도 있음."))}</p>'
            f'<label><input name="cwd" aria-label="{esc(t("작업 폴더"))}" value="{esc(one("cwd", store.DEFAULT_CWD or ""))}"></label>'
        )
        + card(password_part(first))
        + card(
            f'<h2>{esc(t("언어"))}</h2><label><select name="language" aria-label="{esc(t("언어"))}">{options(language, ("en", "ko"))}</select></label>'
            f'<h2>{esc(t("역할 묶음"))}</h2><p class="hint">{esc(t("나중에 역할 화면에서 고칠 수 있음."))}</p>'
            f'<label><select name="bundle" aria-label="{esc(t("역할 묶음"))}">{options(bundle, store.BUNDLES)}</select></label>{replace}'
        )
        + card(local)
        + f'<div class="line savebar"><button class="btn pri">{esc(t("저장하고 시작") if first else t("저장"))}</button></div></form>'
        + ("" if first else logout_form())
    )
    heading = "" if first else settings_head("/settings")
    main = f'<div class="main">{heading}<div class="scroll"><div class="pad">{form}</div></div></div>'
    return page(title, "main", [side, main] if side else [main])


def render_roles(editing=None, errors=(), fields=None, side=""):
    """The agents and the form that adds or changes one. editing: the name being changed, or None for a new agent. side: the sidebar, left of them."""
    one = lambda key, default="": ((fields or {}).get(key) or [default])[0]
    lead = f'<span class="lead">{esc(t("진행 담당"))}</span>'
    rows = "".join(
        f'<section class="card role"><div class="t"><b>{esc(name)}</b>{lead if name == store.LEAD else ""}'
        f'<span class="acts"><a href="/roles?edit={quote(name)}">{esc(t("고치기"))}</a>'
        f'<button class="btn txt" form="del-{esc(name)}">{esc(t("지우기"))}</button></span></div>'
        f'<div class="s">{esc(role_line(name))}</div><div class="m">{esc(cfg.get("model") or t("기본 모델"))} · {esc((cfg.get("tools") or "-").replace(",", ", "))}</div>'
        f'<form id="del-{esc(name)}" method="post" action="/roles/{quote(name)}/delete"></form></section>'
        for name, cfg in store.AGENTS.items()
    )
    cfg = store.AGENTS.get(editing, {}) if editing else {}
    have = ((fields or {}).get("tools") or []) if fields is not None else (cfg.get("tools") or "Read,Glob,Grep").split(",")
    tools = "".join(f'<label class="line"><input type="checkbox" name="tools" value="{tool}"{" checked" if tool in have else ""}> {tool}</label>' for tool in store.TOOLS)
    model = one("model", cfg.get("model") or "") if fields is not None else cfg.get("model") or ""
    models = "".join(f'<option value="{esc(m)}"{" selected" if m == model else ""}>{esc(m or t("기본 모델"))}</option>' for m in dict.fromkeys(["", *store.models(), model]))
    text = one("prompt") if fields is not None else (store.role_path(editing).read_text(encoding="utf-8") if editing and store.role_path(editing).exists() else "")
    final = (one("final") if fields is not None else cfg.get("final")) and " checked" or ""
    cancel = f'<a class="btn" href="/roles">{esc(t("취소"))}</a>' if editing else ""
    name_field = (
        f'<input type="hidden" name="original" value="{esc(editing)}"><input type="hidden" name="name" value="{esc(editing)}"><b>{esc(editing)}</b>'
        if editing
        else f'<input name="name" required maxlength="20" value="{esc(one("name"))}">'
    )
    form = (
        "".join(f'<p class="warn">{esc(e)}</p>' for e in errors)
        + f'<form class="skillform sets" method="post" action="/roles"><section class="card"><h2>{esc(t("역할 고치기") if editing else t("새 에이전트"))}</h2>'
        f'<label>{esc(t("이름"))} {name_field}</label>'
        f'<label>{esc(t("모델"))} <select name="model">{models}</select></label>'
        f'<label class="line"><input type="checkbox" name="final" value="1"{final}> {esc(t("답변을 결정 기록으로 표시 (정리 역할)"))}</label></section>'
        f'<section class="card"><fieldset><legend>{esc(t("묻지 않고 실행할 도구 (Edit, Write, Bash는 파일 수정과 명령 실행. 목록 밖 도구는 실행 전에 물음, Claude Code 설정에서 이미 허용한 것은 제외)"))}</legend>{tools}</fieldset></section>'
        f'<section class="card"><label>{esc(t("역할 설명 (첫 줄은 자동 배정에 쓰이는 한 줄 요약)"))}<textarea name="prompt" required rows="12">{esc(text)}</textarea></label></section>'
        f'<div class="line savebar"><button class="btn pri">{esc(t("저장"))}</button>{cancel}</div></form>'
    )
    main = f'<div class="main">{settings_head("/roles")}<div class="scroll"><div class="pad sets">{rows}</div><div class="pad">{form}</div></div></div>'
    return page(t("역할"), "main", [side, main] if side else [main])


def role_line(name):
    path = store.role_path(name)
    return path.read_text(encoding="utf-8").strip().splitlines()[0][:120] if path.exists() and path.read_text(encoding="utf-8").strip() else ""
