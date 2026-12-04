"""Data-root registry and GPU allocation table (researcher decision 2026-12-02, DESIGN §33).

Both files are machine-wide, next to the data roots (the parent directory of a data root):

- registry.json: each data root, its project, its kind (hub, cycle), its cycle name, and its allocation
  check mode (off, warn, enforce). The occupant ID of a cycle is "<project>/<cycle>", such as "vad/s1".
- allocation.json: each server of ~/.ssh/config (grouped by the real address, so two Host aliases of one
  machine are one server), whether it is available, and for each GPU whether it is available and which
  cycle occupies it. `harness alloc sync` makes the server list from ~/.ssh/config; nothing is hard-coded.

The check is rule based: a run task may use a server only when the server is available, and only the GPUs
that its cycle occupies. Store.check_references runs it at publish time and the worker runs it again
before the launch.
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import fcntl
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

MODES = ("off", "warn", "enforce")
KINDS = ("hub", "cycle")
CYCLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9-]*$")


class AllocationError(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def global_dir(data_root: Path) -> Path:
    """The directory of registry.json and allocation.json: the parent of the data roots."""
    return Path(data_root).expanduser().resolve().parent


def registry_path(base: Path) -> Path:
    return base / "registry.json"


def allocation_path(base: Path) -> Path:
    return base / "allocation.json"


def _read(path: Path, empty: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return json.loads(json.dumps(empty))
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def locked(base: Path) -> Iterator[None]:
    base.mkdir(parents=True, exist_ok=True)
    with open(base / ".allocation.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def log(base: Path, entry: dict[str, Any]) -> None:
    with open(base / "allocation-journal.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": now(), **entry}, ensure_ascii=False, sort_keys=True) + "\n")


# Registry

def load_registry(base: Path) -> dict[str, Any]:
    return _read(registry_path(base), {"roots": {}})


def root_entry(data_root: Path) -> dict[str, Any] | None:
    """The registry entry of a data root, or None when the root is not registered."""
    resolved = Path(data_root).expanduser().resolve()
    for name, entry in load_registry(global_dir(resolved))["roots"].items():
        if Path(entry["path"]).expanduser().resolve() == resolved:
            return {"name": name, **entry}
    return None


def cycles(registry: dict[str, Any]) -> set[str]:
    return {f"{e['project']}/{e['cycle']}" for e in registry["roots"].values() if "cycle" in e.get("kinds", [])}


def register(base: Path, name: str, path: str, project: str, cycle: str | None, kinds: list[str],
             mode: str, actor: str, hub: str | None = None) -> dict[str, Any]:
    if mode not in MODES:
        raise AllocationError(f"allocation mode must be one of {', '.join(MODES)}")
    if not kinds or any(k not in KINDS for k in kinds):
        raise AllocationError(f"kinds must be from {', '.join(KINDS)}")
    if "cycle" in kinds and not cycle:
        raise AllocationError("a cycle root needs --cycle")
    if cycle and not CYCLE_RE.match(f"{project}/{cycle}"):
        raise AllocationError("project and cycle use lower-case letters, digits, and '-'")
    with locked(base):
        registry = load_registry(base)
        resolved = str(Path(path).expanduser().resolve())
        for other, entry in registry["roots"].items():
            if other != name and str(Path(entry["path"]).expanduser().resolve()) == resolved:
                raise AllocationError(f"{path} is already registered as {other!r}")
            if other != name and cycle and entry.get("project") == project and entry.get("cycle") == cycle:
                raise AllocationError(f"cycle {project}/{cycle} is already registered as {other!r}")
        entry = {"path": resolved, "project": project, "kinds": kinds, "allocation": mode}
        if cycle:
            entry["cycle"] = cycle
        if hub:
            entry["hub"] = hub  # a silo: a cycle of the project hub with this registry name
        registry["roots"][name] = entry
        _write(registry_path(base), registry)
        log(base, {"actor": actor, "event": "REGISTERED", "root": name, **entry})
    return entry


# SSH config and the server list

def ssh_hosts(config_text: str) -> list[str]:
    """The Host aliases of an ssh config in file order, without patterns (*, ?, !)."""
    hosts: list[str] = []
    for line in config_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0].lower() == "host":
            for alias in parts[1:]:
                if not any(ch in alias for ch in "*?!") and alias not in hosts:
                    hosts.append(alias)
    return hosts


def resolve_alias(alias: str) -> str:
    """The real address of an alias (hostname, port, and jump host) from `ssh -G`."""
    out = subprocess.run(["ssh", "-G", alias], capture_output=True, text=True, timeout=15).stdout
    values = {}
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        if key in ("hostname", "port", "proxyjump", "proxycommand"):
            values[key] = value.strip()
    jump = normalize_jump(values.get("proxyjump") or values.get("proxycommand") or "")
    return f"{values.get('hostname', alias)}:{values.get('port', '22')}" + (f" via {jump}" if jump else "")


def normalize_jump(jump: str) -> str:
    """A jump host without its login names: two aliases that reach one machine through one jump host with
    different users are one machine (seen 2026-12-02: GIST_900_2080Ti_7 and GIST_900_2080Ti_7_yerim)."""
    return re.sub(r"[\w.-]+@", "", jump).strip()


def probe_gpus(alias: str) -> dict[str, Any]:
    """Ask a server for its GPUs. status: present (with gpus), no-gpu, or unreachable."""
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias,
               "nvidia-smi --query-gpu=index,uuid,name --format=csv,noheader"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=40)
    except subprocess.TimeoutExpired:
        return {"status": "unreachable", "detail": "timeout"}
    if done.returncode == 0:
        gpus = {}
        for line in done.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3 and parts[0].isdigit():
                gpus[parts[0]] = {"uuid": parts[1], "name": parts[2]}
        return {"status": "present", "gpus": gpus}
    text = (done.stdout + done.stderr).lower()
    if "not found" in text and "nvidia-smi" in text:
        return {"status": "no-gpu", "gpus": {}}
    return {"status": "unreachable", "detail": done.stderr.strip()[-200:]}


def load_allocation(base: Path) -> dict[str, Any]:
    return _read(allocation_path(base), {"servers": {}})


def sync(base: Path, config_text: str, resolver: Callable[[str], str] = resolve_alias,
         prober: Callable[[str], dict[str, Any]] | None = probe_gpus, actor: str = "RESEARCHER") -> dict[str, Any]:
    """Make the server list from the ssh config. Keep each assignment and each manual flag. A server that
    left the ssh config gets status 'absent'. A GPU that a probe does not report gets status 'absent'."""
    aliases = ssh_hosts(config_text)
    groups: dict[str, list[str]] = {}
    for alias in aliases:
        groups.setdefault(resolver(alias), []).append(alias)
    probes: dict[str, dict[str, Any]] = {}
    if prober:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {address: pool.submit(prober, names[0]) for address, names in groups.items()}
            probes = {address: f.result() for address, f in futures.items()}
    with locked(base):
        table = load_allocation(base)
        servers = table["servers"]
        seen = set()
        for address, names in groups.items():
            key = next((k for k, s in servers.items() if s.get("address") == address or k in names), names[0])
            seen.add(key)
            server = servers.setdefault(key, {"available": True, "exclusive": None, "gpus": {}})
            server.update(aliases=names, address=address)
            probe = probes.get(address)
            if probe is None:
                server.setdefault("status", "not-probed")
                continue
            server["status"] = probe["status"]
            server["synced_at"] = now()
            if probe["status"] == "unreachable":
                server["detail"] = probe.get("detail", "")
                continue
            server.pop("detail", None)
            found = probe.get("gpus", {})
            for index, gpu in server["gpus"].items():
                if index not in found:
                    gpu["status"] = "absent"
            for index, info in found.items():
                gpu = server["gpus"].setdefault(index, {"available": True, "cycle": None})
                gpu.update(info, status="present")
        for key, server in servers.items():
            if key not in seen:
                server["status"] = "absent"
        table["synced_at"] = now()
        _write(allocation_path(base), table)
        log(base, {"actor": actor, "event": "SYNCED", "servers": sorted(servers)})
    return table


def find_server(table: dict[str, Any], name: str) -> tuple[str, dict[str, Any]]:
    for key, server in table["servers"].items():
        if name == key or name in server.get("aliases", []):
            return key, server
    raise AllocationError(f"server {name!r} is not in allocation.json. Run 'harness alloc sync'")


def _indices(server: dict[str, Any], spec: str) -> list[str]:
    if spec == "all":
        return sorted((i for i, g in server["gpus"].items() if g.get("status") != "absent"), key=int)
    wanted = [s.strip() for s in spec.split(",") if s.strip()]
    for index in wanted:
        if index not in server["gpus"]:
            raise AllocationError(f"GPU {index} is not on this server (GPUs: {', '.join(sorted(server['gpus'], key=int)) or 'none'})")
    return wanted


def assign(base: Path, server_name: str, spec: str, cycle: str | None, actor: str) -> list[str]:
    """Give GPUs to a cycle (cycle None frees them). A GPU of another cycle must be freed first."""
    with locked(base):
        table = load_allocation(base)
        key, server = find_server(table, server_name)
        if cycle is not None and cycle not in cycles(load_registry(base)):
            raise AllocationError(f"cycle {cycle!r} is not in registry.json")
        indices = _indices(server, spec)
        for index in indices:
            holder = server["gpus"][index].get("cycle")
            if cycle is not None and holder not in (None, cycle):
                raise AllocationError(f"{key} GPU {index} belongs to {holder}. Free it first")
        for index in indices:
            server["gpus"][index]["cycle"] = cycle
        _write(allocation_path(base), table)
        log(base, {"actor": actor, "event": "ASSIGNED" if cycle else "FREED", "server": key, "gpus": indices,
                   "cycle": cycle})
    return indices


def set_server(base: Path, server_name: str, actor: str, available: bool | None = None,
               exclusive: str | None = "", gpu_spec: str | None = None) -> dict[str, Any]:
    """Set the manual flags: the availability of a server or of some GPUs, and the exclusive cycle."""
    with locked(base):
        table = load_allocation(base)
        key, server = find_server(table, server_name)
        if available is not None:
            if gpu_spec:
                for index in _indices(server, gpu_spec):
                    server["gpus"][index]["available"] = available
            else:
                server["available"] = available
        if exclusive != "":
            if exclusive is not None and exclusive not in cycles(load_registry(base)):
                raise AllocationError(f"cycle {exclusive!r} is not in registry.json")
            server["exclusive"] = exclusive
        _write(allocation_path(base), table)
        log(base, {"actor": actor, "event": "SERVER_SET", "server": key, "available": available,
                   "exclusive": exclusive if exclusive != "" else "unchanged", "gpus": gpu_spec})
    return server


# The rule-based check of a task

def task_gpus(fields: dict[str, Any]) -> tuple[list[str] | None, str]:
    """(GPU indices that the task uses, how the task declares them). None when the task does not say."""
    gpu = fields.get("gpu")
    env = fields.get("env") or {}
    visible = str(env.get("CUDA_VISIBLE_DEVICES", "")).strip()
    from_env = [s.strip() for s in visible.split(",")] if visible and all(
        s.strip().isdigit() for s in visible.split(",")) else None
    if isinstance(gpu, dict) and gpu.get("policy") == "FIXED":
        devices = [str(d) for d in gpu.get("devices", [])]
        if from_env is not None and sorted(from_env) != sorted(devices):
            return devices, "mismatch"
        return devices, "gpu.devices"
    if isinstance(gpu, dict) and gpu.get("policy") == "BEST_EFFORT_JIT":
        return None, "jit"
    if from_env is not None:
        return from_env, "CUDA_VISIBLE_DEVICES"
    return None, "none"


def check_task(data_root: Path, config: dict[str, Any], fields: dict[str, Any]) -> tuple[str, list[str]]:
    """(mode, problems) for a run task of a registered cycle root. Mode 'off' gives no problems."""
    entry = root_entry(data_root)
    if not entry or "cycle" not in entry.get("kinds", []) or entry.get("allocation", "off") == "off":
        return "off", []
    if fields.get("mode") not in ("run", "allocate-run"):
        return entry["allocation"], []
    cycle = f"{entry['project']}/{entry['cycle']}"
    problems: list[str] = []
    server_config = (config.get("servers") or {}).get(fields.get("server"), {})
    if server_config.get("transport") == "local":
        return entry["allocation"], []
    alias = server_config.get("ssh_host") or fields.get("server")
    base = global_dir(data_root)
    try:
        key, server = find_server(load_allocation(base), alias)
    except AllocationError as error:
        return entry["allocation"], [str(error)]
    if server.get("status") == "absent":
        problems.append(f"server {key} is absent from ~/.ssh/config")
    if not server.get("available", True):
        problems.append(f"server {key} is not available (allocation.json)")
    if server.get("exclusive") not in (None, cycle):
        problems.append(f"server {key} is reserved for {server['exclusive']}")
    mine = sorted((i for i, g in server["gpus"].items() if g.get("cycle") == cycle and g.get("available", True)
                   and g.get("status") != "absent"), key=int)
    devices, how = task_gpus(fields)
    if how == "mismatch":
        problems.append("gpu.devices and env CUDA_VISIBLE_DEVICES name different GPUs")
    if devices is None and server["gpus"]:
        count = (fields.get("gpu") or {}).get("count") if isinstance(fields.get("gpu"), dict) else None
        if how == "jit" and count and count <= len(mine):
            pass  # the script selects among the GPUs of this cycle at run time (HARNESS_ALLOWED_GPUS)
        elif server.get("exclusive") != cycle:
            problems.append(f"the task does not name its GPUs (gpu.devices or CUDA_VISIBLE_DEVICES), so it can "
                            f"use every GPU of {key}. GPUs of {cycle} on {key}: {', '.join(mine) or 'none'}")
    for index in devices or []:
        gpu = server["gpus"].get(index)
        if gpu is None:
            problems.append(f"{key} has no GPU {index}")
        elif gpu.get("cycle") != cycle:
            problems.append(f"{key} GPU {index} belongs to {gpu.get('cycle') or 'no cycle'}, not {cycle}")
        elif not gpu.get("available", True) or gpu.get("status") == "absent":
            problems.append(f"{key} GPU {index} is not available")
    return entry["allocation"], problems


def allowed_gpus(data_root: Path, config: dict[str, Any], fields: dict[str, Any]) -> list[str] | None:
    """The GPU indices of the cycle of this root on the task server, or None when the check is off."""
    entry = root_entry(data_root)
    if not entry or "cycle" not in entry.get("kinds", []) or entry.get("allocation", "off") == "off":
        return None
    alias = ((config.get("servers") or {}).get(fields.get("server"), {}).get("ssh_host") or fields.get("server"))
    try:
        _, server = find_server(load_allocation(global_dir(data_root)), alias)
    except AllocationError:
        return []
    cycle = f"{entry['project']}/{entry['cycle']}"
    return sorted((i for i, g in server["gpus"].items() if g.get("cycle") == cycle and g.get("available", True)
                   and g.get("status") != "absent"), key=int)
