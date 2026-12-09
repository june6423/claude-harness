"""Start and inspect tower sessions."""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .records import RecordError
from .store import REPO_ROOT

# The towers of a cycle (dt, et, vt) and of a project hub (dt_main). dt2 and dt3 are the static forks of
# the time before the silos; they stay until their sessions move to dt_main and main_slides (DESIGN §34).
TOWERS = ("dt", "et", "vt", "dt_main", "dt2", "dt3")
CYCLE_TOWERS = ("dt", "et", "vt")
# A tower in FORKS adds its own rules to the rules of its source chain (DT3: dt.md, then dt2.md, then dt3.md).
# Researcher decisions: DT2 is a discussion-only copy of DT (2026-10-20); DT3 is a copy of DT2 that makes
# the slides for research meetings while DT2 continues the discussion (2026-11-18); dt_main is the main
# tower of a project hub, with the DT rules and its own (2026-12-04).
FORKS = {"dt2": "dt", "dt3": "dt2", "dt_main": "dt"}
FORK_ROLES = {
    "dt2": ("a discussion-only copy of DT", "Continue the open discussion."),
    "dt3": ("a copy of DT2 that makes the slides for research meetings and publishes no record",
            "Continue the open slide work."),
    "dt_main": ("the main tower of the project hub: it plans the experiments with the researcher and runs them "
                "in the silos", "Continue the open planning. See each silo with bin/harness silo status."),
}
# Role forks of dt_main (researcher decision 2026-12-04): config.json towers.forks {label: {"role": ...}}
# gives the tower main_<label>. The rules are dt.md, dt_main.md, and towers/roles/<role>.md.
ROLES = {
    "discuss": ("a discussion fork of dt_main: it discusses one topic with the researcher and publishes no record",
                "Continue the open discussion."),
    "slides": ("a slide fork of dt_main: it makes the slides for research meetings and publishes no record",
               "Continue the open slide work."),
}
FORK_PREFIX = "main_"
MAX_OPEN_FORKS = 3


def fork_roles(data_root: Path | None) -> dict[str, str]:
    """main_<label> -> role, from config.json towers.forks of a hub."""
    if data_root is None:
        return {}
    forks = tower_config(data_root).get("forks") or {}
    return {FORK_PREFIX + label: spec.get("role", "discuss") for label, spec in forks.items()}


def all_towers(data_root: Path | None) -> tuple[str, ...]:
    return TOWERS + tuple(fork_roles(data_root))


def lineage(tower: str, data_root: Path | None = None) -> list[str]:
    """The source chain of a tower, root first: lineage("dt3") is ["dt", "dt2", "dt3"], and a role fork
    main_<label> is ["dt", "dt_main", "roles/<role>"]."""
    role = fork_roles(data_root).get(tower)
    if role:
        return ["dt", "dt_main", f"roles/{role}"]
    chain = [tower]
    while chain[0] in FORKS:
        chain.insert(0, FORKS[chain[0]])
    return chain
# Researcher decision (2026-10-10): every model call is Opus 5.5 or stronger.
MODEL_IDS = {"opus": "claude-opus-5-5", "fable": "claude-fable-5-1"}
DEFAULT_TOWER_MODEL = "opus"
DEFAULT_BACKGROUND_MODEL = "claude-opus-5-5"


def tower_config(data_root: Path) -> dict:
    path = data_root / "config.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return config.get("towers") or {}


def session_name(tower: str, data_root: Path) -> str:
    """The Claude Code session name of a tower: the tower name plus config towers.name_suffix.
    A second data root with the suffix "_tmp" runs its own dt_tmp, et_tmp, and vt_tmp cycle
    beside the main one (researcher request 2026-10-27). The hooks keep the two cycles apart."""
    return tower + str(tower_config(data_root).get("name_suffix", "") or "")


