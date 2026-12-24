"""Simulate a staged multi-region release with deterministic audit and rollback."""
import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

REGION = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d+$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")

@dataclass
class SimulationAdapter:
    """In-memory adapter; no AWS, network, credentials, or actual resources."""
    versions: dict
    fail_health: set = field(default_factory=set)
    fail_deploy: set = field(default_factory=set)
    fail_rollback: set = field(default_factory=set)

    def current(self, region):
        return self.versions[region]

    def deploy(self, region, version):
        if region in self.fail_deploy:
            raise RuntimeError("simulated deploy failure")
        self.versions[region] = version

    def healthy(self, region):
        return region not in self.fail_health

    def rollback(self, region, version):
        if region in self.fail_rollback:
            raise RuntimeError("simulated rollback failure")
        self.versions[region] = version

def validate(plan):
    if type(plan) is not dict or set(plan) != {"target_version", "waves", "initial_versions"}:
        raise ValueError("expected target_version, waves, initial_versions")
    target = plan["target_version"]
    waves = plan["waves"]
    initial = plan["initial_versions"]
    if type(target) is not str or not VERSION.fullmatch(target):
        raise ValueError("invalid target version")
    if type(waves) is not list or not waves or any(type(w) is not list or not w for w in waves):
        raise ValueError("each wave must contain at least one region")
    regions = [r for wave in waves for r in wave]
    if any(type(r) is not str or not REGION.fullmatch(r) for r in regions):
        raise ValueError("invalid region")
    if len(regions) != len(set(regions)):
        raise ValueError("duplicate region")
    if len(waves[0]) != 1:
        raise ValueError("first wave must be a single canary region")
    if type(initial) is not dict or set(initial) != set(regions):
        raise ValueError("initial version required for each region")
    if any(type(v) is not str or not VERSION.fullmatch(v) for v in initial.values()):
        raise ValueError("invalid initial version")
    return regions

def run(plan, adapter):
    regions = validate(plan)
    target = plan["target_version"]
    initial = {r: adapter.current(r) for r in regions}
    if initial != plan["initial_versions"]:
        raise ValueError("current versions do not match release baseline")
    events, attempted = [], []
    def record(action, **data):
        events.append({"sequence": len(events)+1, "action": action, **data})
    def report(status):
        return {"status": status, "versions": {r: adapter.current(r) for r in regions}, "events": events}
    try:
        for number, wave in enumerate(plan["waves"], 1):
            record("wave_started", wave=number, regions=wave)
            for region in wave:
                if initial[region] != target:
                    # Record attempts before the call: real adapters can fail after mutation.
                    attempted.append(region)
                    adapter.deploy(region, target)
                    record("deployed", region=region, version=target)
                else:
                    record("already_at_target", region=region)
                if not adapter.healthy(region):
                    raise RuntimeError(f"health gate failed: {region}")
                record("health_passed", region=region)
            record("wave_passed", wave=number)
        return report("SUCCEEDED")
    except RuntimeError as exc:
        record("release_failed", reason=str(exc))
        rollback_failures = []
        for region in reversed(attempted):
            try:
                adapter.rollback(region, initial[region])
                if adapter.current(region) != initial[region]:
                    raise RuntimeError("baseline version not restored")
                record("rolled_back", region=region, version=initial[region])
            except RuntimeError as rollback_error:
                rollback_failures.append(region)
                record("rollback_failed", region=region, reason=str(rollback_error))
        return report("NEEDS_INTERVENTION" if rollback_failures else "ROLLED_BACK")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--fail-health", action="append", default=[])
    parser.add_argument("--fail-deploy", action="append", default=[])
    parser.add_argument("--fail-rollback", action="append", default=[])
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text())
        regions = validate(plan)
        for failure in (args.fail_health, args.fail_deploy, args.fail_rollback):
            if not set(failure) <= set(regions):
                raise ValueError("failure region must be in plan")
        adapter = SimulationAdapter(dict(plan["initial_versions"]), set(args.fail_health),
                                    set(args.fail_deploy), set(args.fail_rollback))
        result = run(plan, adapter)
        print(json.dumps(result, indent=2))
        return {"SUCCEEDED": 0, "ROLLED_BACK": 2, "NEEDS_INTERVENTION": 3}[result["status"]]
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 4

if __name__ == "__main__":
    sys.exit(main())
