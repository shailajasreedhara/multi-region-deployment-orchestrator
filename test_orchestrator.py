import json, unittest
from pathlib import Path
from orchestrator import SimulationAdapter, run, validate

class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(Path("release.json").read_text())
        self.baseline = self.plan["initial_versions"]

    def adapter(self, **kwargs):
        return SimulationAdapter(dict(self.baseline), **kwargs)

    def test_success(self):
        result = run(self.plan, self.adapter())
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertEqual(set(result["versions"].values()), {"v2.1.0"})

    def test_canary_failure_blocks_other_regions(self):
        result = run(self.plan, self.adapter(fail_health={"us-east-2"}))
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertEqual(result["versions"], self.baseline)
        self.assertNotIn("us-east-1", [e.get("region") for e in result["events"] if e["action"] == "deployed"])

    def test_reverse_rollback(self):
        result = run(self.plan, self.adapter(fail_health={"us-east-1"}))
        self.assertEqual(result["versions"], self.baseline)
        self.assertEqual([e["region"] for e in result["events"] if e["action"] == "rolled_back"], ["us-east-1","us-east-2"])

    def test_failed_deploy(self):
        result = run(self.plan, self.adapter(fail_deploy={"us-east-1"}))
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertEqual(result["versions"], self.baseline)

    def test_rollback_failure(self):
        result = run(self.plan, self.adapter(fail_health={"us-east-1"}, fail_rollback={"us-east-2"}))
        self.assertEqual(result["status"], "NEEDS_INTERVENTION")

    def test_duplicate_region(self):
        self.plan["waves"].append(["us-east-1"])
        with self.assertRaises(ValueError): validate(self.plan)

    def test_baseline_mismatch(self):
        adapter = self.adapter()
        adapter.versions["us-east-1"] = "unexpected"
        with self.assertRaises(ValueError): run(self.plan, adapter)

    def test_idempotent_target(self):
        self.plan["initial_versions"] = {r: self.plan["target_version"] for r in self.baseline}
        result = run(self.plan, SimulationAdapter(dict(self.plan["initial_versions"])))
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertFalse(any(e["action"] == "deployed" for e in result["events"]))

    def test_canary_required(self):
        self.plan["waves"] = [["us-east-1","us-east-2"],["us-west-2"]]
        with self.assertRaises(ValueError): validate(self.plan)

if __name__ == "__main__":
    unittest.main()