def peers(data_root: Path) -> dict[str, str]:
    """tower name -> session name for each tower of a data root."""
    return {tower: session_name(tower, data_root) for tower in all_towers(data_root)}


def message_block(data_root: Path, sender: str, peer: str) -> str | None:
    """The reason to block a message from the tower `sender` of data_root to the session `peer`, or None.

    Registered roots (DESIGN §34): a message stays inside one data root, except between dt_main of a hub and
    the dt or vt of a silo of the same project. A peer that is no tower session (such as the maintenance
    session) passes. An unregistered root keeps the rule of 2026-10-27: no tower of another suffix."""
    import re
    from . import allocation
    peer = str(peer or "").split(" ")[0]
    base = allocation.global_dir(data_root)
    roots = {name: Path(e["path"]) for name, e in allocation.load_registry(base)["roots"].items()}
    own = allocation.root_entry(data_root)
    if own is None:
        names = peers(data_root)
        match = re.fullmatch("(" + "|".join(sorted(all_towers(data_root), key=len, reverse=True))
                             + r")(_[A-Za-z0-9_-]+)?", peer)
        if match and peer != names.get(match.group(1)):
            return f"{peer!r} is a tower of another cycle. The towers of this cycle are {', '.join(sorted(names.values()))}"
        return None
    target = None
    for name, path in roots.items():
        if not path.exists():
            continue
        for tower, session in peers(path).items():
            if session == peer:
                target = (name, path, tower)
    if target is None or target[1].resolve() == Path(data_root).resolve():
        return None
    registry = allocation.load_registry(base)["roots"]
    theirs = registry[target[0]]
    ends = {(own["name"], sender), (target[0], target[2])}
    for (hub_name, hub_tower), (silo_name, silo_tower) in (tuple(ends), tuple(reversed(tuple(ends)))):
        hub, silo = registry.get(hub_name, {}), registry.get(silo_name, {})
        if (hub_tower == "dt_main" and "hub" in hub.get("kinds", []) and silo.get("hub") == hub_name
                and silo_tower in ("dt", "vt") and hub.get("project") == silo.get("project")):
            return None
    return (f"{peer!r} belongs to {target[0]} ({theirs.get('project')}). Only dt_main of a hub and the dt or vt "
            "of its silos may message across data roots")


def remote_control(tower: str, data_root: Path) -> bool:
    """config.json towers.remote_control: true for every tower, or a list of tower names."""
    value = tower_config(data_root).get("remote_control", False)
    return value is True or (isinstance(value, list) and tower in value)


def tower_model(tower: str, data_root: Path) -> str:
    models = tower_config(data_root).get("models") or {}
    for name in reversed(lineage(tower, data_root)):  # a fork follows its source unless it has its own model
        name = name.split("/")[-1] if not name.startswith("roles/") else tower
        if models.get(name):
            return models[name]
    return DEFAULT_TOWER_MODEL


def subagent_model(tower: str, data_root: Path) -> str:
    """The model of the subagents of a tower: towers.subagent_models[<tower>], then towers.subagent_model, then
    the tower model."""
    config = tower_config(data_root)
    return ((config.get("subagent_models") or {}).get(tower) or config.get("subagent_model")
            or tower_model(tower, data_root))


# Files that the Claude Code sandbox covers in the working directory (list from Claude Code 2.1.294).
# bubblewrap fails when it must create one of them itself and part of the directory is read-only.
SANDBOX_PLACEHOLDERS = (".gitconfig", ".gitmodules", ".bashrc", ".bash_profile", ".zshrc", ".zprofile",
                        ".profile", ".ripgreprc", ".mcp.json")
SANDBOX_PLACEHOLDER_DIRS = (".vscode", ".idea")


