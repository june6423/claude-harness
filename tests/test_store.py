import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import journal
from harness.cli import main
from harness.records import RecordError, compute_outcome, parse, parse_ref, serialize
from harness.store import Store, init_data_root

FIXTURES = Path(__file__).parent / "fixtures"
COMMIT = "ff25847a583f3117ed2ee8e658a97b266e54f5a4"


def fixture(name: str, **refs: str) -> str:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    for key, value in refs.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def markdown(front: dict, body: str = "Body text.\n") -> str:
    return "---\n" + json.dumps(front, indent=2) + "\n---\n" + body


def edit_markdown(text: str, **changes) -> str:
    front, body = parse("handoff", text)
    front.update(changes)
    return markdown(front, body)


def edit_json(text: str, **changes) -> str:
    fields = json.loads(text)
    fields.update(changes)
    return json.dumps(fields)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = init_data_root(Path(self.tmp.name) / "data", write_pointer=False)
        self.store = Store(self.root)

    def tearDown(self):
        for path in self.root.rglob("*"):
            if path.is_file():
                os.chmod(path, 0o644)
        self.tmp.cleanup()

    def assertRefused(self, kind, text, fragment, actor="ET"):
        with self.assertRaises(RecordError) as caught:
            self.store.publish(kind, text, actor)
        self.assertTrue(any(fragment in e for e in caught.exception.errors),
                        f"{fragment!r} not in {caught.exception.errors}")

    def publish_handoff(self):
        return self.store.publish("handoff", fixture("handoff_transplant.md"), "DT")

    def publish_verdict(self, handoff):
        return self.store.publish("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref), "VT")

    def publish_pilot(self, task_text, **changes):
        """The PASS result of a VALIDATION run of the same script and commit with PILOT=1 (the pilot rule)."""
        fields = json.loads(task_text)
        pilot = {**fields, "execution_class": "VALIDATION", "pre_run_verdict": "NONE",
                 "env": {**fields["env"], "PILOT": "1"}, **changes}
        pilot.pop("pilot", None)
        task = self.store.publish("task", json.dumps(pilot), "ET")
        result = {"kind": "result", "task": task.ref, "transport": "OK", "preflight": "PASS", "exit_code": 0,
                  "outcome": "PASS", "git": {}, "runtime": {}, "outputs": [], "missing_outputs": [],
                  "started_at": "x", "ended_at": "y", "logs": {}, "message": "NONE"}
        return self.store.publish("result", json.dumps(result), "EXECUTOR").ref

    def full_task(self, handoff, verdict):
        """A FULL task text with its pilot published."""
        text = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF=verdict.ref)
        return edit_json(text, pilot=self.publish_pilot(text))

    # Exit criterion 2: converted records are accepted.

    def test_converted_handoff_verdict_and_task(self):
        handoff = self.publish_handoff()
        self.assertEqual(handoff.record_id, "HANDOFF-VLM-OPSD-TRANSPLANT-001-R1")
        verdict = self.publish_verdict(handoff)
        self.assertEqual(verdict.fields["overall"], "VALID")
        task = self.store.publish("task", self.full_task(handoff, verdict), "ET")
        self.assertEqual(task.record_id, "TASK-VLM-OPSD-TRANSPLANT-001-002")  # 001 is the pilot
        self.assertEqual(self.store.verify(), [])

    def test_records_are_read_only_and_journaled(self):
        handoff = self.publish_handoff()
        path = self.store.path_of(handoff.record_id)
        self.assertEqual(path.stat().st_mode & 0o777, 0o444)
        events = list(journal.read(self.store.journal_path))
        self.assertEqual(events[-1]["ref"], handoff.ref)
        self.assertEqual(events[-1]["actor"], "DT")
        self.assertEqual(self.store.resolve(handoff.ref, "handoff").data, path.read_bytes())

    def test_verify_detects_tampering(self):
        handoff = self.publish_handoff()
        path = self.store.path_of(handoff.record_id)
        os.chmod(path, 0o644)
        path.write_bytes(path.read_bytes().replace(b"Body", b"body"))
        path.write_bytes(path.read_bytes() + b"\nedited\n")
        problems = self.store.verify()
        self.assertTrue(any("writable" in p for p in problems))
        self.assertTrue(any("no PUBLISHED journal entry" in p for p in problems))

    # Exit criterion 3: invalid drafts are refused with a specific error.

    def test_draft_with_id_is_refused(self):
        text = edit_markdown(fixture("handoff_transplant.md"), id="HANDOFF-X-R1")
        self.assertRefused("handoff", text, "must not contain 'id'")

    def test_handoff_revision_order(self):
        handoff = self.publish_handoff()
        again = fixture("handoff_transplant.md")
        self.assertRefused("handoff", edit_markdown(again, revision=3, predecessor=handoff.ref),
                           "revision must be 2")
        other = "HANDOFF-VLM-OPSD-TRANSPLANT-001-R1@sha256:" + "0" * 64
        self.assertRefused("handoff", edit_markdown(again, revision=2, predecessor=other),
                           "predecessor must be")
        second = self.store.publish("handoff", edit_markdown(again, revision=2, predecessor=handoff.ref), "DT")
        self.assertEqual(second.record_id, "HANDOFF-VLM-OPSD-TRANSPLANT-001-R2")

    def test_handoff_rules(self):
        text = fixture("handoff_transplant.md")
        self.assertRefused("handoff", edit_markdown(text, approval="NONE"), "needs an 'approval' quotation")
        only_pre = [{"id": "G1", "phase": "PRE_RUN", "check": "One check."}]
        self.assertRefused("handoff", edit_markdown(text, gates=only_pre), "at least one POST_RUN gate")
        only_post = [{"id": "G1", "phase": "POST_RUN", "check": "One check."}]
        self.assertRefused("handoff", edit_markdown(text, gates=only_post), "at least one PRE_RUN gate")
        self.assertRefused("handoff", edit_markdown(text, status="FINAL"), "'status' must be one of")
        self.assertRefused("handoff", edit_markdown(text, extra=1), "unknown field 'extra'")

    def test_verdict_overall_is_computed_and_gates_must_match(self):
        handoff = self.publish_handoff()
        base = fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref)
        front, body = parse("verdict", base)
        partial = copy.deepcopy(front)
        partial["gates"][1]["verdict"] = "PARTIAL"
        self.assertEqual(self.store.publish("verdict", markdown(partial, body), "VT").fields["overall"],
                         "NOT_VALID")
        missing = copy.deepcopy(front)
        missing["gates"] = missing["gates"][:1]
        self.assertRefused("verdict", markdown(missing, body), "verdict gates must be exactly", "VT")
        with_overall = dict(front, overall="VALID")
        self.assertRefused("verdict", markdown(with_overall, body), "must not contain 'overall'", "VT")

    def test_full_task_needs_matching_valid_verdict(self):
        handoff = self.publish_handoff()
        verdict = self.publish_verdict(handoff)
        task = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF=verdict.ref)
        self.assertRefused("task", edit_json(task, pre_run_verdict="NONE"), "needs a pre_run_verdict")
        self.assertRefused("task", edit_json(task, commit="a" * 40), "names a different commit")
        front, body = parse("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref))
        front["gates"][0]["verdict"] = "INVALID"
        bad = self.store.publish("verdict", markdown(front, body), "VT")
        self.assertRefused("task", edit_json(task, pre_run_verdict=bad.ref), "is not VALID")
        wrong_hash = verdict.ref[:-1] + ("0" if verdict.ref[-1] != "0" else "1")
        self.assertRefused("task", edit_json(task, pre_run_verdict=wrong_hash), "SHA-256 does not match")

    def test_full_task_can_start_while_vt_reviews_its_commit(self):
        from harness.executor import Executor
        handoff = self.publish_handoff()
        text = edit_json(fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF="NONE"),
                         pre_run_verdict="PENDING")
        pending = edit_json(text, pilot=self.publish_pilot(text))
        full = self.store.publish("task", pending, "ET")  # D45: after the pilot, before the PRE_RUN verdict
        executor = Executor(self.store)
        self.assertEqual(executor.cancel_rejected_full_tasks(), [])
        # VT gives NOT_VALID for the commit: the executor cancels the FULL task, one time
        front, body = parse("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref))
        front["gates"][0]["verdict"] = "INVALID"
        self.store.publish("verdict", markdown(front, body), "VT")
        self.assertEqual(executor.cancel_rejected_full_tasks(), [full.record_id])
        self.assertEqual(self.store.cancel_of(full.record_id).fields["task"], full.ref)
        self.assertEqual(executor.cancel_rejected_full_tasks(), [])
        self.assertRefused("task", pending, "the latest PRE_RUN verdict for this commit is NOT_VALID")
        # a POST_RUN verdict on its result needs a VALID PRE_RUN verdict for the commit
        result = self.store.publish("result", json.dumps(
            {"kind": "result", "task": full.ref, "transport": "OK", "preflight": "PASS", "exit_code": 0,
             "outcome": "PASS", "git": {}, "runtime": {}, "outputs": [], "missing_outputs": [], "started_at": "x",
             "ended_at": "y", "logs": {}, "message": "NONE"}), "EXECUTOR")
        post, post_body = parse("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref))
        post.update(phase="POST_RUN", subject={"commit": COMMIT, "report": "NONE", "results": [result.ref]})
        self.assertRefused("verdict", markdown(post, post_body), "started before its PRE_RUN review", "VT")
        # a later VALID verdict for the commit allows a new FULL task with PENDING again
        self.publish_verdict(handoff)
        self.store.publish("task", edit_json(pending, output_root="/out/second"), "ET")
        # the researcher can turn it off
        config = json.loads((self.root / "config.json").read_text())
        config.setdefault("limits", {})["full_before_pre_run"] = False
        (self.root / "config.json").write_text(json.dumps(config))
        self.assertRefused("task", pending, "needs limits.full_before_pre_run")

    def test_verdict_on_promoting_predecessor_is_accepted(self):
        text = fixture("handoff_transplant.md")
        validation = self.store.publish("handoff", edit_markdown(
            text, authorization="VALIDATION_RUN", full_run_condition="ALL_PRE_RUN_GATES_VALID"), "DT")
        verdict = self.store.publish("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=validation.ref), "VT")
        full = self.store.publish("handoff", edit_markdown(text, revision=2, predecessor=validation.ref), "DT")
        self.store.publish("task", self.full_task(full, verdict), "ET")
        changed = parse("handoff", text)[0]["gates"]
        changed[0]["check"] = "A different check."
        third = self.store.publish("handoff", edit_markdown(text, revision=3, predecessor=full.ref, gates=changed), "DT")
        task = fixture("task_transplant_full.json", HANDOFF_REF=third.ref, VERDICT_REF=verdict.ref)
        self.assertRefused("task", task, "names a different handoff")

    def test_handoff_task_authorization_matrix(self):
        handoff = self.publish_handoff()  # APPROVED / FULL_RUN
        task = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF="NONE")
        validation = edit_json(task, source="HANDOFF", user_request="NONE", execution_class="VALIDATION")
        self.store.publish("task", validation, "ET")  # FULL_RUN also covers VALIDATION runs
        text = fixture("handoff_transplant.md")
        implement_only = edit_markdown(text, revision=2, predecessor=handoff.ref, authorization="IMPLEMENT_ONLY",
                                       gates=[{"id": "G1", "phase": "POST_RUN", "check": "One check."}])
        second = self.store.publish("handoff", implement_only, "DT")
        task = fixture("task_transplant_full.json", HANDOFF_REF=second.ref, VERDICT_REF="NONE")
        validation = edit_json(task, source="HANDOFF", user_request="NONE", execution_class="VALIDATION")
        self.assertRefused("task", validation, "needs authorization VALIDATION_RUN or FULL_RUN")

    def test_task_schema_rules(self):
        handoff = self.publish_handoff()
        task = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF="NONE")
        validation = edit_json(task, execution_class="VALIDATION")
        self.assertRefused("task", edit_json(validation, required_outputs=[]), "non-empty required_outputs")
        self.assertRefused("task", edit_json(validation, entrypoint=[]), "non-empty entrypoint")
        self.assertRefused("task", edit_json(validation, commit="ff25847"), "full 40-character commit")
        self.assertRefused("task", edit_json(validation, output_root="relative/path"), "absolute output_root")
        self.assertRefused("task", edit_json(validation, required_outputs=["../x"]), "relative path inside")
        gpu = {"count": 2, "policy": "FIXED", "devices": [6], "constraints": "NONE"}
        self.assertRefused("task", edit_json(validation, gpu=gpu), "list of 'count' GPU indices")
        self.assertRefused("task", edit_json(validation, user_request="NONE"), "must copy the user request")

    def test_server_and_repo_must_be_configured_when_config_has_servers(self):
        os.chmod(self.root / "config.json", 0o644)
        (self.root / "config.json").write_text(json.dumps({"servers": {"a100": {"repos": {"x": {}}}}}))
        handoff = self.publish_handoff()
        task = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF="NONE")
        self.assertRefused("task", edit_json(task, execution_class="VALIDATION"), "not in config.json")

    def test_result_outcome_rule(self):
        handoff = self.publish_handoff()
        verdict = self.publish_verdict(handoff)
        task = self.store.publish("task", self.full_task(handoff, verdict), "ET")
        result = {"kind": "result", "task": task.ref, "transport": "OK", "preflight": "PASS", "exit_code": 0,
                  "outcome": "PASS", "git": {}, "runtime": {}, "outputs": [], "missing_outputs": ["run/metrics.json"],
                  "started_at": "x", "ended_at": "y", "logs": {}, "message": "NONE"}
        self.assertEqual(compute_outcome(result), "FAIL")
        self.assertRefused("result", json.dumps(result), "outcome must be FAIL", "EXECUTOR")
        result.update(missing_outputs=[], exit_code=0)
        stored = self.store.publish("result", json.dumps(result), "EXECUTOR")
        self.assertEqual(stored.record_id, f"RESULT-{task.record_id}")
        self.assertRefused("result", json.dumps(result), "already exists", "EXECUTOR")

    def test_cancelled_result_needs_its_cancel(self):
        handoff = self.publish_handoff()
        verdict = self.publish_verdict(handoff)
        task = self.store.publish("task", self.full_task(handoff, verdict), "ET")
        cancel = self.store.publish("cancel", markdown({"kind": "cancel", "task": task.ref, "reason": "Stop."}), "ET")
        self.assertEqual(cancel.record_id, f"CANCEL-{task.record_id}")
        result = {"kind": "result", "task": task.ref, "transport": "OK", "preflight": "PASS", "exit_code": None,
                  "outcome": "CANCELLED", "git": {}, "runtime": {}, "outputs": [], "missing_outputs": [],
                  "started_at": "x", "ended_at": "y", "logs": {}, "message": "NONE"}
        self.assertRefused("result", json.dumps(result), "needs 'cancel'", "EXECUTOR")
        self.assertRefused("result", json.dumps({**result, "outcome": "FAIL", "cancel": cancel.ref}),
                           "needs 'cancel'", "EXECUTOR")
        self.store.publish("result", json.dumps({**result, "cancel": cancel.ref}), "EXECUTOR")
        self.assertEqual(self.store.verify(), [])

    def test_list_is_short_and_show_reads_parts(self):
        import io, sys
        from unittest import mock
        from harness.cli import main
        handoff = self.publish_handoff()
        def run(*argv):
            out = io.StringIO()
            with mock.patch.object(sys, "stdout", out):
                code = main(["--data-root", str(self.root), *argv])
            return code, out.getvalue()
        code, out = run("list")
        self.assertEqual(code, 0)
        self.assertIn("HANDOFF-VLM-OPSD-TRANSPLANT-001-R1 APPROVED FULL_RUN", out)
        self.assertNotIn("sha256", out)
        self.assertIn("@sha256:", run("list", "--refs")[1])
        code, out = run("show", handoff.record_id, "--front")
        self.assertIn('"authorization": "FULL_RUN"', out)
        self.assertIn("sections:", out)
        first = [l[3:].strip() for l in handoff.body.splitlines() if l.startswith("## ")][0]
        code, out = run("show", handoff.record_id, "--section", first[:5])
        self.assertEqual(code, 0)
        self.assertNotIn('"gates"', out)
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(run("show", handoff.record_id, "--section", "Nope")[0], 2)

    def test_archive_search_ranks_sections(self):
        from harness.store import archive_search
        self.assertTrue((self.root / "archive" / "INDEX.md").exists())  # init made the archive
        (self.root / "archive" / "VLM-DEMO-001.md").write_text(
            "# VLM-DEMO-001\n\n## Question\n\nDoes the judge temperature change accuracy?\n\n"
            "## Result\n\nThe judge at temperature 0 gave 66.3 and the rule grader 58.8.\n")
        (self.root / "archive" / "dt-log.md").write_text("# Log\n\n## 2026-10-11\n\nMasking-KD run on a100 GPU 4-7.\n")
        handoff = self.publish_handoff()
        hits = archive_search(self.root, "judge temperature")
        self.assertEqual((hits[0]["path"], hits[0]["heading"]), ("archive/VLM-DEMO-001.md", "Question"))
        self.assertIn("judge", hits[0]["snippet"].lower())
        self.assertTrue(any(h["path"].startswith("records/handoff/") for h in archive_search(self.root, "transplant")))
        self.assertEqual(archive_search(self.root, "zzzz-nothing"), [])
        self.assertEqual(archive_search(self.root, "masking-kd a100")[0]["heading"], "2026-10-11")

    def test_archive_search_finds_korean_reports(self):
        from harness.store import archive_search
        reports = self.root / "archive" / "reports"
        self.assertTrue(reports.is_dir())  # init made the reports directory
        (reports / "2026-11-09_VLM-DEMO-001_계획안.md").write_text(
            "# VLM-DEMO-001 계획안\n\n## 목적\n\n그래디언트 분석으로 상태 누출을 확인한다 (VLM-DEMO-001).\n")
        hits = archive_search(self.root, "그래디언트")
        self.assertEqual(hits[0]["path"], "archive/reports/2026-11-09_VLM-DEMO-001_계획안.md")
        self.assertEqual(hits[0]["heading"], "목적")
        self.assertEqual(archive_search(self.root, "vlm-demo-001")[0]["path"].split("/")[1], "reports")

    def test_report_needs_sections(self):
        handoff = self.publish_handoff()
        front = {"kind": "report", "experiment_id": "VLM-OPSD-TRANSPLANT-001", "handoff": handoff.ref,
                 "commits": [COMMIT], "tasks": [], "results": []}
        body = "## Changes\n\nx\n\n## Evidence\n\nx\n\n## Proposals\n\nNONE\n"
        self.assertRefused("report", markdown(front, body), "'## Deviations'")
        report = self.store.publish("report", markdown(front, body + "\n## Deviations\n\nNONE\n"), "ET")
        self.assertEqual(report.record_id, "REPORT-VLM-OPSD-TRANSPLANT-001-001")

    def directive(self, scope="REMOTE_RUN", target="et", experiment="VLM-OPSD-TRANSPLANT-001"):
        front = {"kind": "directive", "target": target, "scope": scope, "instruction": "run the base model",
                 "experiment_id": experiment}
        return self.store.publish("directive", markdown(front, "Run the BASE 4B full run.\n"), "DT")

    def test_directive_ids_and_schema(self):
        self.assertEqual(self.directive(experiment="NONE").record_id, "DIRECTIVE-GENERAL-001")
        self.assertEqual(self.directive().record_id, "DIRECTIVE-VLM-OPSD-TRANSPLANT-001-001")
        front = {"kind": "directive", "target": "dt", "scope": "ALL", "instruction": "x", "experiment_id": "NONE"}
        self.assertRefused("directive", markdown(front), "'target' must be one of", "DT")
        self.assertRefused("directive", markdown(front), "'scope' must be one of", "DT")

    def test_task_directive_scope(self):
        handoff = self.publish_handoff()
        task = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF="NONE")
        validation = json.loads(edit_json(task, execution_class="VALIDATION"))
        read_only = self.directive(scope="READ_ONLY")
        self.assertRefused("task", json.dumps(dict(validation, directive=read_only.ref)), "needs a directive with scope REMOTE_RUN")
        for_vt = self.directive(target="vt")
        self.assertRefused("task", json.dumps(dict(validation, directive=for_vt.ref)), "does not target et")
        self.store.publish("task", json.dumps(dict(validation, directive=self.directive().ref)), "ET")

    def test_budgets_per_handoff(self):
        os.chmod(self.root / "config.json", 0o644)
        (self.root / "config.json").write_text(json.dumps(
            {"limits": {"run_tasks_per_handoff": 3, "full_tasks_per_handoff": 1, "recovery_attempts": 1}}))
        handoff = self.publish_handoff()
        verdict = self.publish_verdict(handoff)
        task = json.loads(self.full_task(handoff, verdict))  # the pilot is the first run task
        first = self.store.publish("task", json.dumps(task), "ET")
        self.assertRefused("task", json.dumps(task), "full_tasks_per_handoff")
        validation = dict(task, execution_class="VALIDATION", pre_run_verdict="NONE", pilot="NONE",
                          lineage={"parent": first.record_id, "recovery_of": first.record_id, "attempt": 2})
        self.assertRefused("task", json.dumps(validation), "recovery_attempts")
        validation["lineage"]["attempt"] = 1
        self.store.publish("task", json.dumps(validation), "ET")
        self.assertRefused("task", json.dumps(validation), "run_tasks_per_handoff")
        self.assertEqual(self.store.budget_usage(handoff.ref),
                         {"run_tasks": 3, "full_tasks": 1, "max_recovery_attempt": 1})

    def test_correction_revision_keeps_the_researcher_decisions(self):
        text = fixture("handoff_transplant.md")
        front, body = parse("handoff", text)
        body1 = body + "\n## Researcher decisions (verbatim)\n\n1. \"run it\".\n\n## Rules\n\nalignment a = <mu, g>.\n"
        first = self.store.publish("handoff", markdown(front, body1), "DT")
        fixed = body1.replace("a = <mu, g>", "a = <-mu, g>") + "\n## Correction\n\nThe sign of a disagreed with rule 4.\n"
        correction = dict(front, revision=2, predecessor=first.ref, approval="CORRECTION")
        self.assertRefused("handoff", markdown(correction, body1.replace("a = <mu, g>", "a = <-mu, g>")),
                           "needs a '## Correction' section", "DT")
        self.assertRefused("handoff", markdown(dict(correction, authorization="VALIDATION_RUN"), fixed),
                           "keep the authorization", "DT")
        renamed = dict(correction, gates=[dict(front["gates"][0], id="G9")] + front["gates"][1:])
        self.assertRefused("handoff", markdown(renamed, fixed), "keep the gate IDs and phases", "DT")
        changed = fixed.replace('1. "run it".', '1. "run it twice".')
        self.assertRefused("handoff", markdown(correction, changed), "Researcher decisions", "DT")
        second = self.store.publish("handoff", markdown(correction, fixed), "DT")
        self.assertEqual(second.fields["revision"], 2)
        self.assertEqual(second.fields["approval"], "CORRECTION")
        # a correction of a DRAFT predecessor is refused
        draft = self.store.publish("handoff", edit_markdown(markdown(dict(front, revision=3, predecessor=second.ref,
                                                                          status="DRAFT", approval="NONE"), fixed)), "DT")
        self.assertRefused("handoff", markdown(dict(correction, revision=4, predecessor=draft.ref), fixed),
                           "APPROVED predecessor", "DT")

    def test_full_task_needs_a_pilot_of_the_same_script_and_commit(self):
        handoff = self.publish_handoff()
        verdict = self.publish_verdict(handoff)
        text = fixture("task_transplant_full.json", HANDOFF_REF=handoff.ref, VERDICT_REF=verdict.ref)
        self.assertRefused("task", text, "a FULL task needs 'pilot'")
        other_script = self.publish_pilot(text, entrypoint=["scripts/other.sh"])
        self.assertRefused("task", edit_json(text, pilot=other_script), "the pilot ran a different script")
        no_flag = self.publish_pilot(text, env={})
        self.assertRefused("task", edit_json(text, pilot=no_flag), "the pilot task has no env PILOT=1")
        good = self.publish_pilot(text)
        full = self.store.publish("task", edit_json(text, pilot=good), "ET")
        self.assertEqual(full.fields["pilot"], good)
        # a fix moves the commit: the old pilot no longer counts
        verdict2 = self.store.publish("verdict", edit_markdown(
            fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref),
            subject={"commit": "b" * 40, "report": "NONE", "results": []}), "VT")
        moved = edit_json(text, commit="b" * 40, pre_run_verdict=verdict2.ref, pilot=good)
        self.assertRefused("task", moved, "the pilot ran a different commit")
        self.assertRefused("task", edit_json(edit_json(text, execution_class="VALIDATION", pre_run_verdict="NONE"),
                                             pilot=good), "only a FULL task can have a pilot")

    def test_dt_directive(self):
        handoff = self.publish_handoff()
        front = {"kind": "directive", "target": "et", "scope": "REMOTE_RUN", "origin": "DT",
                 "instruction": "Install transformers 5.16.1 in the judge environment.",
                 "experiment_id": "VLM-OPSD-TRANSPLANT-001", "handoff": handoff.ref}
        self.assertRefused("directive", markdown({k: v for k, v in front.items() if k != "handoff"}),
                           "a DT directive needs 'handoff'", "DT")
        directive = self.store.publish("directive", markdown(front, "Pin the judge package.\n"), "DT")
        self.assertEqual(directive.fields["origin"], "DT")
        # a DT directive cannot authorize a FULL task
        verdict = self.publish_verdict(handoff)
        full = json.loads(self.full_task(handoff, verdict))
        self.assertRefused("task", json.dumps(dict(full, directive=directive.ref)),
                           "a DT directive cannot authorize a FULL task")
        validation = dict(full, execution_class="VALIDATION", pre_run_verdict="NONE", directive=directive.ref)
        validation.pop("pilot")
        self.store.publish("task", json.dumps(validation), "ET")
        # it must name the latest APPROVED revision; a DRAFT revision that waits for the design review (D33)
        # does not end the directives of the APPROVED revision that runs
        second = self.store.publish("handoff", edit_markdown(
            fixture("handoff_transplant.md"), revision=2, predecessor=handoff.ref, status="DRAFT",
            approval="NONE"), "DT")
        self.store.publish("directive", markdown(front, "Pin the judge package again.\n"), "DT")
        self.assertRefused("directive", markdown(dict(front, handoff=second.ref)), "needs an APPROVED handoff", "DT")
        # the count is limited for each revision
        os.chmod(self.root / "config.json", 0o644)
        (self.root / "config.json").write_text(json.dumps({"limits": {"dt_directives_per_handoff": 1}}))
        third = self.store.publish("handoff", edit_markdown(
            fixture("handoff_transplant.md"), revision=3, predecessor=second.ref), "DT")
        self.assertRefused("directive", markdown(front), "must name the latest APPROVED handoff revision", "DT")
        self.store.publish("directive", markdown(dict(front, handoff=third.ref)), "DT")
        self.assertRefused("directive", markdown(dict(front, handoff=third.ref)), "dt_directives_per_handoff", "DT")

    def design_verdict(self, handoff, failed=(), gates=("DQ1", "DQ2", "DQ3", "DQ4", "DQ5")):
        front = {"kind": "verdict", "phase": "DESIGN", "handoff": handoff.ref,
                 "subject": {"commit": "NONE", "report": "NONE", "results": []},
                 "gates": [{"id": g, "verdict": "INVALID" if g in failed else "VALID",
                            "evidence": [f"{g}: reading of the handoff"]} for g in gates]}
        return markdown(front, "## Findings\n\nThe arms differ in the view count and the diversity.\n")

    def test_design_review_before_approval(self):
        os.chmod(self.root / "config.json", 0o644)
        (self.root / "config.json").write_text(json.dumps({"design_review": True}))
        plain = fixture("handoff_transplant.md")
        front0, raw = parse("handoff", plain)
        text = markdown(front0, "# Intent\n\n## Question and direct measurement\n\nDoes the native base condition "
                                "raise the score?\n\n# Procedure\n\n" + raw)
        self.assertRefused("handoff", text, "needs 'design_verdict'")
        self.assertRefused("handoff", edit_markdown(plain, status="DRAFT", approval="NONE"), "needs a '# Intent' part")
        draft = self.store.publish("handoff", edit_markdown(text, status="DRAFT", approval="NONE"), "DT")
        self.assertRefused("verdict", self.design_verdict(draft, gates=("DQ1", "DQ2")), "exactly the checks", "VT")
        self.assertRefused("verdict", self.design_verdict(draft, gates=("G1",)), "a DESIGN verdict has the checks", "VT")
        failed = self.store.publish("verdict", self.design_verdict(draft, failed=("DQ2", "DQ4")), "VT")
        self.assertEqual(failed.fields["overall"], "NOT_VALID")
        front, body = parse("handoff", text)
        approved = dict(front, revision=2, predecessor=draft.ref, design_verdict=failed.ref)
        decided = body + "\n## Researcher decisions\n\nThe researcher keeps the design.\n"
        self.assertRefused("handoff", markdown(approved, decided), "is NOT_VALID")
        self.assertRefused("handoff", markdown(dict(approved, design_override="알고 진행한다."), body + "\n## Extra arm\n\nC.\n"),
                           "the design changed after the review")
        second = self.store.publish("handoff", markdown(dict(approved, design_override="알고 진행한다."), decided), "DT")
        self.assertEqual(second.fields["status"], "APPROVED")
        # a VT design verdict reviews only a DRAFT of a run handoff
        self.assertRefused("verdict", self.design_verdict(second), "reviews a DRAFT handoff", "VT")
        # a correction revision keeps the design review of its predecessor
        correction = dict(approved, revision=3, predecessor=second.ref, approval="CORRECTION",
                          design_override="알고 진행한다.")
        fixed = decided + "\n## Correction\n\nA wrong number.\n"
        self.assertRefused("handoff", markdown(dict(correction, design_verdict="NONE"), fixed), "must keep 'design_verdict'")
        self.store.publish("handoff", markdown(correction, fixed), "DT")
        # a new design: a new DRAFT, a VALID review, then an approval without an override
        changed = body + "\n## Extra arm\n\nSame view count, low diversity.\n"
        draft2 = self.store.publish("handoff", markdown(dict(front, revision=4, predecessor=self.store.latest_handoff(
            front["experiment_id"]).ref, status="DRAFT", approval="NONE"), changed), "DT")
        valid = self.store.publish("verdict", self.design_verdict(draft2), "VT")
        self.assertEqual(valid.fields["overall"], "VALID")
        reviewed = self.store.publish("handoff", markdown(
            dict(front, revision=5, predecessor=draft2.ref, design_verdict=valid.ref),
            changed + "\n## Design review\n\nVT found no defect.\n"), "DT")
        # a handoff with a design review gets the fixed PRE_RUN checks PC1 (V3) and PC2 (V4)
        pre = fixture("verdict_pre_run.md", HANDOFF_REF=reviewed.ref)
        self.assertRefused("verdict", pre, "verdict gates must be exactly the PRE_RUN gates", "VT")
        vfront, vbody = parse("verdict", pre)
        vfront["gates"] += [{"id": c, "verdict": "VALID", "evidence": [f"{c} reading"]} for c in ("PC1", "PC2")]
        self.assertEqual(self.store.publish("verdict", markdown(vfront, vbody), "VT").fields["overall"], "VALID")
        # the procedure view for the blind reader has no intent part and no gates
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(main(["--data-root", str(self.root), "show", reviewed.record_id, "--procedure"]), 0)
        self.assertIn("# Procedure", out.getvalue())
        self.assertIn("Same view count", out.getvalue())
        self.assertNotIn("Does the native base condition", out.getvalue())
        self.assertNotIn(front["gates"][0]["check"], out.getvalue())
        # IMPLEMENT_ONLY needs no design review
        self.store.publish("handoff", markdown(dict(front, experiment_id="VLM-OTHER-001", authorization="IMPLEMENT_ONLY",
                                                    gates=[g for g in front["gates"] if g["phase"] == "POST_RUN"]), body), "DT")

    def test_post_run_verdict_without_results_only_for_implement_only(self):
        handoff = self.publish_handoff()  # FULL_RUN
        front, body = parse("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref))
        post_gates = [g["id"] for g in handoff.fields["gates"] if g["phase"] == "POST_RUN"]
        report = self.store.publish("report", markdown(
            {"kind": "report", "experiment_id": "VLM-OPSD-TRANSPLANT-001", "handoff": handoff.ref,
             "commits": [COMMIT], "tasks": [], "results": []},
            "## Changes\n\nx\n\n## Evidence\n\nx\n\n## Proposals\n\nNONE\n\n## Deviations\n\nNONE\n"), "ET")
        front.update(phase="POST_RUN", subject={"commit": COMMIT, "report": report.ref, "results": []},
                     gates=[{"id": g, "verdict": "VALID", "evidence": ["Checked."]} for g in post_gates])
        self.assertRefused("verdict", markdown(front, body), "unless the handoff is IMPLEMENT_ONLY", "VT")
        implement = self.store.publish("handoff", edit_markdown(
            fixture("handoff_transplant.md"), revision=2, predecessor=handoff.ref, authorization="IMPLEMENT_ONLY",
            gates=[{"id": "G1", "phase": "POST_RUN", "check": "The code is reviewed."}]), "DT")
        front.update(handoff=implement.ref, gates=[{"id": "G1", "verdict": "VALID", "evidence": ["Read."]}])
        self.assertRefused("verdict", markdown(dict(front, subject={"commit": COMMIT, "report": "NONE", "results": []}),
                                               body), "without results needs a report", "VT")
        verdict = self.store.publish("verdict", markdown(front, body), "VT")
        self.assertEqual(verdict.fields["overall"], "VALID")

    def test_status_shows_a_finished_experiment_in_one_line(self):
        def status(*extra):
            out = io.StringIO()
            with mock.patch.object(sys, "stdout", out):
                self.assertEqual(main(["--data-root", str(self.root), "status", *extra]), 0)
            return out.getvalue()
        handoff = self.publish_handoff()  # FULL_RUN, no verdict: open work, all lines
        self.assertIn("budget R1", status())
        front, body = parse("verdict", fixture("verdict_pre_run.md", HANDOFF_REF=handoff.ref))
        report = self.store.publish("report", markdown(
            {"kind": "report", "experiment_id": "VLM-OPSD-TRANSPLANT-001", "handoff": handoff.ref,
             "commits": [COMMIT], "tasks": [], "results": []},
            "## Changes\n\nx\n\n## Evidence\n\nx\n\n## Proposals\n\nNONE\n\n## Deviations\n\nNONE\n"), "ET")
        implement = self.store.publish("handoff", edit_markdown(
            fixture("handoff_transplant.md"), revision=2, predecessor=handoff.ref, authorization="IMPLEMENT_ONLY",
            gates=[{"id": "G1", "phase": "POST_RUN", "check": "The code is reviewed."}]), "DT")
        front.update(phase="POST_RUN", handoff=implement.ref, subject={"commit": COMMIT, "report": report.ref,
                                                                       "results": []},
                     gates=[{"id": "G1", "verdict": "VALID", "evidence": ["Read."]}])
        self.store.publish("verdict", markdown(front, body), "VT")
        text = status()
        self.assertIn("VLM-OPSD-TRANSPLANT-001: R2 POST_RUN VALID, 0 tasks. Details: the handover summary", text)
        self.assertNotIn("budget", text)
        self.assertIn("1 finished experiment in one line", text)
        self.assertIn("budget R2", status("--all"))
        self.assertIn("budget R2", status("--experiment", "VLM-OPSD-TRANSPLANT-001"))
        # an archived experiment names its DT archive file; the -et and -vt files do not count
        (self.root / "archive").mkdir(exist_ok=True)
        (self.root / "archive" / "INDEX.md").write_text(
            "# Archive index\n\nVLM-OPSD-TRANSPLANT-001-et.md | x | x | x | x\n"
            "VLM-OPSD-TRANSPLANT-001.md | VLM-OPSD-TRANSPLANT-001 | 2026-12 | Result. | words\n")
        self.assertIn("Details: archive/VLM-OPSD-TRANSPLANT-001.md", status())

    def test_ref_format(self):
        with self.assertRaises(RecordError):
            parse_ref("TASK-X-001")
        self.assertEqual(parse_ref("TASK-X-001@sha256:" + "a" * 64)[0], "TASK-X-001")

    def test_serialize_round_trip(self):
        fields = {"id": "HANDOFF-X-R1", "kind": "handoff"}
        data = serialize("handoff", fields, "## A\n")
        self.assertEqual(parse("handoff", data.decode()), (fields, "## A\n"))


if __name__ == "__main__":
    unittest.main()
