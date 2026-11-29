"""The /agents settings windows: channel assignment, work folder, adding, editing and deleting agents."""

import json
from pathlib import Path

from ..roles import delete_agent, name_error, save_role
from ..store import AGENTS, ALLOWED_USERS, DEFAULT_CWD, DEFAULT_MODEL, MODELS, NEW, STATE, TOOLS, role_path, save_state


def _option(value):
    return {"text": {"type": "plain_text", "text": str(value)}, "value": str(value)}


def _input(block_id, label, element, optional=True):
    element["action_id"] = "v"
    return {
        "type": "input",
        "block_id": block_id,
        "optional": optional,
        "label": {"type": "plain_text", "text": label},
        "element": element,
    }


def settings_view(channel):
    """Modal for /agents: assignment and work folder."""
    agents = {"type": "multi_static_select", "options": [_option(n) for n in AGENTS]}
    assigned = [n for n in STATE["channels"].get(channel, []) if n in AGENTS]
    if assigned:  # none selected means every agent
        agents["initial_options"] = [_option(n) for n in assigned]
    folder = {"type": "plain_text_input"}
    if STATE["cwd"].get(channel):
        folder["initial_value"] = STATE["cwd"][channel]
    picker = {"type": "static_select", "action_id": "edit_agent", "options": [_option(n) for n in AGENTS]}
    picker["options"].append({"text": {"type": "plain_text", "text": "+ 새 에이전트"}, "value": NEW})
    picker["placeholder"] = {"type": "plain_text", "text": "선택"}
    edit = {"type": "section", "block_id": "edit", "accessory": picker}
    edit["text"] = {"type": "mrkdwn", "text": "*에이전트 수정, 추가, 삭제*"}
    return {
        "type": "modal",
        "callback_id": "agents_settings",
        "private_metadata": channel,
        "title": {"type": "plain_text", "text": "에이전트 설정"},
        "submit": {"type": "plain_text", "text": "저장"},
        "close": {"type": "plain_text", "text": "취소"},
        "blocks": [
            _input("agents", "이 채널에서 일할 에이전트 (비우면 전체)", agents),
            _input("cwd", f"작업 폴더 (비우면 {DEFAULT_CWD or '역할별 기본 폴더'})", folder),
            {"type": "divider"},
            edit,
        ],
    }


def agent_view(name, channel):
    """Modal to add, edit or delete one agent."""
    new = name == NEW
    cfg = {} if new else AGENTS[name]
    role = "" if new else role_path(name).read_text(encoding="utf-8").strip()
    blocks = []
    if new:
        blocks.append(_input("name", "이름 (한글, 영문, 숫자. 띄어쓰기 없이 20자 이내)", {"type": "plain_text_input"}, optional=False))
    tools = {"type": "multi_static_select", "options": [_option(t) for t in TOOLS]}
    have = [t for t in (cfg.get("tools") if cfg else "Read,Glob,Grep").split(",") if t in TOOLS]
    if have:
        tools["initial_options"] = [_option(t) for t in have]
    emoji = {"type": "plain_text_input", "initial_value": cfg.get("emoji", ":robot_face:")}
    blocks.append(_input("emoji", "아이콘 (예: :mag:)", emoji))
    blocks.append(_input("tools", "허용 도구 (Edit, Write, Bash는 파일 수정과 명령 실행 권한)", tools))
    current = cfg.get("model") or DEFAULT_MODEL
    options = {DEFAULT_MODEL: {"text": {"type": "plain_text", "text": "기본 모델"}, "value": DEFAULT_MODEL}}
    options.update({m: _option(m) for m in [*MODELS, current] if m != DEFAULT_MODEL})
    model = {"type": "static_select", "options": list(options.values()), "initial_option": options[current]}
    blocks.append(_input("model", "모델 (기본 모델은 Claude Code 설정을 따름)", model, optional=False))
    if len(role) <= 3000:
        prompt = {"type": "plain_text_input", "multiline": True, "max_length": 3000}
        if role:
            prompt["initial_value"] = role
        blocks.append(_input("prompt", "역할 설명 (첫 줄은 자동 배정에 쓰이는 한 줄 요약)", prompt, optional=False))
    else:
        note = f"역할 설명이 3000자를 넘어 여기서 편집할 수 없음. 파일을 직접 수정할 것: `{role_path(name)}`"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": note}})
    final = {"text": {"type": "plain_text", "text": "긴 협업의 끝에 한 번만 발언 (정리 역할)"}, "value": "final"}
    checks = {"type": "checkboxes", "options": [final]}
    if not new:
        checks["options"].append({"text": {"type": "plain_text", "text": "이 에이전트 삭제"}, "value": "delete"})
    if cfg.get("final"):
        checks["initial_options"] = [final]
    blocks.append(_input("flags", "옵션", checks))
    return {
        "type": "modal",
        "callback_id": "agent_edit",
        "private_metadata": json.dumps({"name": name, "channel": channel}),
        "title": {"type": "plain_text", "text": "새 에이전트" if new else f"편집: {name}"[:24]},
        "submit": {"type": "plain_text", "text": "저장"},
        "close": {"type": "plain_text", "text": "취소"},
        "blocks": blocks,
    }