def render_settings(tower: str, data_root: Path, repo: Path = REPO_ROOT) -> Path:
    """Fill the settings template of a tower with absolute paths. Return the rendered file."""
    template = settings_template(tower, data_root, repo).read_text(encoding="utf-8")
    text = (template.replace("{{DATA_ROOT}}", str(data_root)).replace("{{HARNESS}}", str(repo))
            .replace("{{TOWER}}", tower))
    settings = json.loads(text)
    config_path = data_root / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    if not config.get("towers", {}).get("sandbox", False):
        settings.pop("sandbox", None)
    else:
        # The sandbox must create placeholder files (such as .gitconfig) at the top of the
        # working directory, so deny writes to each repository entry, not to the directory.
        for name in SANDBOX_PLACEHOLDERS:
            placeholder = repo / name
            if not placeholder.exists():
                placeholder.write_text('{"mcpServers": {}}\n' if name == ".mcp.json" else "", encoding="utf-8")
        for name in SANDBOX_PLACEHOLDER_DIRS:
            (repo / name).mkdir(exist_ok=True)
        filesystem = settings["sandbox"]["filesystem"]
        filesystem["denyWrite"] = [p for p in filesystem["denyWrite"] if p != str(repo)] + sorted(
            str(entry) for entry in repo.iterdir() if entry.name not in SANDBOX_PLACEHOLDERS + SANDBOX_PLACEHOLDER_DIRS)
    # The user settings can turn Remote Control on for every session (remoteControlAtStartup). The --settings
    # layer is above them, so set it for each tower from towers.remote_control (researcher request 2026-12-09:
    # only the dt of each silo on the phone).
    settings["remoteControlAtStartup"] = remote_control(tower, data_root)
    model = tower_model(tower, data_root)
    subagent = subagent_model(tower, data_root)
    settings["env"] = {
        **settings.get("env", {}),
        "HARNESS_DATA_ROOT": str(data_root),
        # Subagents use towers.subagent_model (default: the model of their tower), whatever the Agent tool
        # asks for. A fork subagent is exempt from the forced model, so forks are off when the two differ
        # (researcher decision 2026-12-08: Fable subagents of dt_main and VT used tokens too fast).
        "CLAUDE_CODE_SUBAGENT_MODEL": MODEL_IDS.get(subagent, subagent),
        "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
        **({"CLAUDE_CODE_FORK_SUBAGENT": "0"} if subagent != model else {}),
        # Background calls (title and similar) and the haiku alias also use Opus or stronger.
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": tower_config(data_root).get("background_model", DEFAULT_BACKGROUND_MODEL),
    }
    # A tower can call the CLI as bin/harness, ./bin/harness, or by its absolute path. Permission
    # rules and sandbox exclusions match command text, so each rule gets all three forms.
    permissions = settings["permissions"]
    # Read access across the project (2026-12-04: dt_silo1 could not read the hub PROJECT_STATE or archive,
    # which its inherited summary names). A silo tower reads its hub; dt_main and the forks read the silos.
    # Writes stay in the own data root: the Edit allow rules and the sandbox allowWrite do not change.
    directories = permissions.setdefault("additionalDirectories", [])
    for path in related_roots(data_root):
        if str(path) not in directories:
            directories.append(str(path))
    for key in ("allow", "deny"):
        rules = []
        for rule in permissions.get(key, []):
            rules.append(rule)
            if rule.startswith("Bash(bin/harness"):
                rest = rule[len("Bash(bin/harness"):]
                rules += [f"Bash(./bin/harness{rest}", f"Bash({repo}/bin/harness{rest}"]
        permissions[key] = rules
    text = json.dumps(settings, indent=2) + "\n"
    target = data_root / "runtime" / "settings" / f"{tower}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    (data_root / "runtime" / "drafts" / tower).mkdir(parents=True, exist_ok=True)
    return target


def settings_template(tower: str, data_root: Path, repo: Path = REPO_ROOT) -> Path:
    role = fork_roles(data_root).get(tower)
    return repo / "settings" / ("roles" if role else "") / f"{role or tower}.json"


