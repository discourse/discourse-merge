# Inspect before starting or resuming

From the checkout on the rehearsal host, keep the original backup names. No run is created:

```bash
docker/merge-env inspect --source "$SOURCE" --destination "$DESTINATION"
```

`inspect` checks two distinct local files, probes their gzip and tar or text headers, compares native schema suffixes and checks the Linux user, host tools, launcher, templates, private run root and storage estimate. It queries the Docker context and local daemon (`docker info`); a remote context is a blocker. Use the same `--launcher`, `--space-gib` and global `--root` as setup. The default run allowance is the larger of 10 GiB and six times both compressed sizes, plus 5 GiB for Docker on its filesystem. This is a minimum, not a capacity guarantee.

`source_older_hint` means the source filename has a lower migration ID. `destination_older_hint` means the reverse. Neither changes which site keeps its identity. `equal_hints` is not proof of identical schemas. `unknown` means a hint is missing. **Compatibility stays unverified**: this does not parse SQL, enumerate uploads, discover plugins, contact a hosting provider or prove a restore. Check media and required plugins, then use [explicit pins](MERGE-DOCKER.md#1-set-up-the-merge-environment) or a reviewed profile.

## Reuse a reviewed build decision

For two full local archives in `copy` mode, a maintainer can record the exact pair and approved build in one private JSON file. Use a trusted operator-owned directory outside the checkout, not the backup directory. Create the file as the setup operator with mode `0600`. Do not accept a profile supplied by a customer: its plugin repositories supply executable code.

```json
{
  "version": 1,
  "source_url": "https://old.example.test",
  "source_sha256": "REPLACE_WITH_SOURCE_ARCHIVE_SHA256",
  "destination_sha256": "REPLACE_WITH_DESTINATION_ARCHIVE_SHA256",
  "revision": "REPLACE_WITH_TARGET_CORE_COMMIT",
  "target_schema": "20261216225114",
  "plugins": ["https://github.com/discourse/discourse-merge.git@REPLACE_WITH_PLUGIN_COMMIT"]
}
```

Replace all examples. Use `sha256sum` on each original backup. Record the confirmed target's latest migration ID (14 digits), full lowercase 40-character Git revisions and all required plugins. Only use a build whose upgrade path you have tested. Confirm the intended final host commit independently as `TARGET`; the rehearsal uses this exact core. No shipped profile claims general release compatibility.

```bash
docker/merge-env inspect --source "$SOURCE" --destination "$DESTINATION" \
  --profile "$PROFILE" --target "$TARGET" --json
```

`profile_not_matched` means stop: check ownership, permissions, pins, target, role order, schema hints and both checksums. The tool never chooses another build. Profile matching reads both files in full. After reviewing the matched pins and receiving separate setup authorization:

```bash
docker/merge-env setup --source "$SOURCE" --destination "$DESTINATION" \
  --profile "$PROFILE" --target "$TARGET"
```

Setup rechecks the profile and verifies each archive again before restore. Keep backups immutable. New inputs need a new decision and run. Profiles do not replace site confirmation, workbook review, plan approval or a separate output restore test. For remote media, SQL-only inputs or a distinct rehearsal build, use the explicit path.

## Check a run without resuming it

```bash
docker/merge-env list
docker/merge-env status "$RUN_ID" --json
```

`status` reads local evidence under a shared, nonblocking lock. It never invokes Docker, creates a lock or resumes work. `unreadable_run` can mean a busy run, missing files, unsafe permissions or invalid state. Check the ID and wait for an active operation to finish. Do not remove locks or markers. A recorded export is not proof that the handoff is still intact.

Both commands accept `--json`. A parsed request emits one object with `version: 1`, `command`, `blockers` and `actions`. Exit 0 means no reported blockers, 1 means blocked or unreadable; invalid CLI syntax exits 2 with usage on stderr. On errors fields may be absent. Reject unknown versions. `inspect` adds `inputs`, `schema_relation`, `compatibility`, storage estimates and an optional matched `build`. A readable `status` adds `run_id`, `attempt`, `stage`, `role`, `approvals` and relative `artifacts`. Actions are review hints, not executable commands or authorization. Never auto-approve a plan, hosted writes, recovery, reset or cleanup from a report.
