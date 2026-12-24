"""Read-only ECS service inventory and release plan validation."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from orchestrator import REGION

TASK_ARN = re.compile(r"^arn:(aws|aws-us-gov|aws-cn):ecs:([a-z0-9-]+):([0-9]{12}):task-definition/([A-Za-z0-9_-]+):(\d+)$")
NAME = re.compile(r"^[A-Za-z0-9_-]{1,255}$")

def read_manifest(manifest):
    if type(manifest) is not dict or set(manifest) != {"waves", "services"}:
        raise ValueError("expected waves and services")
    waves = manifest["waves"]
    if type(waves) is not list or not waves or any(type(w) is not list or not w for w in waves):
        raise ValueError("non-empty waves required")
    regions = [r for wave in waves for r in wave]
    if any(type(r) is not str or not REGION.fullmatch(r) for r in regions):
        raise ValueError("invalid region")
    if len(waves[0]) != 1 or len(regions) != len(set(regions)):
        raise ValueError("require one canary region and unique regions")
    services = manifest["services"]
    if type(services) is not dict or set(services) != set(regions):
        raise ValueError("service configuration required for each region")
    for region, config in services.items():
        if type(config) is not dict or set(config) != {"cluster","service","target_task_definition"}:
            raise ValueError(f"{region}: unexpected service configuration")
        if not all(type(config[k]) is str and NAME.fullmatch(config[k]) for k in ("cluster","service")):
            raise ValueError(f"{region}: invalid cluster or service name")
        target = config["target_task_definition"]
        match = TASK_ARN.fullmatch(target) if type(target) is str else None
        if not match or match.group(2) != region:
            raise ValueError(f"{region}: target task definition must be a full ARN in the same region")
    return regions

def validate_service(region, config, service_response, task_response):
    if type(service_response) is not dict or service_response.get("failures"):
        raise ValueError("ECS service lookup returned failures")
    services = service_response.get("services")
    if type(services) is not list or len(services) != 1 or type(services[0]) is not dict:
        raise ValueError("expected exactly one ECS service")
    service = services[0]
    if service.get("status") != "ACTIVE" or service.get("serviceName") != config["service"]:
        raise ValueError("service not active or service name does not match")
    if service.get("deploymentController", {}).get("type") != "ECS":
        raise ValueError("unsupported deployment controller; use an independent CodeDeploy workflow")
    desired = service.get("desiredCount")
    if type(desired) is not int or desired <= 0 or service.get("runningCount") != desired or service.get("pendingCount") != 0:
        raise ValueError("service is not at desired capacity")
    deployments = service.get("deployments", [])
    if len(deployments) != 1 or deployments[0].get("status") != "PRIMARY" or deployments[0].get("rolloutState") != "COMPLETED":
        raise ValueError("service has an active or incomplete deployment")
    current = service.get("taskDefinition")
    target = config["target_task_definition"]
    if deployments[0].get("taskDefinition") != current:
        raise ValueError("primary task definition differs from service baseline")
    before = TASK_ARN.fullmatch(current) if type(current) is str else None
    after = TASK_ARN.fullmatch(target)
    if not before or not after or before.groups()[:4] != after.groups()[:4]:
        raise ValueError("task definition partition, region, account or family differs")
    td = task_response.get("taskDefinition", {})
    if td.get("taskDefinitionArn") != target or td.get("status") != "ACTIVE":
        raise ValueError("target task definition not active or does not match requested ARN")
    return {"region": region, "cluster": config["cluster"], "service": config["service"],
            "previous_task_definition": current, "target_task_definition": target,
            "desired_count": desired, "action": "SKIP" if current == target else "DEPLOY"}

class FileInventory:
    def __init__(self, inventory):
        self.inventory = inventory
    def service(self, region, config):
        return self.inventory[region]["service_response"]
    def task(self, region, config):
        return self.inventory[region]["task_response"]

class AwsCliInventory:
    """Only two describe operations. Inherits the user's AWS CLI credential chain."""
    def __init__(self, executable="aws"):
        self.executable = executable
    def _read(self, region, args):
        command = [self.executable, "ecs", *args, "--region", region,
                   "--output", "json", "--no-cli-pager"]
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=25)
        return json.loads(result.stdout)
    def service(self, region, config):
        return self._read(region, ["describe-services","--cluster",config["cluster"],"--services",config["service"]])
    def task(self, region, config):
        return self._read(region, ["describe-task-definition","--task-definition",config["target_task_definition"]])

def preflight(manifest, inventory):
    regions = read_manifest(manifest)
    records, issues = {}, []
    for region in regions:
        config = manifest["services"][region]
        try:
            records[region] = validate_service(region, config, inventory.service(region, config), inventory.task(region, config))
        except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
            # Never dump CLI stderr or raw inventory, which can contain account metadata.
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            issues.append({"region": region, "reason": reason})
    waves = [[records[r] for r in wave if r in records] for wave in manifest["waves"]]
    return {"ready": not issues, "mode":"read-only", "waves":waves, "issues":issues}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inventory", type=Path, help="offline inventory fixture")
    mode.add_argument("--live", action="store_true", help="read ECS through AWS CLI; no modifications")
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text())
        inventory = FileInventory(json.loads(args.inventory.read_text())) if args.inventory else AwsCliInventory()
        result = preflight(manifest, inventory)
        print(json.dumps(result, indent=2))
        return 0 if result["ready"] else 2
    except (ValueError,OSError) as exc:
        print(f"Error: {exc}",file=sys.stderr)
        return 4

if __name__ == "__main__":
    sys.exit(main())