def related_roots(data_root: Path) -> list[Path]:
    """The other data roots of the project that the towers of data_root may read: for a silo its hub, for a
    hub its silos."""
    from . import allocation
    entry = allocation.root_entry(data_root)
    if not entry:
        return []
    roots = allocation.load_registry(allocation.global_dir(data_root))["roots"]
    if entry.get("hub") and entry["hub"] in roots:
        return [Path(roots[entry["hub"]]["path"])]
    if "hub" in entry.get("kinds", []):
        return [Path(e["path"]) for e in roots.values() if e.get("hub") == entry["name"]]
    return []


def agent_name(tower: str, data_root: Path) -> str:
    role = fork_roles(data_root).get(tower)
    return f"fork-{role}" if role else tower


def silo_section(tower: str, data_root: Path) -> str | None:
    """The rules section of a tower in a silo: its hub, dt_main, its branch prefix, its message peers."""
    from . import allocation
    entry = allocation.root_entry(data_root)
    if not entry or not entry.get("hub"):
        return None
    hub = allocation.load_registry(allocation.global_dir(data_root))["roots"].get(entry["hub"])
    if not hub:
        return None
    hub_root = Path(hub["path"])
    main = session_name("dt_main", hub_root)
    names = peers(data_root)
    prefix = next((w.get("experiment_branch_prefix") for w in (json.loads((data_root / "config.json").read_text(
        encoding="utf-8")).get("workspaces") or {}).values()), None)
    lines = [f"# Silo {entry['cycle']} of project {entry['project']}", "",
             f"This data root is the silo `{entry['project']}/{entry['cycle']}`. The project hub is `{hub_root}`. "
             f"The main tower of the project is the session `{main}`. The researcher plans the experiments with "
             f"`{main}`. `{main}` gives the dt of this silo an experiment brief. The dt of this silo writes, "
             "reviews, and publishes the handoffs in this data root, and the researcher approves them in the session "
             "of that dt.",
             f"Your session is `{names[tower]}`. The towers of this silo are "
             + ", ".join(f"`{names[t]}`" for t in CYCLE_TOWERS) + ".",
             "Send cross-session messages only to the towers of this silo"
             + (f" and, from dt and vt only, to `{main}`" if tower in ("dt", "vt") else "")
             + ". The harness blocks a message to another silo or to another project.",
             "Use only the GPUs of this silo: run `bin/harness alloc show` to see them. The harness refuses a run "
             "task on another GPU.",
             f"The project narrative, the archive, and the reports are in the hub: `{hub_root}/state/PROJECT_STATE.md`, "
             f"`{hub_root}/archive/INDEX.md`, and `{hub_root}/archive/reports/`. You can read them, but do not edit "
             "them. Run `bin/harness archive search --hub <words>` to search this silo and the hub."]
    if prefix:
        lines.append(f"Push only branches that start with `{prefix}`. The harness refuses another branch.")
    if tower == "dt":
        lines.append(f"When `{main}` sends you an experiment brief (a file in `{hub_root}/archive/reports/`), plan the "
                     "experiment from it: write the handoff (DT rules 27 to 30), ask the vt of this silo for the DESIGN "
                     "verdict (DT rules 75 to 81), and ask the researcher in this session for the approval. When the "
                     f"brief does not answer a research question, ask the researcher in this session, not `{main}`. "
                     "Use the experiment ID of the brief.")
        lines.append(f"Send `{main}` a message only at these events (DT rule 24a): a QUESTION for a decision of "
                     f"the researcher or of `{main}`, HANDOFF_READY when a handoff is APPROVED, VERDICT_READY for a "
                     "NOT_VALID verdict, the end or "
                     "the failure of a FULL task, and a STATUS with the result references when an experiment of "
                     f"this silo closes. Do not send `{main}` a STATUS at other points, such as a pilot start, a FULL "
                     f"start, or a VALID PRE_RUN verdict, even when a handoff asks for it: `{main}` reads "
                     "`bin/harness silo <N> status`. dt_main keeps the project narrative in the hub. Keep "
                     "`state/PROJECT_STATE.md` of this silo for the experiments of this silo only.")
    return "\n".join(lines) + "\n"


