import json
import tempfile
import unittest
from pathlib import Path

from harness import allocation
from harness.store import Store, init_data_root

SSH_CONFIG = """
Host *
    ServerAliveInterval 30
Host A100_8 a100-alias
    HostName 10.0.0.7
Host A6000_4
    HostName 10.0.0.8
Host A6000_4_ADMIN
    HostName 10.0.0.8
Host proxy-server github-*
    HostName 10.0.0.9
"""
ADDRESSES = {"A100_8": "10.0.0.7:22", "a100-alias": "10.0.0.7:22", "A6000_4": "10.0.0.8:22",
             "A6000_4_ADMIN": "10.0.0.8:22", "proxy-server": "10.0.0.9:22"}


def prober_with(gpus_by_alias):
    def probe(alias):
        if alias not in gpus_by_alias:
            return {"status": "no-gpu", "gpus": {}}
        if gpus_by_alias[alias] is None:
            return {"status": "unreachable", "detail": "timeout"}
        return {"status": "present", "gpus": {str(i): {"uuid": f"GPU-{alias}-{i}", "name": "A"}
                                               for i in range(gpus_by_alias[alias])}}
    return probe


class AllocationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = init_data_root(self.base / "vad-main", write_pointer=False)
        (self.root / "config.json").write_text(json.dumps({"servers": {
            "a100": {"transport": "ssh", "ssh_host": "a100-alias"},
            "a6000": {"transport": "ssh", "ssh_host": "A6000_4_ADMIN"}}}))
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, gpus=None, config=SSH_CONFIG):
        return allocation.sync(self.base, config, resolver=ADDRESSES.get,
                               prober=prober_with(gpus if gpus is not None else {"A100_8": 8, "A6000_4": 4}))

    def register(self, mode="enforce"):
        allocation.register(self.base, "vad-main", str(self.root), "vad", "main", ["hub", "cycle"], mode, "TEST")
        allocation.register(self.base, "vad-s1", str(self.base / "vad-s1"), "vad", "s1", ["cycle"], mode, "TEST")

    def task(self, server="a100", devices=None, env=None, policy="FIXED", mode="run"):
        gpu = "NONE" if devices is None and policy == "FIXED" else {
            "count": len(devices) if devices else 2, "policy": policy,
            "devices": devices if policy == "FIXED" else "SELECT_AT_RUN_TIME", "constraints": "NONE"}
        return {"mode": mode, "server": server, "gpu": gpu, "env": env or {}, "experiment_id": "VLM-X-001"}

    def test_ssh_hosts_and_grouping_by_address(self):
        self.assertEqual(allocation.ssh_hosts(SSH_CONFIG),
                         ["A100_8", "a100-alias", "A6000_4", "A6000_4_ADMIN", "proxy-server"])
        table = self.sync()
        self.assertEqual(sorted(table["servers"]), ["A100_8", "A6000_4", "proxy-server"])
        self.assertEqual(table["servers"]["A6000_4"]["aliases"], ["A6000_4", "A6000_4_ADMIN"])
        self.assertEqual(len(table["servers"]["A100_8"]["gpus"]), 8)
        self.assertEqual(table["servers"]["proxy-server"]["status"], "no-gpu")

    def test_jump_hosts_with_other_login_names_are_one_machine(self):
        a = allocation.normalize_jump("ssh -p 28345 -W %h:%p vision@203.0.113.40")
        b = allocation.normalize_jump("ssh -p 28345 -W %h:%p yerim@203.0.113.40")
        self.assertEqual(a, b)
        self.assertEqual(allocation.normalize_jump("user@jump.example:2222"), "jump.example:2222")

    def test_sync_keeps_assignments_and_marks_what_is_gone(self):
        self.register()
        self.sync()
        allocation.assign(self.base, "a100-alias", "0,1", "vad/s1", "TEST")
        allocation.set_server(self.base, "A6000_4_ADMIN", "TEST", available=False)
        table = self.sync({"A100_8": 6, "A6000_4": None},
                          config=SSH_CONFIG.replace("Host proxy-server github-*", "Host other"))
        a100 = table["servers"]["A100_8"]
        self.assertEqual(a100["gpus"]["0"]["cycle"], "vad/s1")  # kept
        self.assertEqual(a100["gpus"]["7"]["status"], "absent")  # no longer reported
        self.assertEqual(table["servers"]["A6000_4"]["status"], "unreachable")
        self.assertFalse(table["servers"]["A6000_4"]["available"])  # the manual flag is kept
        self.assertEqual(table["servers"]["proxy-server"]["status"], "absent")  # left the ssh config

    def test_assign_refuses_a_gpu_of_another_cycle_and_an_unknown_cycle(self):
        self.register()
        self.sync()
        allocation.assign(self.base, "A100_8", "0,1", "vad/s1", "TEST")
        with self.assertRaises(allocation.AllocationError):
            allocation.assign(self.base, "A100_8", "1,2", "vad/main", "TEST")
        with self.assertRaises(allocation.AllocationError):
            allocation.assign(self.base, "A100_8", "3", "deglad/main", "TEST")
        allocation.assign(self.base, "A100_8", "1", None, "TEST")  # free
        allocation.assign(self.base, "A100_8", "1,2", "vad/main", "TEST")
        journal = (self.base / "allocation-journal.jsonl").read_text()
        self.assertIn('"event": "FREED"', journal)

    def test_check_rules(self):
        self.register()
        self.sync()
        allocation.assign(self.base, "A100_8", "0,1", "vad/main", "TEST")
        allocation.assign(self.base, "A100_8", "2", "vad/s1", "TEST")
        config = self.store.config()
        check = lambda fields: allocation.check_task(self.root, config, fields)[1]  # noqa: E731
        self.assertEqual(check(self.task(devices=[0, 1])), [])
        self.assertEqual(check(self.task(env={"CUDA_VISIBLE_DEVICES": "1"})), [])
        self.assertIn("belongs to vad/s1", check(self.task(devices=[2]))[0])
        self.assertIn("does not name its GPUs", check(self.task())[0])
        self.assertIn("name different GPUs", check(self.task(devices=[0], env={"CUDA_VISIBLE_DEVICES": "1"}))[0])
        self.assertEqual(check(self.task(policy="BEST_EFFORT_JIT")), [])  # 2 GPUs of vad/main on the server
        self.assertEqual(check(self.task(mode="gpu-status")), [])
        allocation.set_server(self.base, "A100_8", "TEST", available=False, gpu_spec="1")
        self.assertIn("GPU 1 is not available", check(self.task(devices=[1]))[0])
        allocation.set_server(self.base, "A100_8", "TEST", exclusive="vad/s1")
        self.assertIn("reserved for vad/s1", " ".join(check(self.task(devices=[0]))))
        allocation.set_server(self.base, "A100_8", "TEST", available=False)
        self.assertIn("is not available", " ".join(check(self.task(devices=[0]))))
        self.assertIn("not in allocation.json", check(self.task(server="vast"))[0])
        self.assertEqual(allocation.allowed_gpus(self.root, config, self.task()), ["0"])

    def test_store_warns_or_refuses_by_mode_and_skips_unregistered_roots(self):
        self.sync()
        errors = []
        self.store._check_allocation(self.task(devices=[3]), errors)
        self.assertEqual((errors, self.store.warnings), ([], []))  # not registered: off
        self.register(mode="warn")
        self.store._check_allocation(self.task(devices=[3]), errors)
        self.assertEqual(errors, [])
        self.assertIn("allocation warning", self.store.warnings[0])
        self.assertIn("ALLOCATION_WARNING", (self.root / "journal.jsonl").read_text())
        allocation.register(self.base, "vad-main", str(self.root), "vad", "main", ["hub", "cycle"], "enforce", "TEST")
        self.store._check_allocation(self.task(devices=[3]), errors)
        self.assertIn("allocation: ", errors[0])

    def test_registry_refuses_a_second_name_for_one_root_or_cycle(self):
        self.register()
        with self.assertRaises(allocation.AllocationError):
            allocation.register(self.base, "again", str(self.root), "vad", "x", ["cycle"], "warn", "TEST")
        with self.assertRaises(allocation.AllocationError):
            allocation.register(self.base, "other", str(self.base / "o"), "vad", "s1", ["cycle"], "warn", "TEST")
        self.assertEqual(allocation.root_entry(self.root)["name"], "vad-main")
        self.assertEqual(allocation.cycles(allocation.load_registry(self.base)), {"vad/main", "vad/s1"})


if __name__ == "__main__":
    unittest.main()
