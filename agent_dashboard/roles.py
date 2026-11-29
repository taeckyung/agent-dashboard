"""Agent roles: checks and changes shared by the web role editor and the Slack modal (slack/agent_settings.py)."""

from . import store
from .store import AGENTS, BASE, NAME_RE, STATE, TOOLS, role_path, save_agents, save_state

RESERVED = ("모두", "all", "사용자")  # words with a meaning of their own in @mentions and the transcript
PROMPT_LIMIT = 20000  # characters of a role file edited on the web


def name_error(name):
    """Why a new agent may not have this name (Korean source text), or None."""
    if not NAME_RE.fullmatch(name or "") or name in RESERVED:
        return "한글, 영문, 숫자, 밑줄, 하이픈만 20자 이내로."
    if name in AGENTS:
        return "이미 있는 이름."
    return None


def save_role(name, tools, model=None, final=False, prompt=None, emoji=None):
    """Create or change an agent. tools: picked names of TOOLS; tools outside TOOLS it had before are kept.
    model None keeps the default model. prompt None leaves the role file as it is."""
    old = AGENTS.get(name, {})
    extras = [t for t in (old.get("tools") or "").split(",") if t and t not in TOOLS]
    cfg = {**old, "emoji": (emoji or old.get("emoji") or ":robot_face:").strip()}
    cfg["tools"] = ",".join([t for t in tools if t in TOOLS] + extras)
    cfg["final"] = bool(final)
    cfg.pop("model", None)
    if model:
        cfg["model"] = model
    if prompt is not None:
        role_path(name).parent.mkdir(parents=True, exist_ok=True)
        role_path(name).write_text(prompt.strip() + "\n", encoding="utf-8")
    AGENTS[name] = cfg
    save_agents()


def delete_error(name):
    """Why an agent may not be deleted (Korean source text), or None. The last one stays: a topic needs someone to answer."""
    return "마지막 에이전트는 지울 수 없음." if list(AGENTS) == [name] else None


def delete_agent(name):
    """Remove an agent everywhere; its role file is kept under agents/_deleted/. The lead passes on when it was the lead."""
    AGENTS.pop(name, None)
    save_agents()
    for channel, members in STATE["channels"].items():
        STATE["channels"][channel] = [m for m in members if m != name]
    save_state()
    if role_path(name).exists():
        trash = BASE / "agents" / "_deleted"
        trash.mkdir(exist_ok=True)
        role_path(name).replace(trash / f"{name}.md")
    if store.LEAD == name or name in store.SUMMARY_AGENTS:
        store.pick_roles()