def render_rules(tower: str, data_root: Path, repo: Path = REPO_ROOT) -> Path:
    """The rules file of a tower. A fork tower gets the rules of its source chain, then its own rules.
    A tower in a silo also gets the silo section."""
    own = repo / "towers" / f"{tower}.md"
    names = peers(data_root)
    silo = silo_section(tower, data_root)
    if tower not in FORKS and tower not in fork_roles(data_root) and names[tower] == tower and not silo:
        return own
    parts = [(repo / "towers" / f"{name}.md").read_text(encoding="utf-8") for name in lineage(tower, data_root)]
    role = fork_roles(data_root).get(tower)
    if role:
        parts.append(f"# This fork\n\nYou are `{names[tower]}`, {ROLES[role][0]}. The rules of `towers/roles/"
                     f"{role}.md` have priority over the DT and dt_main rules above. Write your worklog in "
                     f"`<data-root>/worklog/{tower}.md`, your handover summary in `<data-root>/worklog/{tower}-summary.md`, "
                     f"and your drafts in `<data-root>/runtime/drafts/{tower}/`. Hand over with "
                     f"`bin/harness handover {tower} <draft>`.\n")
    if silo:
        parts.append(silo)
    elif names[tower] != tower:
        listed = ", ".join(f"`{t}` is `{n}`" for t, n in names.items() if t not in FORKS)
        parts.append(f"# Session names\n\nThis project runs a separate tower cycle. The session name of each tower "
                     f"has a suffix: {listed}. You are `{names[tower]}`. Send each cross-session message to these "
                     f"names. Do not send a message to a tower without the suffix. The harness blocks such a message. "
                     f"The towers without the suffix belong to another project and do not know your records.\n")
    target = data_root / "runtime" / "rules" / f"{tower}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n\n".join(part.rstrip("\n") for part in parts) + "\n", encoding="utf-8")
    return target


def transcript_dir(repo: Path = REPO_ROOT) -> Path:
    return Path.home() / ".claude" / "projects" / str(repo).replace("/", "-").replace(".", "-")


def resolve_session(prefix: str, repo: Path = REPO_ROOT) -> str:
    """The full session ID of a tower transcript whose ID starts with this prefix."""
    matches = sorted(p.stem for p in transcript_dir(repo).glob(f"{prefix}*.jsonl"))
    if len(matches) != 1:
        raise RecordError(f"session prefix {prefix!r} matches {len(matches)} transcripts in {transcript_dir(repo)}")
    return matches[0]


def start_command(tower: str, data_root: Path, model: str | None = None, name: str | None = None,
                  repo: Path = REPO_ROOT, resume: str | None = None) -> list[str]:
    if tower not in all_towers(data_root):
        raise RecordError(f"tower must be one of {', '.join(all_towers(data_root))}")
    rules = [repo / "towers" / f"{part}.md" for part in lineage(tower, data_root)]
    for path in (repo / ".claude" / "agents" / f"{agent_name(tower, data_root)}.md", *rules,
                 settings_template(tower, data_root, repo)):
        if not path.exists():
            raise RecordError(f"missing file: {path}")
    settings = render_settings(tower, data_root, repo)
    name = name or session_name(tower, data_root)
    command = ["claude", "--bg", "--agent", agent_name(tower, data_root), "--name", name,
               "--append-system-prompt-file", str(render_rules(tower, data_root, repo)),
               "--settings", str(settings)]
    if remote_control(tower, data_root):
        # Remote Control: the session is reachable from claude.ai/code and the mobile app. The link
        # is bound to the session ID, so each new session gets a new link (see remote_url).
        command += ["--remote-control", name]
    if model:
        command += ["--model", model]
    if resume:
        # Continue the old conversation. Snapshot off: each request uses the current tower rules.
        command += ["--resume", resolve_session(resume, repo), "--system-prompt-snapshot", "off"]
    return command


