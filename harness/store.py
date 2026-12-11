"""The data root: immutable record store, journal, and cross-record checks."""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from . import journal
from .records import (
    DESIGN_CHECKS, EXECUTION_MODES, INTENT_HEADING, KINDS, NONE, PRE_RUN_CHECKS, PROCEDURE_HEADING, RecordError,
    body_parts, extension, kind_of_id, make_ref, parse, parse_ref,
    serialize, sha256_bytes, split_front_matter, validate,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
POINTER_FILE = REPO_ROOT / ".harness-data-root"
ACTORS = ("DT", "ET", "VT", "EXECUTOR", "RESEARCHER")
# Character limits. config.json "limits" can change each value.
DEFAULT_LIMITS = {"handoff_body_chars": 16000,  # 16000 since 2026-11-03: fallback table and pilot plan "report_body_chars": 9000, "verdict_body_chars": 9000,
                  "directive_body_chars": 9000,
                  # PROJECT_STATE.md is the research narrative, not the log (researcher review 2026-11-02).
                  "project_state_chars": 9000,
                  # worklog/<tower>-summary.md is the handover only; older material goes to archive/.
                  "handover_summary_chars": 8000,
                  # Budgets for each handoff revision. A new revision needs researcher approval,
                  # so the counts start again only after the researcher acts.
                  "run_tasks_per_handoff": 20, "full_tasks_per_handoff": 3, "recovery_attempts": 5,
                  # D45: a FULL task can start after its pilot, with pre_run_verdict PENDING; the executor cancels it
                  # when VT gives a NOT_VALID PRE_RUN verdict for its commit.
                  "full_before_pre_run": True,
                  # Engineering directives that DT publishes without the researcher, for each handoff revision.
                  "dt_directives_per_handoff": 10,
                  # Cross-session messages from one tower to one peer in 10 minutes.
                  "messages_per_peer_per_10_minutes": 10,
                  # A tower writes a handover and gets a new session at this context size.
                  # 300000 (researcher decision 2026-11-02): each turn carries the whole context, so a lower
                  # limit cuts the input tokens of long sessions; the layered record makes a rotation cheap.
                  "context_rotate_tokens": 300000}


def context_rotate_tokens(config: dict[str, Any], tower: str) -> int:
    """The context size at which a tower rotates: limits.context_rotate_tokens_by_tower[tower] when it is set,
    else limits.context_rotate_tokens. Researcher decision 2026-11-23: DT3 edits slides, so its sessions are
    long by nature; it gets 900000."""
    limits = {**DEFAULT_LIMITS, **(config.get("limits") or {})}
    by_tower = limits.get("context_rotate_tokens_by_tower") or {}
    return int(by_tower.get(tower) or limits["context_rotate_tokens"])
# The five sections of PROJECT_STATE.md, in this order. dt_guard refuses an edit that drops one.
PROJECT_STATE_SECTIONS = ("Research question", "Where we stand", "Live hypotheses",
                          "Decisions waiting for the researcher", "Closed experiments")
PROJECT_STATE_TEMPLATE = """# Project State

## Research question

NONE

## Where we stand

NONE

## Live hypotheses

NONE

## Decisions waiting for the researcher

NONE

## Closed experiments

NONE
"""
ARCHIVE_INDEX_TEMPLATE = """# Archive index

One line for each file in archive/: `file | experiment or period | dates | result in one sentence | search words`.
Search the archive with `bin/harness archive search <words>`.

"""


@dataclass
class Record:
    record_id: str
    kind: str
    fields: dict[str, Any]
    body: str
    data: bytes

    @property
    def ref(self) -> str:
        return make_ref(self.record_id, self.data)


def find_data_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.environ.get("HARNESS_DATA_ROOT"):
        return Path(os.environ["HARNESS_DATA_ROOT"]).expanduser().resolve()
    if POINTER_FILE.exists():
        return Path(POINTER_FILE.read_text(encoding="utf-8").strip()).expanduser().resolve()
    raise RecordError("no data root: use --data-root, HARNESS_DATA_ROOT, or 'harness init'")


def init_data_root(path: Path, write_pointer: bool = True) -> Path:
    path = path.expanduser().resolve()
    for kind in KINDS:
        (path / "records" / kind).mkdir(parents=True, exist_ok=True)
    (path / "artifacts").mkdir(exist_ok=True)
    (path / "archive" / "reports").mkdir(parents=True, exist_ok=True)
    index = path / "archive" / "INDEX.md"
    if not index.exists():
        index.write_text(ARCHIVE_INDEX_TEMPLATE, encoding="utf-8")
    (path / "worklog").mkdir(exist_ok=True)
    (path / "state").mkdir(exist_ok=True)
    (path / "runtime").mkdir(exist_ok=True)
    (path / "workspace").mkdir(exist_ok=True)
    config = path / "config.json"
    if not config.exists():
        config.write_text(json.dumps({"servers": {}}, indent=2) + "\n", encoding="utf-8")
    state = path / "state" / "PROJECT_STATE.md"
    if not state.exists():
        state.write_text(PROJECT_STATE_TEMPLATE, encoding="utf-8")
    ignore = path / ".gitignore"
    if not ignore.exists():
        ignore.write_text("runtime/\n.lock\nworkspace/\n", encoding="utf-8")
    for name in ("journal.jsonl", "messages.jsonl"):
        (path / name).touch()
    if not (path / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    if write_pointer:
        POINTER_FILE.write_text(str(path) + "\n", encoding="utf-8")
    return path


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        if not (self.root / "records").is_dir():
            raise RecordError(f"not a data root: {self.root}")
        self.journal_path = self.root / "journal.jsonl"
        self.messages_path = self.root / "messages.jsonl"
        self.warnings: list[str] = []  # allocation problems in "warn" mode of the last check (D35)

    # Reading

    def path_of(self, record_id: str) -> Path:
        kind = kind_of_id(record_id)
        return self.root / "records" / kind / f"{record_id}{extension(kind)}"

    def load(self, record_id: str) -> Record:
        path = self.path_of(record_id)
        if not path.exists():
            raise RecordError(f"record {record_id} does not exist")
        data = path.read_bytes()
        kind = kind_of_id(record_id)
        fields, body = parse(kind, data.decode("utf-8"))
        return Record(record_id, kind, fields, body, data)

    def resolve(self, ref: str, kind: str) -> Record:
        record_id, sha = parse_ref(ref)
        if kind_of_id(record_id) != kind:
            raise RecordError(f"{ref} is not a {kind} reference")
        record = self.load(record_id)
        if sha256_bytes(record.data) != sha:
            raise RecordError(f"{ref}: SHA-256 does not match the stored record")
        return record

    def ids(self, kind: str) -> list[str]:
        directory = self.root / "records" / kind
        return sorted(p.stem for p in directory.glob(f"*{extension(kind)}"))

    def records(self, kind: str | None = None) -> Iterator[Record]:
        for each in ([kind] if kind else KINDS):
            for record_id in self.ids(each):
                yield self.load(record_id)

    def latest_handoff(self, experiment_id: str, approved_only: bool = False) -> Record | None:
        """The handoff revision with the highest number. With approved_only, the highest APPROVED revision:
        a DRAFT revision that waits for the VT design review (D33) does not end the grants or the DT
        directives of the APPROVED revision that runs."""
        best = None
        for record in self.records("handoff"):
            if record.fields.get("experiment_id") == experiment_id and (
                    not approved_only or record.fields.get("status") == "APPROVED") and (
                    best is None or record.fields["revision"] > best.fields["revision"]):
                best = record
        return best

    def handoff_draft(self, experiment_id: str) -> str:
        """A draft of the next handoff revision. It copies the gates and body of the latest revision."""
        latest = self.latest_handoff(experiment_id)
        if latest is None:
            fields = {"kind": "handoff", "experiment_id": experiment_id, "revision": 1, "predecessor": NONE,
                      "status": "DRAFT", "authorization": "IMPLEMENT_ONLY", "approval": NONE,
                      "gates": [{"id": "G1", "phase": "POST_RUN", "check": "<one sentence that VT can check>"}],
                      "full_run_condition": NONE}
            body = "## Scope\n\n<the experiment, its question, and the work for ET>\n"
        else:
            fields = {k: v for k, v in latest.fields.items() if k != "id"}
            fields.update(revision=latest.fields["revision"] + 1, predecessor=latest.ref,
                          status="DRAFT", approval=NONE)
            body = latest.body
        return serialize("handoff", fields, body).decode("utf-8")

    def config(self) -> dict[str, Any]:
        path = self.root / "config.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    # Publishing

    @contextmanager
    def locked(self) -> Iterator[None]:
        with (self.root / ".lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def limits(self) -> dict[str, int]:
        return {**DEFAULT_LIMITS, **(self.config().get("limits") or {})}

    def check_limits(self, kind: str, body: str) -> None:
        key = f"{kind}_body_chars"
        limit = self.limits().get(key)
        if limit is not None and len(body) > limit:
            raise RecordError(f"the {kind} body has {len(body)} characters. The limit is {limit} ({key}). "
                              "Remove repeated or settled material, or refer to it by record reference")

    def budget_usage(self, handoff_ref: str) -> dict[str, int]:
        usage = {"run_tasks": 0, "full_tasks": 0, "max_recovery_attempt": 0}
        for record in self.records("task"):
            if record.fields.get("handoff") != handoff_ref:
                continue
            if record.fields.get("mode") in ("run", "allocate-run"):
                usage["run_tasks"] += 1
            if record.fields.get("execution_class") == "FULL":
                usage["full_tasks"] += 1
            usage["max_recovery_attempt"] = max(usage["max_recovery_attempt"],
                                                record.fields.get("lineage", {}).get("attempt", 0))
        return usage

    def active_grants(self, holder: str | None = None, experiment: str | None = None,
                      today: str | None = None) -> list[Record]:
        """Grants that no revoke names and that have not expired."""
        from datetime import date
        today = today or date.today().isoformat()
        revoked = {ref for r in self.records("revoke") for ref in r.fields["revokes"]}
        active = []
        for grant in self.records("grant"):
            f = grant.fields
            if grant.ref in revoked or (holder and f["holder"] != holder):
                continue
            if experiment and f["experiment_id"] not in (NONE, experiment):
                continue
            expires = f["expires"]
            if expires.startswith("DATE:") and today > expires[5:]:
                continue
            if expires.startswith("HANDOFF:"):
                handoff = self.load(parse_ref(expires[8:])[0])
                latest = self.latest_handoff(handoff.fields["experiment_id"], approved_only=True)
                if latest is None or latest.ref != expires[8:]:
                    continue
            active.append(grant)
        return active

    def check_budgets(self, fields: dict[str, Any]) -> None:
        """Refuse a new task over a budget. Only publish checks budgets; the executor does not."""
        if fields.get("handoff", NONE) == NONE:
            return
        limits = self.limits()
        usage = self.budget_usage(fields["handoff"])
        errors = []
        if fields.get("mode") in ("run", "allocate-run") and usage["run_tasks"] >= limits["run_tasks_per_handoff"]:
            errors.append(f"the handoff already has {usage['run_tasks']} run tasks. "
                          f"The limit is {limits['run_tasks_per_handoff']} (run_tasks_per_handoff)")
        if fields.get("execution_class") == "FULL" and usage["full_tasks"] >= limits["full_tasks_per_handoff"]:
            errors.append(f"the handoff already has {usage['full_tasks']} FULL tasks. "
                          f"The limit is {limits['full_tasks_per_handoff']} (full_tasks_per_handoff)")
        attempt = fields.get("lineage", {}).get("attempt", 0)
        if attempt > limits["recovery_attempts"]:
            errors.append(f"recovery attempt {attempt} is more than the limit {limits['recovery_attempts']} "
                          "(recovery_attempts)")
        if errors:
            errors.append("Stop and report to DT. Only the researcher can raise a limit in config.json, "
                          "or approve a new handoff revision")
            raise RecordError(errors)

    def publish(self, kind: str, text: str, actor: str, dry_run: bool = False) -> Record:
        if actor not in ACTORS:
            raise RecordError(f"actor must be one of {', '.join(ACTORS)}")
        fields, body = parse(kind, text)
        if "id" in fields:
            raise RecordError("a draft must not contain 'id'. The CLI assigns the ID")
        if kind == "verdict" and "overall" in fields:
            raise RecordError("a draft must not contain 'overall'. The CLI computes it")
        validate(kind, fields, body)
        self.check_limits(kind, body)
        if kind == "task":
            self.check_budgets(fields)
        with self.locked():
            extra = self.check_references(kind, fields, body)
            record_id = self.next_id(kind, fields)
            stored = {"id": record_id, **fields, **extra}
            data = serialize(kind, stored, body)
            if dry_run:
                return Record(record_id, kind, stored, body, data)
            path = self.path_of(record_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
            except FileExistsError:
                raise RecordError(f"record {record_id} already exists") from None
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            record = Record(record_id, kind, stored, body, data)
            journal.append(self.journal_path, {"actor": actor, "event": "PUBLISHED", "ref": record.ref})
        return record

    def next_id(self, kind: str, fields: dict[str, Any]) -> str:
        if kind == "handoff":
            return f"HANDOFF-{fields['experiment_id']}-R{fields['revision']}"
        if kind in ("result", "cancel"):
            task_id, _ = parse_ref(fields["task"])
            return f"{kind.upper()}-{task_id}"
        experiment = fields.get("experiment_id")
        if kind in ("directive", "grant") and experiment == NONE:
            experiment = "GENERAL"
        if kind == "revoke":
            experiment = "GENERAL"
        if kind == "verdict":
            experiment = self.resolve(fields["handoff"], "handoff").fields["experiment_id"]
        prefix = f"{kind.upper()}-{experiment}-"
        numbers = [int(m.group(1)) for i in self.ids(kind)
                   if (m := re.fullmatch(re.escape(prefix) + r"(\d+)", i))]
        return f"{prefix}{max(numbers, default=0) + 1:03d}"

    def cancel_of(self, task_id: str) -> Record | None:
        """The cancel record of a task, or None."""
        path = self.path_of(f"CANCEL-{task_id}")
        return self.load(f"CANCEL-{task_id}") if path.exists() else None

    def check_references(self, kind: str, fields: dict[str, Any], body: str = "") -> dict[str, Any]:
        """Check rules that need other records. Return fields that the CLI adds."""
        errors: list[str] = []

        def resolve(ref: str, ref_kind: str) -> Record | None:
            try:
                return self.resolve(ref, ref_kind)
            except RecordError as error:
                errors.extend(error.errors)
                return None

        extra: dict[str, Any] = {}
        if kind == "handoff":
            latest = self.latest_handoff(fields["experiment_id"])
            expected = latest.fields["revision"] + 1 if latest else 1
            if fields["revision"] != expected:
                errors.append(f"revision must be {expected}")
            elif latest and fields["predecessor"] != latest.ref:
                errors.append(f"predecessor must be {latest.ref}")
            elif fields.get("approval") == "CORRECTION":
                self._check_correction(fields, body, latest, errors)
            elif (fields.get("status") == "APPROVED" and fields.get("authorization") in ("VALIDATION_RUN", "FULL_RUN")
                  and self.config().get("design_review", self.DESIGN_REVIEW_DEFAULT)):
                self._check_design(fields, body, resolve, errors)
            if (fields.get("authorization") in ("VALIDATION_RUN", "FULL_RUN") and fields.get("approval") != "CORRECTION"
                    and self.config().get("design_review", self.DESIGN_REVIEW_DEFAULT)):
                intent, procedure = body_parts(body)
                if not intent or not procedure or body.index(INTENT_HEADING) > body.index(PROCEDURE_HEADING):
                    errors.append(f"a VALIDATION_RUN or FULL_RUN handoff body needs a '{INTENT_HEADING}' part (the "
                                  f"question, the hypotheses, the interpretation, the basis, the use of the result) "
                                  f"and then a '{PROCEDURE_HEADING}' part (what the experiment does, not why). "
                                  "VT gives the procedure part alone to a blind reviewer (DT rule 76)")
        elif kind == "task":
            self._check_task(fields, resolve, errors)
            self._check_allocation(fields, errors)
        elif kind == "result":
            resolve(fields["task"], "task")
        elif kind == "report":
            handoff = resolve(fields["handoff"], "handoff")
            if handoff and handoff.fields["experiment_id"] != fields["experiment_id"]:
                errors.append("report and handoff name different experiments")
            for ref in fields["tasks"]:
                resolve(ref, "task")
            for ref in fields["results"]:
                resolve(ref, "result")
        elif kind == "verdict":
            extra["overall"] = self._check_verdict(fields, resolve, errors)
        elif kind == "grant" and fields["expires"].startswith("HANDOFF:"):
            handoff = resolve(fields["expires"][len("HANDOFF:"):], "handoff")
            if handoff and fields["experiment_id"] not in (NONE, handoff.fields["experiment_id"]):
                errors.append("the grant and its expiry handoff name different experiments")
        elif kind == "revoke":
            for ref in fields["revokes"]:
                resolve(ref, "grant")
        elif kind == "directive" and fields.get("origin") == "DT":
            self._check_dt_directive(fields, resolve, errors)
        elif kind == "cancel":
            task = resolve(fields["task"], "task")
            if task and self.path_of(f"RESULT-{task.record_id}").exists():
                errors.append(f"{task.record_id} already has a result. Nothing to cancel")
            elif task and self.cancel_of(task.record_id):
                errors.append(f"{task.record_id} already has {self.cancel_of(task.record_id).ref}")
        if errors:
            raise RecordError(errors)
        return extra

    @staticmethod
    def _section(body: str, prefix: str) -> str | None:
        """The text of the first '## ' section whose heading starts with prefix, or None."""
        lines = body.splitlines()
        for index, line in enumerate(lines):
            if line.startswith("## ") and line[3:].strip().startswith(prefix):
                end = next((j for j in range(index + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
                return "\n".join(lines[index + 1:end]).strip()
        return None

    def _check_allocation(self, fields: dict[str, Any], errors: list[str]) -> None:
        """The GPU allocation table (D35): a run task uses only an available server and the GPUs of its
        cycle. Mode 'enforce' refuses the task, mode 'warn' keeps the problems in self.warnings and the
        journal, mode 'off' (an unregistered root) checks nothing."""
        from . import allocation
        self.warnings = []
        mode, problems = allocation.check_task(self.root, self.config(), fields)
        if not problems:
            return
        if mode == "enforce":
            errors.extend(f"allocation: {p}" for p in problems)
        else:
            self.warnings = [f"allocation warning: {p}" for p in problems]
            journal.append(self.journal_path, {"actor": "HARNESS", "event": "ALLOCATION_WARNING",
                                               "experiment_id": fields.get("experiment_id"),
                                               "server": fields.get("server"), "problems": problems})

    def _check_correction(self, fields: dict[str, Any], body: str, latest: Record, errors: list[str]) -> None:
        """A correction revision (researcher decision 2026-11-03) fixes DT's own text: a sign error, an
        inconsistency between a definition and a decision rule, a wrong name or number. It needs no
        researcher text, so it must keep the authorization, the gate set, and the verbatim researcher
        decisions of its predecessor, and say what it corrects."""
        if latest is None or latest.fields.get("status") != "APPROVED":
            errors.append("a CORRECTION needs an APPROVED predecessor")
            return
        p = latest.fields
        if fields.get("authorization") != p.get("authorization"):
            errors.append("a CORRECTION must keep the authorization of its predecessor")
        if fields.get("full_run_condition") != p.get("full_run_condition"):
            errors.append("a CORRECTION must keep full_run_condition")
        gates = {(g.get("id"), g.get("phase")) for g in fields.get("gates", [])}
        if gates != {(g["id"], g["phase"]) for g in p["gates"]}:
            errors.append("a CORRECTION must keep the gate IDs and phases of its predecessor. "
                          "A new gate or a dropped gate needs the researcher")
        decisions = self._section(latest.body, "Researcher decisions")
        if decisions is not None and self._section(body, "Researcher decisions") != decisions:
            errors.append("a CORRECTION must keep the '## Researcher decisions' section verbatim")
        if self._section(body, "Correction") is None:
            errors.append("a CORRECTION needs a '## Correction' section that says what it corrects and why")
        for key in ("design_verdict", "design_override"):
            if fields.get(key, NONE) != p.get(key, NONE):
                errors.append(f"a CORRECTION must keep '{key}' of its predecessor")

    DESIGN_EXEMPT_SECTIONS = ("Researcher decisions", "Change in", "Design review")
    # config.json "design_review" can turn the D33 check off; only the researcher edits config.json. The test
    # package sets this default to False for the tests that are not about the design review.
    DESIGN_REVIEW_DEFAULT = True

    @classmethod
    def design_key(cls, fields: dict[str, Any], body: str) -> str:
        """The design of a handoff: its fields without the approval fields, and its body without the sections
        that the approval adds (researcher decisions, the change note, the answer to the design review)."""
        skip = ("id", "status", "approval", "revision", "predecessor", "design_verdict", "design_override")
        kept, keep = [], True
        for line in body.splitlines():
            if line.startswith("## "):
                keep = not line[3:].strip().startswith(cls.DESIGN_EXEMPT_SECTIONS)
            if keep:
                kept.append(line)
        design = {k: v for k, v in fields.items() if k not in skip}
        return json.dumps(design, sort_keys=True) + "\n" + " ".join(" ".join(kept).split())

    def _check_design(self, fields: dict[str, Any], body: str, resolve, errors: list[str]) -> None:
        """An APPROVED VALIDATION_RUN or FULL_RUN handoff (researcher decision 2026-11-24, D33) cites a DESIGN
        verdict of VT on a DRAFT revision with the same design. A NOT_VALID design verdict needs
        'design_override': researcher text that accepts the findings (dt_guard checks that the researcher
        typed it). Checked at publish time only, so older handoffs stay valid."""
        ref = fields.get("design_verdict", NONE)
        if ref == NONE:
            errors.append("an APPROVED VALIDATION_RUN or FULL_RUN handoff needs 'design_verdict': the reference of "
                          "a DESIGN verdict of VT on a DRAFT revision with the same design. Publish the design as a "
                          "DRAFT revision and send REVIEW_REQUEST to vt first")
            return
        verdict = resolve(ref, "verdict")
        if not verdict:
            return
        if verdict.fields.get("phase") != "DESIGN":
            errors.append("'design_verdict' must name a verdict with phase DESIGN")
            return
        reviewed = resolve(verdict.fields["handoff"], "handoff")
        if not reviewed:
            return
        if reviewed.fields["experiment_id"] != fields["experiment_id"]:
            errors.append("the design verdict reviewed a handoff of another experiment")
        elif self.design_key(reviewed.fields, reviewed.body) != self.design_key(fields, body):
            errors.append(f"the design changed after the review of {reviewed.record_id}: fields, gates, or body "
                          "(other than '## Researcher decisions', '## Change in ...', and '## Design review') differ. "
                          "Publish the changed design as a new DRAFT revision and ask vt for a new DESIGN verdict")
        if verdict.fields.get("overall") != "VALID" and fields.get("design_override", NONE) == NONE:
            errors.append(f"{verdict.record_id} is NOT_VALID. The researcher must accept its findings: put the "
                          "researcher's words verbatim in 'design_override', or change the design and ask for a new review")

    def _check_dt_directive(self, fields: dict[str, Any], resolve, errors: list[str]) -> None:
        """A DT directive (researcher decision 2026-11-02) carries an engineering decision of DT under
        the latest APPROVED handoff. It needs no researcher text, so its scope is limited here and in
        _check_task (no FULL task), and its count is limited for each handoff revision."""
        handoff = resolve(fields["handoff"], "handoff")
        if not handoff:
            return
        if handoff.fields["status"] != "APPROVED":
            errors.append("a DT directive needs an APPROVED handoff")
        if handoff.fields["experiment_id"] != fields["experiment_id"]:
            errors.append("the DT directive and its handoff name different experiments")
        latest = self.latest_handoff(fields["experiment_id"], approved_only=True)
        if latest and latest.ref != fields["handoff"]:
            errors.append(f"a DT directive must name the latest APPROVED handoff revision {latest.ref}")
        count = sum(1 for d in self.records("directive")
                    if d.fields.get("origin") == "DT" and d.fields.get("handoff") == fields["handoff"])
        limit = self.limits()["dt_directives_per_handoff"]
        if count >= limit:
            errors.append(f"the handoff already has {count} DT directives. The limit is {limit} "
                          "(dt_directives_per_handoff). Ask the researcher for a new handoff revision")

    def _check_pilot(self, fields: dict[str, Any], resolve, errors: list[str]) -> None:
        """A FULL run needs a pilot (researcher decision 2026-11-02): a PASS VALIDATION run of the same
        script at the same commit with env PILOT=1, so that each stage ran once on a small subset."""
        pilot_ref = fields.get("pilot", NONE)
        if pilot_ref == NONE:
            errors.append("a FULL task needs 'pilot': the reference of the PASS result of a VALIDATION run of "
                          "the same script at the same commit with env PILOT=1")
            return
        result = resolve(pilot_ref, "result")
        if not result:
            return
        checks = [(result.fields.get("outcome") == "PASS", "the pilot result is not PASS")]
        pilot = resolve(result.fields["task"], "task")
        if pilot:
            p = pilot.fields
            checks += [
                (p.get("mode") in EXECUTION_MODES and p.get("execution_class") == "VALIDATION",
                 "the pilot is not a VALIDATION run"),
                (p.get("commit") == fields["commit"], "the pilot ran a different commit"),
                ((p.get("entrypoint") or [None])[0] == fields["entrypoint"][0], "the pilot ran a different script"),
                ((p.get("env") or {}).get("PILOT") == "1", "the pilot task has no env PILOT=1"),
                (p.get("experiment_id") == fields["experiment_id"], "the pilot names a different experiment"),
            ]
        errors.extend(message for passed, message in checks if not passed)

    def _check_task(self, fields: dict[str, Any], resolve, errors: list[str]) -> None:
        handoff = None
        if fields["handoff"] != NONE:
            handoff = resolve(fields["handoff"], "handoff")
            if handoff and handoff.fields["experiment_id"] != fields["experiment_id"]:
                errors.append("task and handoff name different experiments")
        if fields["source"] == "HANDOFF":
            if fields["handoff"] == NONE:
                errors.append("a HANDOFF task needs a handoff reference")
            elif handoff:
                if handoff.fields["status"] != "APPROVED":
                    errors.append("the handoff is not APPROVED")
                # FULL_RUN also covers the VALIDATION runs that come before the VT PRE_RUN verdict.
                allowed = {"VALIDATION": ("VALIDATION_RUN", "FULL_RUN"), "FULL": ("FULL_RUN",)}.get(
                    fields["execution_class"])
                if allowed and handoff.fields["authorization"] not in allowed:
                    errors.append(f"execution_class {fields['execution_class']} needs authorization "
                                  f"{' or '.join(allowed)}, the handoff has {handoff.fields['authorization']}")
        if fields.get("directive", NONE) != NONE:
            directive = resolve(fields["directive"], "directive")
            if directive:
                needed = "REMOTE_RUN" if fields["mode"] in ("run", "allocate-run", "inspect") else None
                if directive.fields["target"] != "et":
                    errors.append("the directive does not target et")
                if needed and directive.fields["scope"] != needed:
                    errors.append(f"mode {fields['mode']} needs a directive with scope {needed}, "
                                  f"the directive has {directive.fields['scope']}")
                if directive.fields["experiment_id"] not in (NONE, fields["experiment_id"]):
                    errors.append("the directive names a different experiment")
                if directive.fields.get("origin") == "DT" and fields["execution_class"] == "FULL":
                    errors.append("a DT directive cannot authorize a FULL task. A FULL task needs the handoff "
                                  "and a VALID PRE_RUN verdict")
        if fields["execution_class"] == "FULL" and fields["mode"] in EXECUTION_MODES:
            self._check_pilot(fields, resolve, errors)
        if fields["execution_class"] == "FULL" and fields["pre_run_verdict"] == "PENDING":
            if not self.limits().get("full_before_pre_run"):
                errors.append("pre_run_verdict PENDING needs limits.full_before_pre_run in config.json")
            elif self.pre_run_state(fields["handoff"], fields["commit"]) == "NOT_VALID":
                errors.append("the latest PRE_RUN verdict for this commit is NOT_VALID")
        elif fields["execution_class"] == "FULL" and fields["pre_run_verdict"] != NONE:
            verdict = resolve(fields["pre_run_verdict"], "verdict")
            if verdict:
                checks = (
                    (verdict.fields.get("phase") == "PRE_RUN", "the pre_run_verdict is not a PRE_RUN verdict"),
                    (verdict.fields.get("overall") == "VALID", "the pre_run_verdict is not VALID"),
                    (verdict.fields.get("subject", {}).get("commit") == fields["commit"],
                     "the pre_run_verdict names a different commit"),
                    (self._verdict_handoff_matches(verdict.fields.get("handoff"), fields["handoff"]),
                     "the pre_run_verdict names a different handoff"),
                )
                errors.extend(message for passed, message in checks if not passed)
        for key in ("parent", "recovery_of"):
            value = fields["lineage"][key]
            if value != NONE and not self.path_of(value).exists():
                errors.append(f"lineage {key} {value} does not exist")
        servers = self.config().get("servers") or {}
        if servers:
            server = servers.get(fields["server"])
            if server is None:
                errors.append(f"server {fields['server']!r} is not in config.json")
            elif fields["repo"] not in (server.get("repos") or {}):
                errors.append(f"repo {fields['repo']!r} is not configured for server {fields['server']!r}")

    def pre_run_state(self, handoff: str, commit: str) -> str | None:
        """The overall of the latest PRE_RUN verdict for this handoff (or its promoted predecessor) and commit, or
        None when VT has given none."""
        latest = None
        for verdict in self.records("verdict"):
            if (verdict.fields.get("phase") == "PRE_RUN"
                    and verdict.fields.get("subject", {}).get("commit") == commit
                    and self._verdict_handoff_matches(verdict.fields.get("handoff"), handoff)):
                if latest is None or _sequence(verdict.record_id) >= _sequence(latest.record_id):
                    latest = verdict  # verdict IDs of one experiment count up: VERDICT-<EXP>-<NNN>
        return latest.fields.get("overall") if latest else None

    def _verdict_handoff_matches(self, verdict_handoff: str | None, task_handoff: str) -> bool:
        """A PRE_RUN verdict binds the task handoff, or the predecessor that set
        ALL_PRE_RUN_GATES_VALID with the same PRE_RUN gates (the promotion to FULL_RUN)."""
        if verdict_handoff == task_handoff:
            return True
        try:
            successor = self.resolve(task_handoff, "handoff")
            if successor.fields["predecessor"] != verdict_handoff:
                return False
            predecessor = self.resolve(verdict_handoff, "handoff")
        except RecordError:
            return False

        def pre_run(record: Record) -> list:
            return sorted((g["id"], g["check"]) for g in record.fields["gates"] if g["phase"] == "PRE_RUN")

        return (predecessor.fields["full_run_condition"] == "ALL_PRE_RUN_GATES_VALID"
                and successor.fields["authorization"] == "FULL_RUN"
                and pre_run(predecessor) == pre_run(successor))

    def _check_verdict(self, fields: dict[str, Any], resolve, errors: list[str]) -> str:
        handoff = resolve(fields["handoff"], "handoff")
        subject = fields["subject"]
        if fields["phase"] == "DESIGN":
            if not handoff:
                return "NOT_VALID"
            if handoff.fields["status"] != "DRAFT":
                errors.append("a DESIGN verdict reviews a DRAFT handoff, before the researcher approves it")
            if handoff.fields["authorization"] not in ("VALIDATION_RUN", "FULL_RUN"):
                errors.append("a DESIGN verdict reviews a VALIDATION_RUN or FULL_RUN handoff")
            given = {g["id"] for g in fields["gates"]}
            if given != set(DESIGN_CHECKS):
                errors.append(f"a DESIGN verdict has exactly the checks {sorted(DESIGN_CHECKS)}, got {sorted(given)}")
            valid = given == set(DESIGN_CHECKS) and all(g["verdict"] == "VALID" for g in fields["gates"])
            return "VALID" if valid else "NOT_VALID"
        if subject["report"] != NONE:
            resolve(subject["report"], "report")
        for ref in subject["results"]:
            result = resolve(ref, "result")
            task = resolve(result.fields["task"], "task") if result else None
            # D45: a FULL task that started with pre_run_verdict PENDING has a result only after a VALID PRE_RUN verdict
            if (fields["phase"] == "POST_RUN" and task and task.fields.get("pre_run_verdict") == "PENDING"
                    and self.pre_run_state(task.fields["handoff"], task.fields["commit"]) != "VALID"):
                errors.append(f"{task.record_id} started before its PRE_RUN review; a POST_RUN verdict on it needs "
                              "a VALID PRE_RUN verdict for its commit first")
        if not handoff:
            return "NOT_VALID"
        if fields["phase"] == "POST_RUN" and not subject["results"]:
            # An IMPLEMENT_ONLY handoff has no server task, so its POST_RUN verdict rests on the report
            # (seen 2026-10-27: a revision was made only to change gate phases).
            if handoff.fields["authorization"] != "IMPLEMENT_ONLY":
                errors.append("a POST_RUN verdict needs at least one result unless the handoff is IMPLEMENT_ONLY")
            elif subject["report"] == NONE:
                errors.append("a POST_RUN verdict without results needs a report")
        expected = {g["id"] for g in handoff.fields["gates"] if g["phase"] == fields["phase"]}
        if fields["phase"] == "PRE_RUN" and handoff.fields.get("design_verdict", NONE) != NONE:
            expected |= set(PRE_RUN_CHECKS)  # V3 and V4 for a handoff that had a design review
        given = {g["id"] for g in fields["gates"]}
        if not expected:
            errors.append(f"the handoff has no {fields['phase']} gates")
        elif given != expected:
            errors.append(f"verdict gates must be exactly the {fields['phase']} gates "
                          f"{sorted(expected)}, got {sorted(given)}")
        valid = bool(expected) and given == expected and all(
            g["verdict"] == "VALID" for g in fields["gates"])
        return "VALID" if valid else "NOT_VALID"

    # Integrity check

    def verify(self) -> list[str]:
        problems: list[str] = []
        published = {e.get("ref") for e in journal.read(self.journal_path) if e.get("event") == "PUBLISHED"}
        for kind in KINDS:
            for record_id in self.ids(kind):
                path = self.path_of(record_id)
                try:
                    record = self.load(record_id)
                except RecordError as error:
                    problems.append(f"{record_id}: {error}")
                    continue
                if path.stat().st_mode & 0o222:
                    problems.append(f"{record_id}: file is writable")
                if record.fields.get("id") != record_id:
                    problems.append(f"{record_id}: 'id' field does not match the file name")
                if record.ref not in published:
                    problems.append(f"{record_id}: no PUBLISHED journal entry with this SHA-256")
                fields = {k: v for k, v in record.fields.items() if k not in ("id", "overall")}
                try:
                    validate(kind, fields, record.body)
                except RecordError as error:
                    problems.append(f"{record_id}: {error}")
                for item in record.fields.get("fetched", []) if kind == "result" else []:
                    local = self.root / item.get("local_path", "")
                    if not local.is_file():
                        problems.append(f"{record_id}: fetched file {item.get('local_path')} is missing")
                    elif sha256_bytes(local.read_bytes()) != item.get("sha256"):
                        problems.append(f"{record_id}: fetched file {item.get('local_path')} does not match its SHA-256")
                for ref in _refs_in(record.fields):
                    try:
                        self.resolve(ref, kind_of_id(parse_ref(ref)[0]))
                    except RecordError as error:
                        problems.append(f"{record_id}: {error}")
        return problems


def _sections(text: str) -> Iterator[tuple[str, str]]:
    """(heading, body) for each heading of a Markdown text; the text before the first heading is one section."""
    heading, lines = "", []
    for line in text.splitlines():
        if line.startswith("#"):
            if lines or heading:
                yield heading, "\n".join(lines)
            heading, lines = line.lstrip("#").strip(), []
        else:
            lines.append(line)
    if lines or heading:
        yield heading, "\n".join(lines)


def _tokens(text: str) -> list[str]:
    # Hangul runs are tokens too: the reports for the researcher (archive/reports/) are in Korean.
    return re.findall(r"[a-z0-9][a-z0-9_.-]*|[\uac00-\ud7a3]+", text.lower())


def archive_search(root: Path, query: str, limit: int = 8) -> list[dict[str, Any]]:
    """BM25 over the sections of archive/**/*.md (with the reports in archive/reports/) and the bodies of the Markdown records.

    The corpus is small and written in STE English with a controlled vocabulary, so keyword
    search finds what a tower needs (researcher decision 2026-11-02, no external search tool)."""
    documents: list[tuple[str, str, str]] = []  # (path, heading, body)
    archive = root / "archive"
    sources = sorted(archive.rglob("*.md"))
    for kind in ("handoff", "report", "verdict", "directive"):
        sources += sorted((root / "records" / kind).glob("*.md"))
    for path in sources:
        text = path.read_text(encoding="utf-8", errors="replace")
        if not path.is_relative_to(archive):
            try:
                text = split_front_matter(text)[1]
            except RecordError:
                pass
        for heading, body in _sections(text):
            if body.strip():
                documents.append((str(path.relative_to(root)), heading, body))
    terms = _tokens(query)
    if not terms or not documents:
        return []
    token_lists = [_tokens(f"{heading}\n{body}") for _, heading, body in documents]
    average = sum(len(t) for t in token_lists) / len(token_lists)
    frequency = {term: sum(1 for t in token_lists if term in t) for term in set(terms)}
    k1, b = 1.5, 0.75
    scored = []
    for (path, heading, body), tokens in zip(documents, token_lists):
        score = 0.0
        for term in terms:
            tf = tokens.count(term)
            if not tf:
                continue
            idf = math.log(1 + (len(documents) - frequency[term] + 0.5) / (frequency[term] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(tokens) / average))
        if score > 0:
            snippet = next((line.strip() for line in body.splitlines()
                            if any(term in line.lower() for term in terms)), body.strip().splitlines()[0])
            scored.append({"path": path, "heading": heading, "score": round(score, 3), "snippet": snippet[:240]})
    scored.sort(key=lambda d: -d["score"])
    return scored[:limit]


def _sequence(record_id: str) -> int:
    tail = record_id.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else -1


def _refs_in(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        try:
            parse_ref(value)
        except RecordError:
            return
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _refs_in(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _refs_in(item)
