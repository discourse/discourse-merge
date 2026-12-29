# Discourse Merge: CLI-first architecture

**Decision:** ship a standalone operator tool, with a Discourse plugin inside the rehearsal environment. No management UI, AI runtime, or plugin installation on either live forum is required. The same CLI serves people and optional assistants. The [operator skill](../skills/discourse-merge/SKILL.md) explains the workflow; it does not implement it or authorize actions.

## Current managed path

```mermaid
flowchart TD
  Operator[Operator, optionally assisted] --> Manager[Host CLI: docker/merge-env]
  Manager --> Build[One pinned core and plugin build]
  Build --> S[Source restore and migrations]
  Build --> D[Destination restore and migrations]
  A[Source backup] --> S
  B[Destination backup] --> D
  S -->|Prepared database and media| R[Destination rehearsal environment]
  D --> R
  R --> Gate{Setup preflight}
  Gate -->|Blocked| Stop[Diagnose and rebuild copies as needed]
  Gate -->|Ready| Review[Workbook decisions and full plan]
  Review --> Approval{Operator reviews exact plan and access changes}
  Approval -->|Revise| Review
  Approval -->|Approved| Snapshot[Confirm recovery baseline for this plan]
  Snapshot --> Apply[Plugin applies and verifies]
  Apply -->|Failed after mutation| Recover[Preserve evidence and recover baseline]
  Recover --> Review
  Apply -->|Verified| Export[Backup, reports and redirect handoff]
  Export --> Test[Separate restore test on intended target build]
```

- **Host**: a dedicated Linux Docker host with launcher/templates (default `/var/discourse`), not a preconfigured `app` site. Run from a separate tool checkout. The manager copies launcher inputs into private run storage (`/var/discourse/merge-runs/<id>` by default). It fetches pinned commits, not local edits. It owns containers, logs, snapshots and recovery.
- **Engine**: `script/disco merge` in the destination copy reads `incoming_forum` with SELECT access and writes `discourse`. The source container is for restore and upgrade, not a live-site connection. The plugin owns mappings, validation, execution and verification. No second merge implementation in Python or in the skill.
- **Media**: local copy, retained remote references or preuploaded objects. Hosted preparation can write outside the rehearsal before a plan exists: require separate approval of the target. A database snapshot does not undo external writes.
- **Storage keys**: the uploader file stays on the host. The manager copies it into the destination container for target checks and upload preparation, then removes it. Recovery snapshots must never contain it. Plan, apply and verify use upload receipts, not keys.
- **Handoff**: no automatic cutover. Check the restored site, permissions, links and both sets of media. Preserve approved artifacts outside disposable storage. Old-host forwarding is a separate operation.

## Different Discourse versions

Source and destination describe **content ownership**, not upgrade order. Pick one tested build that can migrate **both** inputs forward and whose output the intended host can restore. Do not simply choose the destination version, the newest tag, or the largest filename timestamp.

| Inputs | Rehearsal decision |
| --- | --- |
| Source older | Upgrade the source copy; also migrate the destination copy if needed. |
| Destination older | Upgrade the destination copy. If the final host cannot accept the resulting backup, block handoff until a compatible target upgrade is arranged. Never downgrade the source. |
| Same release | Still check plugin revisions, migrations, schema and supported data. |
| No direct supported upgrade | Stop. Prove a supported intermediate restore/migrate/re-backup on an isolated copy, or flag unsupported. Never edit migration records to force a match. |

**Implemented checks:** `docker/merge-env` verifies core/plugin pins in each container and invokes native restore. `Runner#validate_setup!` checks the Rails destination identity, installed migration IDs on each side, and matching latest migration IDs. Full planning checks supported content and schema. Apply rechecks setup. Equal latest IDs alone do not establish complete schema equivalence. The backup suffix is evidence, not a compatibility guarantee.

## Read-only operator contract

Check the local CLI help before using these commands. Older checkouts may provide only `list`.

- `inspect` should report backup hints and host blockers separately from proven compatibility. A reviewed profile binds exact inputs and plugin pins to an independently confirmed target build. Never choose pins from archive contents or filenames alone. Keep explicit pins for advanced setups.
- `status RUN_ID --json` should describe local evidence, affected role, next review steps, approvals and artifacts without credentials, raw posts or private account lists. Treat missing fields, unknown versions and blockers as reasons to stop. `resume` is not read-only.

## Further validation

Extend the [native backup matrix](MAINTAINERS.md#cross-revision-rehearsal-december-24-2026) beyond two schema revisions of one release. Exercise different releases, an incompatible plugin, a target that is too old and interrupted physical recovery. Only advertise profiles proven by these tests.

Destination reorganization and AI orchestration are separate future work. See the [runbook](MERGE-DOCKER.md) for commands available in this checkout.