async def submit_agent(client, user, view):
    """Save the agent modal. Returns field errors for Slack, or None when accepted."""
    if user not in ALLOWED_USERS:
        return {"emoji": "권한이 없음."}
    meta, values = json.loads(view["private_metadata"]), view["state"]["values"]
    name = meta["name"]
    if name == NEW:
        name = (values["name"]["v"].get("value") or "").strip()
        if name_error(name):
            return {"name": name_error(name)}
    flags = {o["value"] for o in values["flags"]["v"].get("selected_options") or []}
    if "delete" in flags:
        delete_agent(name)
        done = f"에이전트 '{name}' 삭제함. 배정된 채널에서도 빠짐."
    else:
        picked = [o["value"] for o in values["tools"]["v"].get("selected_options") or []]
        chosen = ((values.get("model") or {}).get("v") or {}).get("selected_option")
        model = AGENTS.get(name, {}).get("model") if not chosen else None if chosen["value"] == DEFAULT_MODEL else chosen["value"]
        prompt = values["prompt"]["v"]["value"] if "prompt" in values else None
        save_role(name, picked, model, "final" in flags, prompt, (values["emoji"]["v"].get("value") or ":robot_face:"))
        done = f"에이전트 '{name}' 저장함. 채널 배정은 `/agents`에서."
    try:
        await client.chat_postEphemeral(channel=meta["channel"], user=user, text=done)
    except Exception:
        pass  # confirmation only; the change is already saved
    return None


async def open_settings(client, user, channel, trigger_id):
    """Returns an error text, or None after opening the modal."""
    if user not in ALLOWED_USERS:
        return "권한이 없음."
    try:
        await client.views_open(trigger_id=trigger_id, view=settings_view(channel))
    except Exception as exc:
        return f"설정 창을 열지 못함: {exc}"
    return None


async def submit_settings(client, user, view):
    """Save the modal. Returns field errors for Slack, or None when accepted."""
    if user not in ALLOWED_USERS:
        return {"agents": "권한이 없음."}
    channel = view["private_metadata"]
    values = view["state"]["values"]
    members = [o["value"] for o in values["agents"]["v"].get("selected_options") or [] if o["value"] in AGENTS]
    folder = (values["cwd"]["v"].get("value") or "").strip()
    if folder and not Path(folder).expanduser().is_dir():
        return {"cwd": "폴더가 없음."}
    STATE["channels"][channel] = members
    STATE["cwd"].pop(channel, None)
    if folder:
        STATE["cwd"][channel] = str(Path(folder).expanduser().resolve())
    save_state()
    summary = f"설정 저장. 배정: {', '.join(members) or '전체'} / 작업 폴더: `{STATE['cwd'].get(channel) or DEFAULT_CWD or '기본'}`"
    try:
        await client.chat_postMessage(channel=channel, text=summary)
    except Exception as exc:
        return {"agents": f"설정은 저장했지만 채널에 글을 쓸 수 없음: {exc}"[:150]}
    return None