JOBS_DIR = Path.home() / ".claude" / "jobs"


def remote_url(session: dict, jobs_dir: Path = JOBS_DIR) -> str | None:
    """The claude.ai/code link of a background session with Remote Control, from its job state
    (undocumented file ~/.claude/jobs/<id>/state.json, key bridgeSessionId 'cse_...')."""
    path = jobs_dir / str(session.get("id", "")) / "state.json"
    try:
        bridge = json.loads(path.read_text(encoding="utf-8")).get("bridgeSessionId")
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(bridge, str) or not bridge.startswith("cse_"):
        return None
    return "https://claude.ai/code/session_" + bridge[len("cse_"):]


def last_model(session_id: str, repo: Path = REPO_ROOT) -> str | None:
    """The model of the latest assistant message in a tower transcript."""
    path = transcript_dir(repo) / f"{session_id}.jsonl"
    model = None
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") == "assistant":
                model = (entry.get("message") or {}).get("model") or model
    return model


def turn_ended(session_id: str, quiet_seconds: float, now: float | None = None, repo: Path = REPO_ROOT,
               tail_bytes: int = 1 << 20) -> bool:
    """True when the transcript shows an ended turn: the last user or assistant entry is an assistant
    message without a tool call, and it is at least quiet_seconds old.

    A running tool leaves its tool_use entry last (no tool_result yet), a model that is generating
    writes a new entry within seconds, and a waiting user message is a user entry, so each of them
    gives False. Used when Claude Code keeps the job state "working" after the turn ended (seen
    2026-11-11: DT stayed "working" for 13 minutes after its handover)."""
    path = transcript_dir(repo) / f"{session_id}.jsonl"
    if not session_id or not path.exists():
        return False
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - tail_bytes))
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") not in ("user", "assistant") or entry.get("isSidechain"):
            continue
        if entry["type"] != "assistant":
            return False
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content):
            return False
        try:
            stamp = datetime.fromisoformat(str(entry.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return False
        return (time.time() if now is None else now) - stamp >= quiet_seconds
    return False


KEEPALIVE_HOLD_SECONDS = 300


def keepalive_hold(tower: str, data_root: Path) -> Path:
    return data_root / "runtime" / "executor" / "keepalive-hold" / f"{tower}"


def keepalive_held(tower: str, data_root: Path) -> bool:
    """True while 'harness tower restart' replaces the session of this tower."""
    hold = keepalive_hold(tower, data_root)
    try:
        return time.time() - float(hold.read_text(encoding="utf-8").strip()) < KEEPALIVE_HOLD_SECONDS
    except (OSError, ValueError):
        return False


def rotation_prompt(tower: str, data_root: Path) -> str:
    worklog = data_root / "worklog"
    # A hub tower (dt_main and its role forks) runs no experiment in the hub: it reads the silos (researcher
    # decision 2026-12-08). The handover of the earlier session is the summary file (cmd_handover).
    hub = tower == "dt_main" or tower in fork_roles(data_root)
    overview = ("Run bin/harness silo list, bin/harness silo <N> status for each silo, and bin/harness messages "
                "--last 20." if hub else "Run bin/harness status and bin/harness messages --last 20.")
    return (f"This is a new {tower.upper()} session after a context rotation. Your earlier session wrote a handover.\n"
            f"1. Read {worklog}/{tower}-summary.md (the handover of your earlier session) and "
            f"{data_root}/archive/INDEX.md.\n"
            f"2. {overview}\n"
            + (f"3. {(FORK_ROLES.get(tower) or ROLES[fork_roles(data_root)[tower]])[1]}\n"
               if tower in FORKS or tower in fork_roles(data_root) else
               "3. Continue the open work. Start again each background wait for a task that has no result.\n")
            + "4. Tell the researcher in Korean, with times in KST (UTC+9), that a new session started and what "
              "you continue.")


def fork_prompt(tower: str, data_root: Path) -> str:
    worklog = data_root / "worklog"
    return (f"This is a new {tower.upper()} session. It is {FORK_ROLES[tower][0]}. "
            f"The harness copied the {FORKS[tower].upper()} worklog into your worklog.\n"
            f"1. Read {worklog}/{tower}-summary.md if it exists.\n"
            f"2. Read the last Handover section in {worklog}/{tower}.md.\n"
            "3. Run bin/harness status and bin/harness messages --last 20.\n"
            "4. Do not continue the open work of the source tower. Wait for the researcher.\n"
            f"5. Tell the researcher in Korean, with times in KST (UTC+9), that {tower.upper()} started, what context you have, "
            f"and what your role is: {FORK_ROLES[tower][0]}.")


def open_fork(label: str, role: str, data_root: Path, full: bool = False, model: str | None = None) -> dict:
    """Open a role fork main_<label> of dt_main (researcher decision 2026-12-04). It copies the dt_main
    summary and worklog, or with full=True the whole dt_main conversation (a --resume copy)."""
    import re
    if role not in ROLES:
        raise RecordError(f"role must be one of {', '.join(ROLES)}")
    if not re.fullmatch(r"[a-z][a-z0-9]{0,15}", label):
        raise RecordError("a fork label is 1 to 16 lower-case letters and digits, starting with a letter")
    path = data_root / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    forks = config.setdefault("towers", {}).setdefault("forks", {})
    if label not in forks and len(forks) >= MAX_OPEN_FORKS:
        raise RecordError(f"{len(forks)} forks are open ({', '.join(forks)}). Close one first (limit {MAX_OPEN_FORKS})")
    forks[label] = {"role": role}
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tower = FORK_PREFIX + label
    worklog = data_root / "worklog"
    stamp = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())
    for suffix in ("", "-summary"):
        origin = worklog / f"dt_main{suffix}.md"
        target = worklog / f"{tower}{suffix}.md"
        if origin.exists() and not target.exists():
            note = f"<!-- Copied from worklog/dt_main{suffix}.md at {stamp} for the fork {tower}. -->\n"
            target.write_text(note + origin.read_text(encoding="utf-8"), encoding="utf-8")
    resume = None
    if full:
        main = running(session_name("dt_main", data_root))
        if not main:
            raise RecordError("--full needs a running dt_main session to copy")
        resume = main["sessionId"]
    prompt = (f"This is the fork {tower} of dt_main, with the role {role}. "
              + ("You continue a copy of the dt_main conversation. " if full else
                 f"Read {worklog}/{tower}-summary.md (the dt_main handover) and {worklog}/{tower}.md (the "
                 "entries of the current dt_main session). ")
              + "Do not continue the open work of dt_main. Tell the researcher in Korean that the fork started, "
                "what context you have, and what your role is. Then wait for the researcher.")
    return start(tower, data_root, model, prompt, resume=resume)


def close_fork(label: str, data_root: Path) -> list[str]:
    """Stop the fork main_<label> and remove it from config.json. Its worklog, summary, and documents stay;
    'harness handover' moved the session entries to the archive."""
    path = data_root / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    forks = (config.get("towers") or {}).get("forks") or {}
    if label not in forks:
        raise RecordError(f"no open fork {label!r} (open: {', '.join(forks) or 'none'})")
    removed = stop(session_name(FORK_PREFIX + label, data_root))
    del forks[label]
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return removed


def fork(tower: str, data_root: Path, model: str | None = None, replace: bool = False) -> dict:
    """Copy the worklog of the source tower to the fork tower, then start the fork tower."""
    if tower not in ("dt2", "dt3"):
        raise RecordError("tower must be one of dt2, dt3 (use 'harness fork open' for a fork of dt_main)")
    if not replace and named(session_name(tower, data_root)):
        raise RecordError(f"a session named {session_name(tower, data_root)!r} exists. "
                          "Use --replace to stop it and fork again")
    source = FORKS[tower]
    worklog = data_root / "worklog"
    stamp = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())
    for suffix in ("", "-summary"):
        origin = worklog / f"{source}{suffix}.md"
        if origin.exists():
            text = origin.read_text(encoding="utf-8")
            note = f"<!-- Copied from worklog/{source}{suffix}.md at {stamp} for the fork {tower}. -->\n"
            (worklog / f"{tower}{suffix}.md").write_text(note + text, encoding="utf-8")
    return start(tower, data_root, model, fork_prompt(tower, data_root), replace=replace)


