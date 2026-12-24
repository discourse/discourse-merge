# Maintaining Discourse Merge

The design borrows the separation between operator commands, data preparation
and destination writes from migrations-tooling. It does not import through its
SQLite IntermediateDB or depend on its four gems. Keep one plugin until code
has independent consumers or a separate deployment lifecycle.

| Change | Start here |
| --- | --- |
| Command registration and Ruby flags | `disco/register.rb`, `disco/command.rb`, `lib/discourse_merge/cli.rb` |
| Operator sequencing and filesystem/container ownership | `docker/merge-env`, `spec/docker/` |
| Workbook and CSV | `workbook.rb`, `template_exporter.rb`, `mapping_actions.rb` |
| Read-only site evidence and reviewed plan | `inventory.rb`, `content_inventory.rb`, `planner.rb`, `audience.rb`, `content_policy.rb` |
| Mutation, protection, and verification | `runner.rb`, `merger.rb`, `verifier.rb` |
| Upload metadata, transfer and review | `media.rb`, `prepared_uploads.rb`, `native_upload_store.rb`, `media_review.rb` |
| Redirects, reports, and restore handoff | `redirect_review.rb`, `redirect_transfer.rb`, `customer_report.rb`, `docker/resolve.py` |

Ruby owns merge decisions and its evidence. Python owns host lifecycle; its
`continue` command calls the same primitives as the individual host commands.
A review boundary is not a missing automation step: workbook decisions, S3
writes, access expansions and exact plan bytes retain distinct approvals. A
verified handoff can be retried; apply cannot be retried after mutation starts
without recovery. Keep automatic cleanup and production cutover out of apply.

The next candidate for code reduction is the workbook/CSV-to-planner boundary.
First establish matching decisions across both formats with regression fixtures;
then remove duplicated interpretation, not validation. Judge changes by
observable outputs and operator steps as well as runtime lines. Do not infer
runtime or memory improvements from file layout.

## Verification

Run host workflow tests with `python3 spec/docker/merge_env_test.py` from this
plugin directory. With this plugin installed in the Discourse test checkout:

```sh
RAILS_ENV=test LOAD_PLUGINS=1 BUNDLE_WITH=generic_import \
  bin/rspec plugins/discourse-merge/spec/merger plugins/discourse-merge/spec/integration
```

The synthetic rehearsal is separate. See `bin/review-fixture` and
`spec/fixtures/`; it must not use production backups, mounted Docker sockets,
or an existing database volume.

### December 2, 2026 baseline

Core `ef5f42fd15699651f7328057952f21ce6d2b7dc1`: 238 Ruby merger/request
examples and 25 host workflow tests passed. Starting from the workspace with
its development caches populated, the isolated fixture ran as follows:

```sh
./discourse-merge/bin/review-fixture discourse-merge-plugin-dev-dev:latest ./discourse
```

The fixture used a generated 17-sheet workbook for planning and apply. An
injected topic-copy failure occurred after a new account had committed. The
runner blocked an immediate retry; the fixture restored PostgreSQL, Redis,
uploads and project files. The original plan was rejected after logical
restore changed the database identity. A fresh reviewed plan applied and
passed 75 checks, including on a separate verify invocation. The fixture also
checked avatar responses, reports, and native SQL-only backup/restore with
loopback-hosted media and a checksummed redirect handoff.

The fixture uses logical recovery, not the host's physical Docker snapshot
swap. Host `continue` and the physical snapshot workflow are covered by tests
with mocked Docker calls. This is not evidence of live S3 writes, a native
full backup with uploads, or arbitrary cross-version compatibility.

### Cross-revision rehearsal (December 24, 2026)

Both upstream revisions below identify as `2026.12.0-latest`, but their
migration histories differ. A release label alone is not an upgrade test.

| Fixture build | Latest migration | Applied migrations |
| --- | --- | ---: |
| `cfe89bfc830571cfa1cc4ecb434522dfe2325b6e` | `20261215055845` | 2,702 |
| `bc05ab50d656fb6c60d3eb73c9f21a4d66e2cce8` | `20261216225114` | 2,706 |

To repeat this matrix on isolated infrastructure:

1. On each build, seed separate source and destination sites using the
   `member_review.rb` fixture stages. Save the source reply IDs. Take a native
   full backup including uploads of each site. Keep the four archives separate.
2. On the newer build, restore old source + new destination. Repeat in a
   separate environment with new source + old destination. Use native restore,
   keep the sites' upload trees separate and compare ordered `schema_migrations`
   after restore. Both older copies applied four migrations.
3. As negative controls, connect setup-only preflight to a separate, unmigrated
   database copy from the older build in each role. Both checks blocked before
   planning and identified the affected role. Do not edit migration history.
4. Follow the mapping and report assertions in `spec/fixtures/project.sh` on
   the migrated pairs. Review each plan, snapshot, apply and run `verify`.
   Each direction passed 86 checks twice and produced the expected four
   account outcomes on two report runs.
5. Export each merged site as a native full backup. Restore to a fresh database
   with an empty uploads directory on the newer build. Run the fixture's
   `verify` stage and compare original upload checksums with the pre-export
   originals. Both restores passed; all seven originals matched in each.

This manual rehearsal used the plugin CLI, isolated databases and locally
adapted fixture paths, not the stock launcher. It does not certify different
release lines, downgrades, physical recovery or other plugin combinations.

### GitHub CI

The `CI` workflow runs on pull requests and pushes to `main`. It checks host
workflow behavior and Ruby lint, then runs the Rails merger and redirect request
specs on the pinned Discourse revision. The core pin is also used by the
manual `Synthetic merge rehearsal` workflow; update both together and validate
the fixture before advancing them. The manual run uses generated data and does
not require site backups, S3 credentials, or a production environment. It tests
logical recovery, not the physical Docker snapshot swap.

Workflows request read-only repository contents and do not persist checkout
credentials. Verify green checks before making them required. Nightly runs
against moving core and scheduled-failure issue reporting are intentionally
not enabled yet.
