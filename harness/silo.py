"""Silos: parallel tower cycles of one project (researcher decisions 2026-12-02 and 2026-12-04, DESIGN §34).

A project has one hub data root (dt_main, its forks, PROJECT_STATE, the archive) and N silo data roots.
A silo is a cycle (dt, et, vt) with its own records, worklogs, daemon, workspace clones, server checkouts,
branch prefix, and GPUs. `silo init` makes a silo from the hub config and from the main_commit of each
workspace that dt_main chooses. dt_main reaches a silo with `harness silo <N> <command>`.
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import allocation
from .records import RecordError
from .store import init_data_root

# The commands that dt_main and its forks can run in a silo data root.
SILO_COMMANDS = ("publish", "show", "list", "status", "handoff-draft", "grants", "messages", "verify", "archive")


def silo_root(hub_root: Path, number: int) -> Path:
    return hub_root.parent / f"{hub_root.name}-silo{number}"


def hub_entry(hub_root: Path) -> dict[str, Any]:
    entry = allocation.root_entry(hub_root)
    if not entry or "hub" not in entry.get("kinds", []):
        raise RecordError(f"{hub_root} is not a hub in registry.json. Run 'harness registry add' with --kinds hub")
    return entry


def silo_path(path: str, project: str, number: int) -> str | None:
    """The silo copy of a server path: the path segment 'harness' becomes 'harness-<project>-s<N>'.
    None when the path has no such segment (a shared path such as a home directory)."""
    parts = path.split("/")
    if "harness" not in parts:
        return None
    parts[parts.index("harness")] = f"harness-{project}-s{number}"
    return "/".join(parts)


def silo_config(hub_config: dict[str, Any], project: str, number: int, commits: dict[str, str],
                hub_name: str) -> tuple[dict[str, Any], list[str]]:
    """The config.json of a silo, and the notes of what it left out."""
    config = copy.deepcopy(hub_config)
    notes: list[str] = []
    config["project"] = f"{hub_config.get('project', project)}-silo{number}"
    towers = config.setdefault("towers", {})
    towers["name_suffix"] = f"_silo{number}" + str(towers.get("name_suffix", "") or "")
    towers.pop("forks", None)
    if isinstance(towers.get("remote_control"), list):
        towers["remote_control"] = [t for t in towers["remote_control"] if t in ("dt", "et", "vt")]
    if isinstance(towers.get("models"), dict):
        towers["models"] = {t: m for t, m in towers["models"].items() if t in ("dt", "et", "vt")}
    kept_repos: set[str] = set()
    for server_name, server in (config.get("servers") or {}).items():
        repos = server.get("repos") or {}
        for repo_name in list(repos):
            repo = repos[repo_name]
            new_path = silo_path(str(repo.get("path", "")), project, number)
            if new_path is None:
                notes.append(f"left out {server_name}/{repo_name}: path {repo.get('path')} is shared (no 'harness' segment)")
                del repos[repo_name]
                continue
            repo["path"] = new_path
            for container in (repo.get("containers") or {}).values():
                if container.get("workdir"):
                    container["workdir"] = silo_path(container["workdir"], project, number) or container["workdir"]
            template = repo.get("runtime_template")
            if isinstance(template, dict) and template.get("workdir"):
                template["workdir"] = silo_path(template["workdir"], project, number) or template["workdir"]
            kept_repos.add(repo_name)
    workspaces = {}
    for name, workspace in (config.get("workspaces") or {}).items():
        if name not in commits:
            notes.append(f"left out workspace {name}: no main_commit")
            continue
        workspace = dict(workspace)
        workspace["experiment_branch_prefix"] = f"{project}/s{number}/"
        workspace["server_repos"] = [r for r in workspace.get("server_repos", []) if r in kept_repos]
        if workspace.get("server_outputs"):
            workspace["server_outputs"] = silo_path(workspace["server_outputs"], project, number) or workspace["server_outputs"]
        workspaces[name] = workspace
    config["workspaces"] = workspaces
    config["silo"] = {"number": number, "hub": hub_name, "main_commit": dict(commits)}
    return config, notes


def checkout_conflicts(base: Path, extra: tuple[str, dict[str, Any]] | None = None) -> list[str]:
    """Server checkouts (ssh host, path) that two registered cycle roots share. extra adds a root that is
    not registered yet (name, config)."""
    owners: dict[tuple[str, str], str] = {}
    conflicts = []
    roots = [(name, json.loads((Path(e["path"]) / "config.json").read_text(encoding="utf-8")))
             for name, e in allocation.load_registry(base)["roots"].items()
             if "cycle" in e.get("kinds", []) and (Path(e["path"]) / "config.json").exists()]
    if extra:
        roots.append(extra)
    for name, config in roots:
        for server in (config.get("servers") or {}).values():
            host = server.get("ssh_host") or server.get("transport", "")
            for repo in (server.get("repos") or {}).values():
                key = (host, str(repo.get("path")))
                if key in owners and owners[key] != name:
                    conflicts.append(f"{host}:{repo.get('path')} is a checkout of {owners[key]} and of {name}")
                owners.setdefault(key, name)
    return conflicts


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def init_silo(hub_root: Path, number: int, commits: dict[str, str], actor: str = "RESEARCHER",
              inherit_summaries: bool = False) -> dict[str, Any]:
    """Make silo <number> of the hub: data root, config, workspace clones at main_commit, registry entry."""
    hub = hub_entry(hub_root)
    project = hub["project"]
    base = allocation.global_dir(hub_root)
    root = silo_root(hub_root, number)
    if root.exists():
        raise RecordError(f"{root} exists")
    if f"{project}/s{number}" in allocation.cycles(allocation.load_registry(base)):
        raise RecordError(f"cycle {project}/s{number} is already registered")
    hub_config = json.loads((hub_root / "config.json").read_text(encoding="utf-8"))
    unknown = [w for w in commits if w not in (hub_config.get("workspaces") or {})]
    if unknown:
        raise RecordError(f"unknown workspaces: {', '.join(unknown)}")
    if not commits:
        raise RecordError("give the main_commit of at least one workspace: --commit <workspace>=<sha>")
    config, notes = silo_config(hub_config, project, number, commits, hub["name"])
    conflicts = checkout_conflicts(base, (root.name, config))
    if conflicts:
        raise RecordError(conflicts)
    for name, commit in commits.items():
        source = hub_root / hub_config["workspaces"][name]["path"]
        if git("-C", str(source), "cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
            raise RecordError(f"{name}: commit {commit} is not in {source}. Fetch it in the hub workspace first")
    init_data_root(root, write_pointer=False)
    (root / "runtime" / "logs").mkdir(parents=True, exist_ok=True)  # the systemd unit appends its log here
    (root / "config.json").write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    branches = {}
    for name, commit in commits.items():
        workspace = config["workspaces"][name]
        source = hub_root / hub_config["workspaces"][name]["path"]
        target = root / workspace["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        done = git("clone", "--quiet", "--no-checkout", str(source), str(target))
        if done.returncode != 0:
            raise RecordError(f"clone of {name} failed: {done.stderr.strip()}")
        git("-C", str(target), "remote", "set-url", "origin", workspace["remote"])
        branch = f"{workspace['experiment_branch_prefix']}main"
        done = git("-C", str(target), "checkout", "--quiet", "-b", branch, commit)
        if done.returncode != 0:
            raise RecordError(f"checkout of {name} failed: {done.stderr.strip()}")
        branches[name] = branch
    if inherit_summaries:
        stamp = __import__("time").strftime("%Y-%m-%dT%H:%MZ", __import__("time").gmtime())
        for tower in ("dt", "et", "vt"):
            source = hub_root / "worklog" / f"{tower}-summary.md"
            if source.exists():
                note = f"<!-- Copied from the hub {hub_root.name} worklog/{tower}-summary.md at {stamp} for silo {number}. -->\n"
                (root / "worklog" / f"{tower}-summary.md").write_text(note + source.read_text(encoding="utf-8"),
                                                                       encoding="utf-8")
    allocation.register(base, root.name, str(root), project, f"s{number}", ["cycle"], "enforce", actor,
                        hub=hub["name"])
    checkouts = sorted({(s.get("ssh_host"), r["path"]) for s in config.get("servers", {}).values()
                        for r in (s.get("repos") or {}).values()})
    return {"root": str(root), "cycle": f"{project}/s{number}", "branches": branches, "notes": notes,
            "server_checkouts": checkouts,
            "next": [f"bin/harness alloc set <server> <gpus> --cycle {project}/s{number}",
                     f"et_silo{number}: create each server checkout at its path (git clone of the workspace remote, "
                     f"branch {next(iter(branches.values()), '')})",
                     f"bin/harness silo start {number}"]}


def start_silo(hub_root: Path, number: int) -> list[dict]:
    """Start the daemon (systemd template unit) and the three towers of a silo."""
    from . import tower
    root = silo_root(hub_root, number)
    entry = allocation.root_entry(root)
    if not entry:
        raise RecordError(f"{root} is not registered. Run 'harness silo init {number}' first")
    unit = f"harness-executor@{root.name}"
    done = subprocess.run(["systemctl", "--user", "enable", "--now", unit], capture_output=True, text=True)
    if done.returncode != 0:
        raise RecordError(f"cannot start {unit}: {done.stderr.strip()}. Install ops/systemd/harness-executor@.service")
    sessions = []
    for name in ("vt", "et", "dt"):
        prompt = (f"This is the first {name.upper()} session of silo {number} of the project {entry['project']}. "
                  f"Read <data-root>/worklog/{name}-summary.md if it exists, the silo section of your rules, and "
                  f"{hub_root}/state/PROJECT_STATE.md. Run bin/harness status. Then wait for an experiment brief "
                  "from dt_main of the hub or for a message of the researcher.")
        sessions.append(tower.start(name, root, prompt=prompt.replace("<data-root>", str(root))))
    return sessions


def silo_command(hub_root: Path, number: int, argv: list[str]) -> int:
    """Run one harness command in the data root of a silo (for dt_main and its forks)."""
    from .cli import main
    if not argv or argv[0] not in SILO_COMMANDS:
        raise RecordError(f"silo commands are: {', '.join(SILO_COMMANDS)}")
    root = silo_root(hub_root, number)
    if not root.exists():
        raise RecordError(f"silo {number} does not exist ({root})")
    return main(["--data-root", str(root), *argv])


def list_silos(hub_root: Path) -> list[dict[str, Any]]:
    hub = hub_entry(hub_root)
    rows = []
    for name, entry in allocation.load_registry(allocation.global_dir(hub_root))["roots"].items():
        if entry.get("hub") == hub["name"]:
            rows.append({"name": name, **entry})
    return rows