def sessions(include_finished: bool = False) -> list[dict]:
    command = ["claude", "agents", "--json"] + (["--all"] if include_finished else [])
    output = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    return json.loads(output or "[]")


def named(name: str) -> list[dict]:
    """Every background session with this name, including finished ones."""
    return [s for s in sessions(include_finished=True) if s.get("name") == name]


def running(name: str) -> dict | None:
    for session in named(name):
        if session.get("state") not in ("stopped", "failed"):
            return session
    return None


def stop(name: str) -> list[str]:
    """Stop and remove each session with this name. The transcripts stay on disk."""
    removed = []
    for session in named(name):
        subprocess.run(["claude", "stop", session["id"]], capture_output=True, text=True)
        done = subprocess.run(["claude", "rm", session["id"]], capture_output=True, text=True)
        if done.returncode != 0:
            raise RecordError(f"cannot remove session {session['id']}: {done.stderr.strip() or done.stdout.strip()}")
        removed.append(session["id"])
    return removed


def respawn(session_id: str) -> None:
    done = subprocess.run(["claude", "respawn", session_id], capture_output=True, text=True)
    if done.returncode != 0:
        raise RecordError(f"cannot respawn {session_id}: {done.stderr.strip() or done.stdout.strip()}")


def reaped(tower: str, repo: Path = REPO_ROOT) -> dict | None:
    """The latest session of a tower when its process is gone. Claude Code stops the process of a
    done or blocked session after about an hour without attachment (seen 2026-10-11 for done and
    2026-10-12 for blocked). 'harness tower stop' removes the session, so a session stopped that
    way is not here."""
    rows = [s for s in named(tower) if s.get("cwd") == str(repo)]
    if not rows or any(s.get("pid") for s in rows):
        return None
    return max(rows, key=lambda s: s.get("startedAt", 0))


