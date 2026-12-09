import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import allocation, silo, tower
from harness.cli import main
from harness.cli import main as main_cli
from harness.records import RecordError
from harness.store import init_data_root

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dt_guard", REPO / "hooks" / "dt_guard.py")
dt_guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dt_guard)


def run(*args, cwd=None):
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class SiloTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.hub = init_data_root(self.base / "vad", write_pointer=False)
        workspace = self.hub / "workspace" / "repo"
        workspace.mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=workspace)
        (workspace / "a.txt").write_text("a\n")
        run("git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "a.txt", cwd=workspace)
        run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "one", cwd=workspace)
        self.sha = run("git", "rev-parse", "HEAD", cwd=workspace)
        self.remote = "https://example.com/repo.git"
        (self.hub / "config.json").write_text(json.dumps({
            "project": "vad",
            "towers": {"models": {"dt": "fable", "dt_main": "opus", "main_slides": "opus"},
                       "remote_control": ["dt", "et", "dt_main"], "forks": {}},
            "servers": {"a100": {"transport": "ssh", "ssh_host": "A100", "repos": {
                "repo": {"path": "/srv/harness/repo", "containers": {"c1": {"workdir": "/workspace/harness/repo"}}},
                "home": {"path": "/srv/home", "containers": {}}}}},
            "workspaces": {"repo": {"path": "workspace/repo", "remote": self.remote, "default_branch": "main",
                                    "experiment_branch_prefix": "exp/", "server_repos": ["repo", "home"],
                                    "server_outputs": "/workspace/harness/outputs"}}}))
        allocation.register(self.base, "vad", str(self.hub), "vad", None, ["hub"], "enforce", "TEST")

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_makes_a_silo_from_the_hub_and_the_main_commit(self):
        result = silo.init_silo(self.hub, 1, {"repo": self.sha})
        root = Path(result["root"])
        self.assertEqual(root.name, "vad-silo1")
        config = json.loads((root / "config.json").read_text())
        self.assertEqual(config["towers"]["name_suffix"], "_silo1")
        self.assertNotIn("forks", config["towers"])
        self.assertEqual(config["towers"]["remote_control"], ["dt", "et"])
        repo = config["servers"]["a100"]["repos"]["repo"]
        self.assertEqual(repo["path"], "/srv/harness-vad-s1/repo")
        self.assertEqual(repo["containers"]["c1"]["workdir"], "/workspace/harness-vad-s1/repo")
        self.assertNotIn("home", config["servers"]["a100"]["repos"])  # a shared path is left out
        self.assertIn("home", " ".join(result["notes"]))
        workspace = config["workspaces"]["repo"]
        self.assertEqual(workspace["experiment_branch_prefix"], "vad/s1/")
        self.assertEqual(workspace["server_outputs"], "/workspace/harness-vad-s1/outputs")
        clone = root / "workspace" / "repo"
        self.assertEqual(run("git", "rev-parse", "HEAD", cwd=clone), self.sha)
        self.assertEqual(run("git", "branch", "--show-current", cwd=clone), "vad/s1/main")
        self.assertEqual(run("git", "remote", "get-url", "origin", cwd=clone), self.remote)
        entry = allocation.root_entry(root)
        self.assertEqual((entry["cycle"], entry["hub"], entry["allocation"]), ("s1", "vad", "enforce"))
        self.assertTrue((root / "runtime" / "logs").is_dir())
        with self.assertRaises(RecordError):
            silo.init_silo(self.hub, 1, {"repo": self.sha})  # exists
        with self.assertRaises(RecordError):
            silo.init_silo(self.hub, 2, {"repo": "0" * 40})  # not a commit of the hub workspace
        self.assertEqual(silo.checkout_conflicts(self.base), [])
        self.assertTrue(silo.checkout_conflicts(self.base, ("copy", config)))  # the same checkout twice
        self.assertEqual([r["name"] for r in silo.list_silos(self.hub)], ["vad-silo1"])

    def test_silo_commands_and_branch_prefix(self):
        silo.init_silo(self.hub, 1, {"repo": self.sha})
        root = silo.silo_root(self.hub, 1)
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(silo.silo_command(self.hub, 1, ["status"]), 0)
        with self.assertRaises(RecordError):
            silo.silo_command(self.hub, 1, ["git", "x", "push"])
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = main(["--data-root", str(root), "git", str(root / "workspace" / "repo"), "push", "exp/x"])
        self.assertNotEqual(code, 0)
        self.assertIn("does not start with 'vad/s1/'", err.getvalue())

    def test_message_rules_between_hub_and_silos(self):
        silo.init_silo(self.hub, 1, {"repo": self.sha})
        silo.init_silo(self.hub, 2, {"repo": self.sha})
        s1, s2 = silo.silo_root(self.hub, 1), silo.silo_root(self.hub, 2)
        block = tower.message_block
        self.assertIsNone(block(self.hub, "dt_main", "dt_silo1"))
        self.assertIsNone(block(self.hub, "dt_main", "vt_silo2"))
        self.assertIsNotNone(block(self.hub, "dt_main", "et_silo1"))
        self.assertIsNone(block(s1, "dt", "dt_main"))
        self.assertIsNotNone(block(s1, "et", "dt_main"))
        self.assertIsNotNone(block(s1, "dt", "dt_silo2"))
        self.assertIsNone(block(s1, "dt", "et_silo1"))
        self.assertIsNone(block(s2, "vt", "Harness_Control_2"))  # not a tower session

    def test_rules_of_a_silo_tower_and_of_a_fork(self):
        silo.init_silo(self.hub, 1, {"repo": self.sha})
        s1 = silo.silo_root(self.hub, 1)
        dt_rules = tower.render_rules("dt", s1).read_text()
        self.assertIn("# Silo s1 of project vad", dt_rules)
        self.assertIn("`dt_main`", dt_rules)
        self.assertIn("vad/s1/", dt_rules)
        self.assertIn("from dt and vt only", dt_rules)
        self.assertIn("a message only at these events", dt_rules)  # no progress STATUS to dt_main
        self.assertIn("24a. Each message starts a turn of the receiver", dt_rules)
        et_rules = tower.render_rules("et", s1).read_text()
        self.assertNotIn("from dt and vt only", et_rules)
        self.assertIn("38a. Each message starts a turn of the receiver", et_rules)
        self.assertEqual(tower.render_rules("dt_main", self.hub).read_text().count("# dt_main rules"), 1)
        config = json.loads((self.hub / "config.json").read_text())
        config["towers"]["forks"] = {"slides": {"role": "slides"}}
        (self.hub / "config.json").write_text(json.dumps(config))
        self.assertIn("main_slides", tower.all_towers(self.hub))
        self.assertEqual(tower.lineage("main_slides", self.hub), ["dt", "dt_main", "roles/slides"])
        rules = tower.render_rules("main_slides", self.hub).read_text()
        self.assertIn("# Fork role: slides", rules)
        self.assertIn("You are `main_slides`", rules)
        settings = json.loads(tower.render_settings("main_slides", self.hub).read_text())
        self.assertIn(f"Edit(/{self.hub}/worklog/main_slides.md)", settings["permissions"]["allow"])
        self.assertIn("SendMessage", settings["permissions"]["deny"])
        self.assertIn(f"Edit(/{self.hub}/worklog/dt_main.md)", settings["permissions"]["deny"])
        self.assertEqual(tower.tower_model("main_slides", self.hub), "opus")
        self.assertEqual(tower.agent_name("main_slides", self.hub), "fork-slides")
        main = json.loads(tower.render_settings("dt_main", self.hub).read_text())["permissions"]
        self.assertIn("Bash(bin/harness silo *)", main["allow"])
        self.assertFalse([r for r in main["allow"] if r.startswith("Bash(bin/harness publish")])

    def test_silo_towers_read_the_hub_and_dt_main_reads_the_silos(self):
        silo.init_silo(self.hub, 1, {"repo": self.sha})
        s1 = silo.silo_root(self.hub, 1)
        dt = json.loads(tower.render_settings("dt", s1).read_text())["permissions"]
        self.assertEqual(dt["additionalDirectories"], [str(s1), str(self.hub)])
        self.assertIn("Bash(bin/harness alloc show)", dt["allow"])
        self.assertFalse([r for r in dt["allow"] if r.startswith(f"Edit(/{self.hub}/")])  # read, not write
        main = json.loads(tower.render_settings("dt_main", self.hub).read_text())["permissions"]
        self.assertIn(str(s1), main["additionalDirectories"])
        self.assertIn("Bash(bin/harness silo * publish handoff *)", main["deny"])  # the dt of the silo publishes
        dt_rules = tower.render_rules("dt", s1).read_text()
        self.assertIn(f"{self.hub}/archive/INDEX.md", dt_rules)
        self.assertIn("experiment brief", dt_rules)
        self.assertIn("approves them in the session of that dt", dt_rules)
        (self.hub / "archive" / "VLM-OLD-001.md").write_text("# VLM-OLD-001\n\n## Result\n\nThe teacher views helped.\n")
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(main_cli(["--data-root", str(s1), "archive", "search", "--hub", "teacher", "views"]), 0)
        self.assertIn("vad:archive/VLM-OLD-001.md", out.getvalue())

    def test_open_and_close_forks(self):
        (self.hub / "worklog" / "dt_main-summary.md").write_text("Main summary.\n")
        with mock.patch.object(tower, "start", return_value={"sessionId": "f"}) as start:
            tower.open_fork("lit", "discuss", self.hub)
            tower.open_fork("slides", "slides", self.hub)
            tower.open_fork("b", "discuss", self.hub)
            with self.assertRaises(RecordError):
                tower.open_fork("c", "discuss", self.hub)  # three forks are open
        self.assertIn("Main summary.", (self.hub / "worklog" / "main_lit-summary.md").read_text())
        self.assertEqual(start.call_args_list[0].args[0], "main_lit")
        with mock.patch.object(tower, "stop", return_value=["x"]):
            tower.close_fork("b", self.hub)
        self.assertEqual(set(tower.fork_roles(self.hub)), {"main_lit", "main_slides"})
        with self.assertRaises(RecordError):
            tower.close_fork("b", self.hub)

    def test_dt_guard_finds_the_draft_of_a_silo_publish(self):
        command = "bin/harness silo 1 publish handoff /tmp/d.md --actor DT"
        self.assertTrue(dt_guard.PUBLISH_RE.search(" " + command))
        self.assertEqual(dt_guard.draft_path(command), "/tmp/d.md")
        self.assertEqual(dt_guard.draft_path("bin/harness publish handoff d.md --actor DT"), "d.md")


if __name__ == "__main__":
    unittest.main()
