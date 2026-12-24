import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from ecs_preflight import preflight, FileInventory, AwsCliInventory

class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(Path("ecs-release.json").read_text())
        self.inventory = json.loads(Path("ecs-inventory.json").read_text())

    def check(self):
        return preflight(self.manifest, FileInventory(self.inventory))

    def test_ready_and_ordered(self):
        result = self.check()
        self.assertTrue(result["ready"])
        self.assertEqual(result["waves"][0][0]["region"], "us-east-2")
        self.assertTrue(result["waves"][0][0]["previous_task_definition"].endswith(":7"))

    def test_inflight_deployment(self):
        self.inventory["us-east-2"]["service_response"]["services"][0]["deployments"][0]["rolloutState"]="IN_PROGRESS"
        result = self.check()
        self.assertFalse(result["ready"])
        self.assertIn("incomplete deployment", result["issues"][0]["reason"])

    def test_wrong_family(self):
        config = self.manifest["services"]["us-east-1"]
        config["target_task_definition"]=config["target_task_definition"].replace("checkout-api","other-api")
        self.inventory["us-east-1"]["task_response"]["taskDefinition"]["taskDefinitionArn"]=config["target_task_definition"]
        self.assertFalse(self.check()["ready"])

    def test_unhealthy_service(self):
        self.inventory["us-east-2"]["service_response"]["services"][0]["runningCount"]=0
        self.assertFalse(self.check()["ready"])

    def test_inactive_target(self):
        self.inventory["us-east-2"]["task_response"]["taskDefinition"]["status"]="INACTIVE"
        self.assertFalse(self.check()["ready"])

    @patch("ecs_preflight.subprocess.run")
    def test_read_only_commands(self, run):
        run.return_value = subprocess.CompletedProcess([],0,stdout='{}')
        config = self.manifest["services"]["us-east-1"]
        adapter=AwsCliInventory()
        adapter.service("us-east-1",config)
        adapter.task("us-east-1",config)
        commands = [call.args[0][2] for call in run.call_args_list]
        self.assertEqual(commands, ["describe-services", "describe-task-definition"])
        self.assertTrue(all(call.kwargs["check"] for call in run.call_args_list))

    def test_missing_inventory_blocks(self):
        del self.inventory["us-east-2"]
        self.assertFalse(self.check()["ready"])