def start(tower: str, data_root: Path, model: str | None = None, prompt: str | None = None,
          wait_seconds: float = 15.0, replace: bool = False, resume: str | None = None) -> dict:
    command = start_command(tower, data_root, model or tower_model(tower, data_root), resume=resume)
    name = session_name(tower, data_root)
    hold = keepalive_hold(tower, data_root)
    if replace:
        # Tell the daemon not to revive this tower while it is stopped (seen 2026-11-02: the daemon
        # respawned the stopped session between 'claude stop' and the new start, so --resume made a copy).
        hold.parent.mkdir(parents=True, exist_ok=True)
        hold.write_text(str(time.time()) + "\n", encoding="utf-8")
        stop(name)
    else:
        existing = named(name)
        if existing:
            ids = ", ".join(f"{s['id']} ({s.get('state')})" for s in existing)
            raise RecordError(f"a session named {name!r} exists: {ids}. "
                              f"Run 'bin/harness tower restart {tower}' to stop and replace it")
    if prompt:
        command.append(prompt)
    try:
        subprocess.run(command, cwd=REPO_ROOT, check=True, stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            session = running(name)
            if session:
                return session
            time.sleep(1)
        raise RecordError(f"tower {name} did not appear in 'claude agents --json'")
    finally:
        hold.unlink(missing_ok=True)
