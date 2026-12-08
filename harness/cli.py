"""Command line interface: `python3 -m harness <command>` or `bin/harness <command>`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import drafts, journal, messages, tower
from .records import KINDS, RecordError, kind_of_id
from .store import ACTORS, Store, find_data_root, init_data_root


def cmd_init(args) -> int:
    path = init_data_root(Path(args.path), write_pointer=not args.no_pointer)
    print(path)
    return 0


def cmd_root(args) -> int:
    print(find_data_root(args.data_root))
    return 0


def cmd_publish(args) -> int:
    store = Store(find_data_root(args.data_root))
    text = Path(args.file).read_text(encoding="utf-8")
    record = store.publish(args.kind, text, args.actor, dry_run=args.dry_run)
    for warning in store.warnings:
        print(warning, file=sys.stderr)
    print(f"VALID: would publish {record.record_id}" if args.dry_run else record.ref)
    return 0


def cmd_cancel(args) -> int:
    """Publish a cancel record. The executor stops the run and writes a CANCELLED result."""
    store = Store(find_data_root(args.data_root))
    task_id = args.task.split("@", 1)[0]
    if kind_of_id(task_id) != "task":
        raise RecordError(f"{args.task} is not a task")
    front = {"kind": "cancel", "task": store.load(task_id).ref, "reason": args.reason}
    text = "---\n" + json.dumps(front, ensure_ascii=False) + "\n---\n"
    record = store.publish("cancel", text, args.actor, dry_run=args.dry_run)
    print(f"VALID: would publish {record.record_id}" if args.dry_run else record.ref)
    return 0


def cmd_handoff_draft(args) -> int:
    store = Store(find_data_root(args.data_root))
    text = store.handoff_draft(args.experiment)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(args.out)
    else:
        sys.stdout.write(text)
    return 0


def archived_experiments(root: Path) -> dict[str, str]:
    """experiment ID -> its archive file, from archive/INDEX.md of this root and of the related roots (a silo: its
    hub). A line `<EXPERIMENT-ID>.md | ...` names the DT archive file of a closed experiment."""
    found: dict[str, str] = {}
    for base, prefix in [(root, "")] + [(other, f"{other.name}:") for other in tower.related_roots(root)]:
        index = base / "archive" / "INDEX.md"
        if not index.exists():
            continue
        for line in index.read_text(encoding="utf-8").splitlines():
            name = line.split("|", 1)[0].strip()
            if "|" in line and name.endswith(".md") and "/" not in name:
                found.setdefault(name[:-3], f"{prefix}archive/{name}")
    return found


def cmd_status(args) -> int:
    """A short overview: each experiment, its latest handoff, tasks, and verdicts.

    An experiment with work open (a task without a result, a DRAFT handoff, or no POST_RUN verdict on its latest
    handoff) shows all lines. A finished experiment (POST_RUN verdict on the latest handoff, or a DT archive file in
    archive/INDEX.md, and no task without a result) shows one line that names where its details are: the archive file,
    or the handover summary and the records. --all or --experiment shows all lines (researcher decision 2026-12-08:
    the hub status had 341 lines of closed experiments)."""
    root = find_data_root(args.data_root)
    store = Store(root)
    experiments: dict[str, dict] = {}
    for record in store.records("handoff"):
        items = experiments.setdefault(record.fields["experiment_id"], {})
        items.setdefault("handoffs", []).append(record)
    for record in store.records("task"):
        experiments.setdefault(record.fields["experiment_id"], {}).setdefault("tasks", []).append(record)
    verdicts = list(store.records("verdict"))
    archived = archived_experiments(root)
    compact = 0
    for experiment, items in sorted(experiments.items()):
        if args.experiment and experiment != args.experiment:
            continue
        handoffs = items.get("handoffs", [])
        handoff = max(handoffs, key=lambda r: int(r.fields["revision"])) if handoffs else None
        head = (f"R{handoff.fields['revision']} {handoff.fields['status']} {handoff.fields['authorization']}"
                if handoff else "no handoff")
        outcomes = []
        for task in items.get("tasks", []):
            result_id = f"RESULT-{task.record_id}"
            outcomes.append(store.load(result_id).fields["outcome"] if store.path_of(result_id).exists() else "WAITING")
        refs = {r.ref for r in handoffs}
        own = [v for v in verdicts if v.fields["handoff"] in refs]
        latest = [v for v in own if handoff and v.fields["handoff"] == handoff.ref]
        post = [v for v in latest if v.fields["phase"] == "POST_RUN"]
        finished = ("WAITING" not in outcomes and handoff is not None and handoff.fields["status"] == "APPROVED"
                    and (post or experiment in archived))
        if finished and not (args.all or args.experiment):
            compact += 1
            verdict = f"POST_RUN {post[-1].fields['overall']}" if post else "no POST_RUN verdict on the latest revision"
            where = archived.get(experiment) or "the handover summary and the records (not archived)"
            print(f"{experiment}: R{handoff.fields['revision']} {verdict}, {len(outcomes)} tasks. Details: {where}")
            continue
        print(f"{experiment}: {head}")
        if handoff:
            usage, limits = store.budget_usage(handoff.ref), store.limits()
            print(f"  budget R{handoff.fields['revision']}: run tasks {usage['run_tasks']}/{limits['run_tasks_per_handoff']}, "
                  f"FULL {usage['full_tasks']}/{limits['full_tasks_per_handoff']}, "
                  f"max recovery attempt {usage['max_recovery_attempt']}/{limits['recovery_attempts']}")
        for task, outcome in zip(items.get("tasks", []), outcomes):
            print(f"  {task.record_id} {task.fields['mode']} {task.fields['execution_class']} {outcome}")
        for verdict in own:
            print(f"  {verdict.record_id} {verdict.fields['phase']} {verdict.fields['overall']}")
    if compact:
        print(f"({compact} finished experiment{'s' if compact > 1 else ''} in one line each; use --all or "
              "--experiment <ID> for all lines)")
    return 0


def cmd_show(args) -> int:
    store = Store(find_data_root(args.data_root))
    record_id = args.record.split("@", 1)[0]
    record = store.resolve(args.record, kind_of_id(record_id)) if "@" in args.record else store.load(record_id)
    if args.ref_only:
        print(record.ref)
    elif args.front:
        print(record.ref)
        print(json.dumps(record.fields, ensure_ascii=False, indent=2))
        headings = [line[3:].strip() for line in record.body.splitlines() if line.startswith("## ")]
        if headings:
            print("sections: " + " | ".join(headings))
    elif args.procedure:
        from .records import body_parts
        procedure = body_parts(record.body)[1]
        if procedure is None:
            raise RecordError(f"{record_id} has no '# Procedure' part")
        # Only what the experiment does: no gates, no intent part, no approval text (a blind reader, VT rule V1).
        print(f"{record.fields.get('experiment_id')} revision {record.fields.get('revision')} "
              f"({record.fields.get('authorization')})\n\n# Procedure\n\n{procedure}")
    elif args.section:
        text = Store._section(record.body, args.section)
        if text is None:
            headings = [line[3:].strip() for line in record.body.splitlines() if line.startswith("## ")]
            raise RecordError(f"{record_id} has no section that starts with {args.section!r}. "
                              f"Sections: {' | '.join(headings) or 'none'}")
        print(f"{record.ref}\n## {args.section}...\n{text}")
    else:
        sys.stdout.write(record.data.decode("utf-8"))
    return 0


def cmd_list(args) -> int:
    """One short line for each record. IDs only unless --refs (each ref costs 72 characters of context)."""
    store = Store(find_data_root(args.data_root))
    rows = []
    for record in store.records(args.kind):
        if args.experiment and args.experiment not in record.record_id \
                and record.fields.get("experiment_id") != args.experiment:
            continue
        summary = " ".join(str(record.fields[k]) for k in ("status", "authorization", "mode", "execution_class",
                                                           "phase", "overall", "outcome") if k in record.fields)
        rows.append(f"{record.ref if args.refs else record.record_id} {summary}".rstrip())
    shown = rows if args.all else rows[-args.last:]
    if len(shown) < len(rows):
        print(f"({len(rows) - len(shown)} older records not shown; use --all, --kind, or --experiment)")
    print("\n".join(shown))
    return 0


def cmd_verify(args) -> int:
    store = Store(find_data_root(args.data_root))
    problems = store.verify()
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_message(args) -> int:
    body = Path(args.body_file).read_text(encoding="utf-8") if args.body_file else sys.stdin.read()
    sys.stdout.write(messages.format_message(args.type, args.ref or [], body))
    return 0


def cmd_messages(args) -> int:
    path = find_data_root(args.data_root) / "messages.jsonl"
    entries = list(journal.read(path))
    for entry in entries[-args.last:] if args.last else entries:
        print(json.dumps(entry, ensure_ascii=False))
    return 0


def cmd_executor(args) -> int:
    from .executor import Executor, Worker
    store = Store(find_data_root(args.data_root))
    if args.action == "watch":
        Executor(store).watch(once=args.once)
    elif args.action == "status":
        for row in Executor(store).status():
            print(json.dumps(row, ensure_ascii=False))
    else:
        if not args.task:
            raise RecordError("executor worker needs a task ID")
        Worker(store, args.task).run()
    return 0


def cmd_wait(args) -> int:
    import time
    store = Store(find_data_root(args.data_root))
    task_id = args.task.split("@", 1)[0]
    store.load(task_id)
    deadline = time.monotonic() + args.timeout_minutes * 60
    result_id = f"RESULT-{task_id}"
    while not store.path_of(result_id).exists():
        if time.monotonic() > deadline:
            print(f"WAITING {task_id}: no result after {args.timeout_minutes} minutes")
            return 3
        time.sleep(args.poll_seconds)
    record = store.load(result_id)
    fields = record.fields
    print(record.ref)
    print(json.dumps({k: fields[k] for k in ("outcome", "transport", "preflight", "exit_code",
                                             "missing_outputs", "message")}, ensure_ascii=False))
    return 0


GIT_VERBS = ("push", "fetch", "pull", "ls-remote")
GIT_FORBIDDEN = ("--force", "-f", "--force-with-lease", "--force-if-includes", "--mirror", "--delete", "-d",
                 "--all", "--prune", "--repo", "--receive-pack", "--upload-pack", "--exec")


def cmd_git(args) -> int:
    """Network Git for a configured workspace, run outside the tower sandbox.
    Only the 'origin' remote is used, and its URL must equal the configured remote."""
    import subprocess
    root = find_data_root(args.data_root)
    repo = Path(args.repo).resolve()
    workspaces = (Store(root).config().get("workspaces") or {})
    match = [w for w in workspaces.values() if (root / w["path"]).resolve() == repo]
    if not match:
        raise RecordError(f"{repo} is not a configured workspace in config.json")
    url = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True,
                         text=True).stdout.strip()
    if url != match[0].get("remote"):
        raise RecordError(f"origin is {url!r}, but config.json gives {match[0].get('remote')!r}")
    if args.verb not in GIT_VERBS:
        raise RecordError(f"verb must be one of {', '.join(GIT_VERBS)}")
    rest = list(args.rest)
    for word in rest:
        if word in GIT_FORBIDDEN or word.startswith(("--force", "--mirror", "--delete", "--receive-pack",
                                                     "--upload-pack", "--exec", "--repo")) \
                or (args.verb == "push" and (word.startswith("+") or word.startswith(":"))):
            raise RecordError(f"argument {word!r} is not allowed")
    prefix = match[0].get("experiment_branch_prefix")
    if args.verb == "push" and Store(root).config().get("silo") and prefix:
        # A silo pushes only its own branches (researcher decision 2026-12-02): <project>/s<N>/...
        refs = [w for w in rest if not w.startswith("-")]
        if not refs:
            raise RecordError(f"name the branch to push. A silo pushes only branches that start with {prefix!r}")
        for ref in refs:
            target = ref.split(":", 1)[-1].removeprefix("refs/heads/")
            if not target.startswith(prefix):
                raise RecordError(f"branch {target!r} does not start with {prefix!r}, the prefix of this silo")
    command = ["git", "-C", str(repo), args.verb]
    if args.verb == "pull":
        command.append("--ff-only")
    command += ["origin", *rest]
    return subprocess.run(command, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).returncode


def _refused_handovers(store: Store, actor: str) -> int:
    """The HANDOVER_REFUSED events of this actor after its last HANDOVER."""
    if not store.journal_path.exists():
        return 0
    count = 0
    for line in reversed(store.journal_path.read_text(encoding="utf-8").splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("actor") != actor:
            continue
        if event.get("event") == "HANDOVER":
            break
        count += event.get("event") == "HANDOVER_REFUSED"
    return count


HANDOVER_REFUSALS = 2  # the third attempt passes with a warning: a rotation must not stop when the context is full


def cmd_handover(args) -> int:
    """Write the handover of a tower and ask the executor daemon for a new session.

    The draft becomes worklog/<tower>-summary.md, the one summary that the next session reads (researcher decision
    2026-12-08: the handover text in the worklog and the summary file were two copies of one text). The earlier
    summary and the session entries of the worklog move to archive/<tower>-log-<YYYY-MM>.md. A draft over
    limits.handover_summary_chars is refused two times; the third attempt passes with a warning."""
    from datetime import datetime, timezone
    root = find_data_root(args.data_root)
    store = Store(root)
    text = Path(args.file).read_text(encoding="utf-8").strip()
    if not text:
        raise RecordError("the handover draft is empty")
    actor = args.tower.upper()
    summary = root / "worklog" / f"{args.tower}-summary.md"
    limit = store.limits()["handover_summary_chars"]
    earlier = summary.read_text(encoding="utf-8").strip() if summary.exists() else ""
    if len(text) < len(earlier) / 2 and _refused_handovers(store, actor) == 0:
        # A tower that still follows the old rules writes a short handover note beside its summary file. Ask once,
        # so that the note does not replace a full summary (researcher decision 2026-12-08, transition).
        journal.append(store.journal_path, {"actor": actor, "event": "HANDOVER_REFUSED", "chars": len(text),
                                            "earlier_summary_chars": len(earlier)})
        raise RecordError(
            f"the handover draft has {len(text)} characters and the current worklog/{summary.name} has {len(earlier)}. "
            f"The draft replaces worklog/{summary.name}: it is the only summary that the next session reads. Write "
            "the full summary in the draft (the current work and its state, running tasks, waiting messages, open "
            "items, the next step, and the archive file names). Then run the command again. The harness accepts the "
            "next attempt.")
    if len(text) > limit:
        refused = _refused_handovers(store, actor)
        if refused < HANDOVER_REFUSALS:
            journal.append(store.journal_path, {"actor": actor, "event": "HANDOVER_REFUSED", "chars": len(text),
                                                "limit": limit})
            raise RecordError(
                f"the handover draft has {len(text)} characters; the limit is {limit} (limits.handover_summary_chars). "
                f"The draft becomes worklog/{summary.name}, the only summary that the next session reads. Make "
                "it shorter: move the entries about closed experiments and closed topics to archive/ (load the "
                "harness-archive skill) and name the archive files. Then run the command again"
                + (". The harness accepts the next attempt with a warning." if refused + 1 == HANDOVER_REFUSALS
                   else "."))
        journal.append(store.journal_path, {"actor": actor, "event": "SUMMARY_OVER_LIMIT", "chars": len(text),
                                            "limit": limit})
        print(f"warning: the handover has {len(text)} characters; the limit is {limit} (handover_summary_chars). "
              "The next session must move the entries about closed experiments to archive/ first.")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    worklog = root / "worklog" / f"{args.tower}.md"
    worklog.parent.mkdir(parents=True, exist_ok=True)
    moved = archive_worklog(root, args.tower, stamp)
    if earlier:
        moved = append_archive_log(root, args.tower, stamp, f"<!-- summary replaced at {stamp} -->\n\n"
                                   f"## Summary before the handover {stamp}\n\n{earlier}")
    summary.write_text(text + "\n", encoding="utf-8")
    log = f"archive/{args.tower}-log-{stamp[:7]}.md"
    with worklog.open("a", encoding="utf-8") as handle:
        handle.write(f"\n## Handover {stamp}\n\nThe handover is worklog/{summary.name} ({len(text)} characters). "
                     f"The earlier session entries and summaries are in {log}.\n")
    if moved:
        print(f"moved the session entries of {worklog.name} and the earlier summary to {moved.relative_to(root)}")
    request = root / "runtime" / "rotate" / f"{args.tower}.json"
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text(json.dumps({"tower": args.tower, "requested_at": stamp}) + "\n", encoding="utf-8")
    journal.append(store.journal_path, {"actor": actor, "event": "HANDOVER",
                                        "worklog": str(worklog.relative_to(root)),
                                        "summary": str(summary.relative_to(root)), "chars": len(text)})
    rules = drafts.settings(store.config())
    if args.tower in rules["prune_towers"] or args.tower.startswith(tower.FORK_PREFIX):
        # After the summary is written: a draft that the new handover names stays.
        _prune_drafts(root, args.tower, float(rules["keep_days"]), keep=(Path(args.file),), actor=actor)
    print(f"handover written to {summary}: the next session reads it as its summary. End your turn. "
          "The executor daemon starts a new session.")
    return 0


def _prune_drafts(root: Path, tower_name: str, keep_days: float, keep: tuple[Path, ...] = (),
                  actor: str = "HARNESS", dry_run: bool = False) -> dict[str, list[Path]]:
    live_only = tower_name in drafts.settings(Store(root).config())["live_reference_towers"]
    result = drafts.prune(root, tower_name, keep_days, dry_run=dry_run, keep=keep, live_only=live_only)
    base = root / "runtime" / "drafts" / tower_name
    layers = "worklog/ or state/" if live_only else "archive/, worklog/, or state/"
    deleted = [str(p.relative_to(base)) for p in result["deleted"]]
    archived = [str(p.relative_to(base)) for p in result["archived"]]
    if (deleted or archived) and not dry_run:
        journal.append(Store(root).journal_path, {"actor": actor, "event": "DRAFTS_PRUNED", "tower": tower_name,
                                                   "keep_days": keep_days, "count": len(deleted), "files": deleted,
                                                   "archived": archived})
    verbs = ("would delete", "would move") if dry_run else ("deleted", "moved")
    print(f"{verbs[0]} {len(deleted)} old drafts in runtime/drafts/{tower_name}/ (older than {keep_days:g} days, "
          f"not named in {layers}; virtual environments stay); {verbs[1]} {len(archived)} unpublished record drafts "
          f"to archive/unpublished/{tower_name}/")
    return result


def cmd_drafts(args) -> int:
    """Delete the old drafts of a tower now, with the rule that `handover` applies."""
    root = find_data_root(args.data_root)
    rules = drafts.settings(Store(root).config())
    keep_days = float(rules["keep_days"] if args.keep_days is None else args.keep_days)
    result = _prune_drafts(root, args.tower, keep_days, actor="RESEARCHER", dry_run=args.dry_run)
    if args.dry_run:
        base = root / "runtime" / "drafts" / args.tower
        for action, paths in (("delete", result["deleted"]), ("archive", result["archived"])):
            for path in paths:
                print(f"  {action}  {path.relative_to(base)}{'/' if path.is_dir() else ''}")
    return 0


def append_archive_log(root: Path, tower: str, stamp: str, text: str) -> Path:
    """Append text to archive/<tower>-log-<YYYY-MM>.md. A new file gets a header and a line in archive/INDEX.md."""
    target = root / "archive" / f"{tower}-log-{stamp[:7]}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    new_file = not target.exists()
    with target.open("a", encoding="utf-8") as handle:
        if new_file:
            handle.write(f"# {tower.upper()} worklog entries {stamp[:7]}\n\nMoved by `harness handover` at each "
                         "session rotation. Records are the evidence.\n")
        handle.write(f"\n{text}\n")
    if new_file:
        index = root / "archive" / "INDEX.md"
        with index.open("a", encoding="utf-8") as handle:
            handle.write(f"{target.name} | {tower.upper()} session entries | {stamp[:7]} | worklog entries and "
                         f"summaries moved at each rotation | {tower} worklog log {stamp[:7]}\n")
    return target


def archive_worklog(root: Path, tower: str, stamp: str) -> Path | None:
    """Move the session entries of worklog/<tower>.md (everything after the header) to
    archive/<tower>-log-<YYYY-MM>.md, so that the worklog holds one session (researcher review
    2026-11-02: the worklog grew to 53000 characters). The entries stay searchable in the archive."""
    worklog = root / "worklog" / f"{tower}.md"
    if not worklog.exists():
        return None
    text = worklog.read_text(encoding="utf-8")
    cut = text.find("\n## ")
    if cut < 0 or not text[cut:].strip():
        return None
    header, entries = text[:cut].rstrip("\n") + "\n", text[cut:].strip("\n")
    target = append_archive_log(root, tower, stamp, f"<!-- session entries moved at {stamp} -->\n\n{entries}")
    worklog.write_text(header, encoding="utf-8")
    return target


def _alloc_base(args) -> Path:
    from . import allocation
    return allocation.global_dir(find_data_root(args.data_root))


def cmd_silo(args) -> int:
    """Silos of the project hub (DESIGN §34): init, start, list, or a command in the data root of silo N."""
    from . import silo
    hub = find_data_root(args.data_root)
    if args.target == "list":
        for row in silo.list_silos(hub):
            print(json.dumps(row, ensure_ascii=False))
        return 0
    if args.target in ("init", "start"):
        if not args.rest or not args.rest[0].isdigit():
            raise RecordError(f"silo {args.target} needs a silo number")
        number = int(args.rest[0])
        if args.target == "start":
            for session in silo.start_silo(hub, number):
                print(json.dumps(session, ensure_ascii=False))
            return 0
        commits, inherit = {}, False
        for word in args.rest[1:]:
            if word == "--inherit-summaries":
                inherit = True
            elif "=" in word:
                name, _, sha = word.partition("=")
                commits[name.removeprefix("--commit=")] = sha
            elif word != "--commit":
                raise RecordError(f"unknown argument {word!r}: give <workspace>=<main_commit> and --inherit-summaries")
        print(json.dumps(silo.init_silo(hub, number, commits, actor="RESEARCHER", inherit_summaries=inherit),
                         ensure_ascii=False, indent=2))
        return 0
    if not args.target.isdigit():
        raise RecordError("give 'init', 'start', 'list', or a silo number")
    return silo.silo_command(hub, int(args.target), list(args.rest))


def cmd_registry(args) -> int:
    """The data-root registry (D35): each data root, its project, kind, cycle, and allocation check mode."""
    from . import allocation
    base = _alloc_base(args)
    try:
        if args.action == "add":
            kinds = [k for k in args.kinds.split(",") if k]
            entry = allocation.register(base, args.name, args.path, args.project, args.cycle, kinds,
                                        args.allocation, args.actor)
            print(json.dumps({args.name: entry}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(allocation.load_registry(base), ensure_ascii=False, indent=2))
    except allocation.AllocationError as error:
        raise RecordError(str(error)) from None
    return 0


def _print_allocation(table: dict) -> None:
    for key, server in sorted(table["servers"].items()):
        flags = [server.get("status", "?")]
        if not server.get("available", True):
            flags.append("UNAVAILABLE")
        if server.get("exclusive"):
            flags.append(f"exclusive={server['exclusive']}")
        aliases = [a for a in server.get("aliases", []) if a != key]
        print(f"{key}{' (' + ', '.join(aliases) + ')' if aliases else ''}: {' '.join(flags)}")
        for index, gpu in sorted(server["gpus"].items(), key=lambda kv: int(kv[0])):
            state = [gpu.get("cycle") or "-"]
            if not gpu.get("available", True):
                state.append("UNAVAILABLE")
            if gpu.get("status") == "absent":
                state.append("absent")
            print(f"  GPU {index} {gpu.get('name', '')}: {' '.join(state)}")


def cmd_alloc(args) -> int:
    """The GPU allocation table (D35). The server list comes from ~/.ssh/config at each sync."""
    from . import allocation
    base = _alloc_base(args)
    try:
        if args.action == "sync":
            text = Path(args.ssh_config).expanduser().read_text(encoding="utf-8")
            table = allocation.sync(base, text, prober=None if args.no_probe else allocation.probe_gpus,
                                    actor=args.actor)
            _print_allocation(table)
        elif args.action == "show":
            _print_allocation(allocation.load_allocation(base))
        elif args.action in ("set", "free"):
            if not args.server or not args.gpus:
                raise RecordError(f"alloc {args.action} needs a server and GPUs (indices such as 0,1 or 'all')")
            if args.action == "set" and not args.cycle:
                raise RecordError("alloc set needs --cycle <project>/<cycle>")
            done = allocation.assign(base, args.server, args.gpus, args.cycle if args.action == "set" else None,
                                     args.actor)
            print(f"{args.action}: {args.server} GPUs {', '.join(done)}" + (f" -> {args.cycle}" if args.action == "set" else ""))
        elif args.action == "server":
            if not args.server:
                raise RecordError("alloc server needs a server")
            available = None if args.available is None else args.available == "yes"
            exclusive = "" if args.exclusive is None else (None if args.exclusive == "none" else args.exclusive)
            allocation.set_server(base, args.server, args.actor, available=available, exclusive=exclusive,
                                  gpu_spec=args.gpus)
            _print_allocation({"servers": {k: v for k, v in allocation.load_allocation(base)["servers"].items()
                                           if k == allocation.find_server(allocation.load_allocation(base), args.server)[0]}})
    except allocation.AllocationError as error:
        raise RecordError(str(error)) from None
    return 0


def cmd_archive(args) -> int:
    from .store import archive_search
    root = find_data_root(args.data_root)
    hits = archive_search(root, " ".join(args.words), limit=args.limit)
    if args.hub:  # a silo also searches its hub (the project archive and reports)
        for other in tower.related_roots(root):
            hits += [{**h, "path": f"{other.name}:{h['path']}"} for h in archive_search(other, " ".join(args.words),
                                                                                       limit=args.limit)]
        hits = sorted(hits, key=lambda h: -h["score"])[:args.limit]
    for hit in hits:
        print(f"{hit['score']:7.3f}  {hit['path']}#{hit['heading'] or '(top)'}\n         {hit['snippet']}")
    if not hits:
        print("no section matches. Try other words, or read archive/INDEX.md.")
    return 0


def cmd_grants(args) -> int:
    from .records import GRANT_CATEGORIES
    if args.categories:
        for name, text in GRANT_CATEGORIES.items():
            print(f"{name}: {text}")
        return 0
    store = Store(find_data_root(args.data_root))
    grants = (list(store.records("grant")) if args.all
              else store.active_grants(args.holder, args.experiment))
    for grant in grants:
        f = grant.fields
        print(f"{grant.ref} {f['holder']} {f['category']} experiment={f['experiment_id']} "
              f"expires={f['expires'][:60]} constraints={f['constraints']}")
    if not grants:
        print("no active grants")
    return 0


def cmd_fork(args) -> int:
    """Role forks of dt_main (researcher decision 2026-12-04): a side discussion or the slides, apart from
    the main stream. A fork reads; it does not publish, message dt_main, or change the allocation."""
    root = find_data_root(args.data_root)
    if args.action == "list":
        for name, role in tower.fork_roles(root).items():
            session = tower.running(tower.session_name(name, root))
            reports = sorted((root / "archive" / "reports").glob(f"*_{name}*.md"))
            print(f"{name}: role {role}, session {session['id'] if session else 'none'}, "
                  f"latest document {reports[-1].name if reports else 'none'}")
        return 0
    if not args.label:
        raise RecordError(f"fork {args.action} needs a label")
    if args.action == "open":
        session = tower.open_fork(args.label, args.role, root, full=args.full, model=args.model)
        print(json.dumps(session, ensure_ascii=False))
    else:
        removed = tower.close_fork(args.label, root)
        print(f"closed main_{args.label}: stopped {', '.join(removed) or 'no session'}")
    return 0


def cmd_tower(args) -> int:
    if args.action in ("start", "restart"):
        session = tower.start(args.name, find_data_root(args.data_root), args.model, args.prompt,
                              replace=args.action == "restart", resume=args.resume)
        print(json.dumps(session, ensure_ascii=False))
    elif args.action == "fork":
        session = tower.fork(args.name, find_data_root(args.data_root), args.model, replace=args.replace)
        print(json.dumps(session, ensure_ascii=False))
    elif args.action == "stop":
        removed = tower.stop(tower.session_name(args.name, find_data_root(args.data_root)))
        print(f"stopped and removed: {', '.join(removed) or 'none'}")
    elif args.action == "command":
        print(" ".join(tower.start_command(args.name, find_data_root(args.data_root), args.model)))
    else:
        names = set(tower.peers(find_data_root(args.data_root)).values())
        for session in tower.sessions():
            if session.get("name") in names:
                print(json.dumps({**session, "remote_control": tower.remote_url(session)}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness", description=__doc__)
    parser.add_argument("--data-root", help="data root path (default: HARNESS_DATA_ROOT or .harness-data-root)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create a data root and point this repository to it")
    p.add_argument("path")
    p.add_argument("--no-pointer", action="store_true", help="do not write .harness-data-root")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("root", help="print the data root path")
    p.set_defaults(func=cmd_root)

    p = sub.add_parser("publish", help="validate a draft and store it as an immutable record")
    p.add_argument("kind", choices=KINDS)
    p.add_argument("file")
    p.add_argument("--actor", required=True, choices=ACTORS)
    p.add_argument("--dry-run", action="store_true", help="validate only. Do not store the record")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("cancel", help="stop a task: the executor kills its run and writes a CANCELLED result")
    p.add_argument("task", help="task ID or reference")
    p.add_argument("--reason", required=True)
    p.add_argument("--actor", required=True, choices=("DT", "ET", "RESEARCHER"))
    p.add_argument("--dry-run", action="store_true", help="validate only. Do not store the record")
    p.set_defaults(func=cmd_cancel)

    p = sub.add_parser("handoff-draft", help="write a draft of the next handoff revision")
    p.add_argument("experiment")
    p.add_argument("--out", help="draft file path (default: print)")
    p.set_defaults(func=cmd_handoff_draft)

    p = sub.add_parser("status", help="overview of experiments, tasks, results, and verdicts")
    p.add_argument("--experiment")
    p.add_argument("--all", action="store_true", help="show all lines of the finished experiments too")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("show", help="print a record by ID or reference")
    p.add_argument("record")
    p.add_argument("--ref-only", action="store_true")
    p.add_argument("--front", action="store_true", help="only the reference, the front matter, and the section names")
    p.add_argument("--section", help="only the '## ' section whose heading starts with this text")
    p.add_argument("--procedure", action="store_true",
                   help="only the procedure part of a handoff, for a blind design review (no intent, no gates)")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("list", help="list records")
    p.add_argument("kind", nargs="?", choices=KINDS)
    p.add_argument("--experiment")
    p.add_argument("--refs", action="store_true", help="print full references with SHA-256")
    p.add_argument("--last", type=int, default=40, help="show the newest N records (default 40)")
    p.add_argument("--all", action="store_true", help="show every matching record")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("verify", help="check hashes, journal entries, schemas, and references")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("message", help="format a cross-session message")
    p.add_argument("--type", required=True, choices=messages.MESSAGE_TYPES)
    p.add_argument("--ref", action="append")
    p.add_argument("--body-file")
    p.set_defaults(func=cmd_message)

    p = sub.add_parser("messages", help="print the message ledger")
    p.add_argument("--last", type=int)
    p.set_defaults(func=cmd_messages)

    p = sub.add_parser("executor", help="run the executor daemon, show its status, or run one worker")
    p.add_argument("action", choices=("watch", "status", "worker"))
    p.add_argument("task", nargs="?")
    p.add_argument("--once", action="store_true", help="watch: run one scan and exit")
    p.set_defaults(func=cmd_executor)

    p = sub.add_parser("wait", help="wait for the result of a task and print it")
    p.add_argument("task", help="task ID or reference")
    p.add_argument("--timeout-minutes", type=float, default=60)
    p.add_argument("--poll-seconds", type=float, default=5)
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("git", help="push, fetch, pull, or ls-remote the origin of a workspace (ET)")
    p.add_argument("repo", help="workspace repository path")
    p.add_argument("verb", choices=GIT_VERBS)
    p.add_argument("rest", nargs=argparse.REMAINDER, help="arguments after 'origin', such as a branch")
    p.set_defaults(func=cmd_git)

    p = sub.add_parser("handover", help="write a session handover and request a new tower session")
    p.add_argument("tower", help="a tower of this data root, such as dt, et, vt, dt_main, or main_<label>")
    p.add_argument("file")
    p.set_defaults(func=cmd_handover)

    p = sub.add_parser("drafts", help="delete the old drafts of a tower (handover does this for drafts.prune_towers: dt, et, vt)")
    p.add_argument("action", choices=("prune",))
    p.add_argument("tower", help="a tower of this data root")
    p.add_argument("--keep-days", type=float, help="default: drafts.keep_days in config.json (7)")
    p.add_argument("--dry-run", action="store_true", help="print the files and delete nothing")
    p.set_defaults(func=cmd_drafts)

    p = sub.add_parser("silo", help="silos of the project hub: init N <workspace>=<sha>..., start N, list, "
                                     "or N <command> to run publish, show, list, status, handoff-draft, grants, "
                                     "messages, verify, or archive in silo N")
    p.add_argument("target", help="init, start, list, or a silo number")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_silo)

    p = sub.add_parser("registry", help="the data-root registry: projects, hubs, cycles, allocation check modes")
    p.add_argument("action", choices=("show", "add"))
    p.add_argument("name", nargs="?", help="a short name of the data root, such as faculty-opsd")
    p.add_argument("--path", help="the data root path")
    p.add_argument("--project", help="the project code, such as vad")
    p.add_argument("--cycle", help="the cycle name, such as main or s1 (a cycle root only)")
    p.add_argument("--kinds", default="cycle", help="hub, cycle, or hub,cycle")
    p.add_argument("--allocation", default="warn", choices=("off", "warn", "enforce"))
    p.add_argument("--actor", default="RESEARCHER")
    p.set_defaults(func=cmd_registry)

    p = sub.add_parser("alloc", help="the GPU allocation table of the servers in ~/.ssh/config")
    p.add_argument("action", choices=("sync", "show", "set", "free", "server"))
    p.add_argument("server", nargs="?", help="a server name or any of its ssh aliases")
    p.add_argument("gpus", nargs="?", help="GPU indices such as 0,1,2 or 'all'")
    p.add_argument("--cycle", help="the occupying cycle, <project>/<cycle>")
    p.add_argument("--available", choices=("yes", "no"), help="alloc server: the availability flag")
    p.add_argument("--exclusive", help="alloc server: reserve the whole server for a cycle, or 'none'")
    p.add_argument("--ssh-config", default="~/.ssh/config")
    p.add_argument("--no-probe", action="store_true", help="alloc sync: do not ask the servers for their GPUs")
    p.add_argument("--actor", default="RESEARCHER")
    p.set_defaults(func=cmd_alloc)

    p = sub.add_parser("archive", help="search the archive and the record bodies by keywords (BM25)")
    p.add_argument("action", choices=("search",))
    p.add_argument("words", nargs="+", help="search words")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--hub", action="store_true", help="also search the related data roots (a silo: its hub)")
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("grants", help="list active standing grants")
    p.add_argument("--holder", choices=("et", "vt"))
    p.add_argument("--experiment")
    p.add_argument("--all", action="store_true", help="also list revoked and expired grants")
    p.add_argument("--categories", action="store_true", help="list the grant categories")
    p.set_defaults(func=cmd_grants)

    p = sub.add_parser("fork", help="open, close, or list the role forks main_<label> of dt_main (researcher only)")
    p.add_argument("action", choices=("open", "close", "list"))
    p.add_argument("label", nargs="?", help="the fork label: main_<label> is the tower name")
    p.add_argument("--role", choices=tuple(tower.ROLES), default="discuss")
    p.add_argument("--full", action="store_true", help="open: copy the whole dt_main conversation, not the summary")
    p.add_argument("--model", help="open: model of the fork session")
    p.set_defaults(func=cmd_fork)

    p = sub.add_parser("tower", help="start or list tower sessions")
    p.add_argument("action", choices=("start", "restart", "stop", "status", "command", "fork"))
    p.add_argument("name", nargs="?", help="a tower of this data root, such as dt, et, vt, dt_main, or main_<label>")
    p.add_argument("--model", help="model for the session, such as sonnet or opus")
    p.add_argument("--prompt", help="first prompt for the session")
    p.add_argument("--resume", help="continue an earlier tower conversation (session ID or its prefix)")
    p.add_argument("--replace", action="store_true", help="fork: stop the existing fork session first")
    p.set_defaults(func=cmd_tower)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    names = [getattr(args, key) for key in ("tower", "name") if getattr(args, key, None)]
    if args.command in ("handover", "drafts", "tower") and names:
        try:
            known = tower.all_towers(find_data_root(args.data_root))
        except RecordError:
            known = tower.TOWERS
        if names[0] not in known:
            print(f"harness: {names[0]!r} is not a tower of this data root ({', '.join(known)})", file=sys.stderr)
            return 2
    if args.command == "tower" and args.action in ("start", "restart", "stop", "command", "fork") and not args.name:
        print(f"harness: tower {args.action} needs a tower name", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except (RecordError, OSError) as error:
        messages_ = error.errors if isinstance(error, RecordError) else [str(error)]
        for message in messages_:
            print(f"harness: {message}", file=sys.stderr)
        return 2
