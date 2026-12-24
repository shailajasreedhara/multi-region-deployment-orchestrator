# Multi-region ECS release orchestrator

A release should not begin in the second region if its first region has not passed health checks. This project explores that failure boundary with a canary-first rollout simulator and a read-only preflight for real ECS service inventory.

## Run the preflight

Python 3.11+, standard library only.

```bash
python ecs_preflight.py ecs-release.json --inventory ecs-inventory.json
python -m unittest discover -v
```

The preflight validates the declared waves, verifies the service is active and at desired capacity with no deployment in progress, confirms the target task revision is active, and outputs the previous and target task-definition ARNs in rollout order. A failed check blocks release readiness (exit 2).

For a real non-production account, create your own manifest with the cluster, service and target task-definition ARN for each region, then run:

```bash
python ecs_preflight.py my-release.json --live
```

Live mode requires an authenticated AWS CLI and only calls ECS `describe-services` and `describe-task-definition`. It does not modify AWS. The fixture contains synthetic ARNs and is not intended for live mode. The AWS CLI adapter's command generation has unit tests; live inventory was not tested against an AWS account.

## Run the release simulation

```bash
python orchestrator.py release.json
python orchestrator.py release.json --fail-health us-east-1
python orchestrator.py release.json --fail-health us-east-1 --fail-rollback us-east-2
```

The simulator uses an in-memory adapter. The second run rolls back the changed regions in reverse order. The third exposes a failed rollback as `NEEDS_INTERVENTION` rather than reporting success. The output is an ordered JSON audit trail.

```mermaid
flowchart TD
  A[Read-only preflight] --> B[Canary region]
  B --> C{Health gate}
  C -->|Pass| D[Next region]
  C -->|Fail| E[Stop and rollback]
  D --> F{Health gate}
  F -->|Fail| E
  F -->|Pass| G[Complete after all waves]
  E --> H[Verify baseline or escalate]
```

## Design notes

The first wave contains one region, and later regions are processed serially. A baseline mismatch aborts before changes. An attempted deployment is added to the rollback set *before* invoking its adapter, so a partially applied change is not silently ignored.

Preflight and simulator are intentionally separate: the preflight plans real ECS revisions, whereas the simulator uses shared synthetic version labels to exercise control flow. Neither issues an ECS update. A future write-enabled adapter needs durable journaling, an exclusive deployment lock, timeouts, credential and approval design, and post-rollback application health verification. The current preflight supports ECS-managed deployments with a completed primary rollout; it is not a CodeDeploy blue-green controller. The project contains no employer infrastructure or credentials.
