# Discourse Merge

**For human operators:** on a prepared rehearsal host, run `bin/merge` in a terminal. The [guided workflow](docs/GUIDED.md) lets you select a project by name, review a preview and confirm decisions without copying internal IDs or hashes. It needs both the repeat-run and inspection features. Use `docker/merge-env` for automation and advanced setup.

The **source** contributes incoming members and discussions. The **destination** keeps its settings, appearance and existing community. The merger works on restored backups. Posts made after those snapshots will be missing from the rehearsal. For cutover, freeze writes on both live sites and repeat the reviewed workflow with final backups and the intended destination URL.

For a managed rehearsal, start with the [host CLI](docs/MERGE-DOCKER.md). The [architecture and version policy](docs/ARCHITECTURE.md) explains where the plugin runs. An optional [operator skill](skills/discourse-merge/SKILL.md) documents the same CLI workflow.

## Install and run

Run `docker/merge-env` from a checkout of this repository on a **dedicated rehearsal host**. The CLI builds a Discourse image with the merger plugin, restores both backups separately, and runs the merge inside the destination copy. You do **not** install the plugin on either live forum or create a running `app` site first. No AI assistant or admin UI is required.

```mermaid
flowchart TD
    S[Source backup] --> P[Restore both on one build]
    D[Destination backup] --> P
    P --> W[Review workbook]
    W --> V[Preview changes]
    V -->|Revise| W
    V -->|Approve exact plan| M[Apply and verify]
    M --> B[Export backup and reports]
    B --> R[Restore-test separately]
```

### 1. Prepare the host and backups

Use a Linux host with root access, local Docker, the [Discourse Docker launcher](https://github.com/discourse/discourse_docker) in `/var/discourse`, Git, Python 3.9+ and GNU coreutils. Allow space for both restores, uploads, recovery copies and exports. Keep all private files outside the checkout. If you cannot run Docker on your managed host, use a separate server or ask your provider for help.

- **Check versions.** Choose a pinned core build that can upgrade **both** backups, with all required plugins. The older site can be either one. Confirm the final host can restore the result; do not downgrade a backup.
- **Check media.** The example below uses two full `.tar.gz` archives with local uploads. For SQL-only backups, remote files or S3, [choose the upload mode](#where-will-uploads-live) and follow the [setup variants](docs/MERGE-DOCKER.md#1-set-up-the-merge-environment) instead.
- **Already prepared both sites?** Skip host setup and [run the plugin directly](docs/MERGE-DOCKER.md#bring-your-own-environment).

### 2. Start a rehearsal

On the rehearsal host, clone the tool once. Run all host commands from this checkout, not from inside a Discourse container.

```bash
git clone https://github.com/discourse/discourse-merge.git
cd discourse-merge
docker/merge-env --help
```

Check for an existing project with `docker/merge-env list`. If listed in help, use `docker/merge-env status RUN_ID` to check progress without resuming, or `docker/merge-env inspect --source "$SOURCE" --destination "$DESTINATION"` to check the host and backup hints before setup. See the [operator runbook](docs/MERGE-DOCKER.md#1-set-up-the-merge-environment) for available build options.

Set `CORE_COMMIT` to the full 40-character Discourse commit. Use a reviewed, published checkout: the launcher fetches the merger commit from GitHub, **not** your working tree. Replace the paths and source URL below, keeping the original backup filenames. Add `--plugin` pins for other required plugins. Private messages and tags are included unless you pass `--exclude-pms` or `--exclude-tags`.

```bash
docker/merge-env setup \
  --revision "${CORE_COMMIT:?Set CORE_COMMIT to a compatible Discourse commit}" \
  --plugin "https://github.com/discourse/discourse-merge.git@$(git rev-parse HEAD)" \
  --source /backups/source-v20260101000000.tar.gz \
  --source-url https://old.example.test \
  --destination /backups/destination-v20260201000000.tar.gz
```

Confirm the site titles and topic counts before proceeding. Enter the intended destination URL for rewritten links. Keep the printed run ID. By default, its private files live in `/var/discourse/merge-runs/RUN_ID/`. Setup stops for review; it does not apply the merge.

### 3. Review, approve and restore-test

1. Review the private `mappings.xlsx` or [import a returned workbook](docs/MERGE-DOCKER.md#2-review-and-import-the-workbook). Check excluded topics, account matches, staff roles and group access.
2. For the local example, run `docker/merge-env continue RUN_ID` with your run ID to generate `preview.md`. Review redirects, skipped content, attachments and access changes. If anything changes, generate a new preview.
3. Only after approval, use the **complete command printed with that preview**, including the plan hash and any attempt ID. Approve additional access explicitly. The manager checks the recovery baseline, applies the plan, verifies the result and exports the handoff.
4. Find the backup and redirect files in `exports/` and the customer report and account outcomes in `project/` under the run directory. Restore the exported backup on a separate compatible site. Test both communities’ content, permissions, media and old links before cutover. Keep the backup, reports and [redirect handoff](docs/REDIRECTS.md) together and private.

**Interrupted?** Use `docker/merge-env list` to locate the run. `resume` can continue setup, not just show status. If apply failed after writes began, preserve the evidence and follow the [recovery instructions](docs/MERGE-DOCKER.md#5-apply-and-verify) rather than retrying. If verification succeeded but export failed, `continue` finishes the handoff without reapplying. When the CLI offers a reset after export, use it only for a new mapping attempt on the same backups.

## What happens to the content?

| Incoming data | What happens | What to review |
| --- | --- | --- |
| Members, profiles and avatars | The source primary email identifies a matching destination account. That account keeps its credentials, profile and roles. Other members get new accounts, with a suffix if a username is taken. A matched member using a default avatar can inherit the source’s public avatar. | Check account matches, renamed users and whether new accounts should keep source staff roles. |
| Categories, topics and posts | Category rules create, reuse or exclude categories and route discussions. Replies, authors, revisions and likes follow the retained topics. Topics with similar titles stay separate. | Check category paths, exclusions and individual topic exceptions in the workbook. |
| Groups, private messages and restricted content | Custom groups can be copied or combined. Included private messages keep their mapped participants. Restricted categories carry access rules for the mapped groups. | Combining memberships can give people new access. Review those changes explicitly. Private messages are included by default. |
| Tags and activity | Tags and topic associations can be imported. For matched members the merger combines visit history, accounts for overlapping days and updates activity summaries. | Decide whether to import tags. Check a matched member’s Summary on the restored site. |
| Attachments and thumbnails | Upload references follow the mapped posts and files. The upload mode determines where the bytes are served. | Test an incoming image and thumbnail, a retained download and access to private media. |
| Profile fields, translations, emoji and published pages | Compatible fields and translations are carried over. A custom emoji name collision keeps the destination artwork. Published pages can keep available paths. | Review skipped values and path conflicts in the plan. |
| Links and plugin data | Supported links are rewritten for the destination. The merger installs reviewed, namespaced Discourse permalinks and exports forwarding rules for bookmarks on the old host. Features with explicit support, such as solved answers and polls, follow their discussions. | Review skipped paths, collisions and section landings in the preview. The old-domain operator activates forwarding after testing. Read the preview for omitted content. Preflight stops on known unsupported active data that needs an adapter. |

## Where will uploads live?

| Mode | When files move | What must remain available |
| --- | --- | --- |
| `copy` | Apply copies incoming local files into destination storage. | Supply the source originals and writable local destination storage. Export a full backup for restore. |
| `preserve_remote` | The merger keeps remote references and leaves the files on their existing hosts. | Keep those origins serving the files. Planning checks references and metadata. Test actual downloads on restore. |
| `preuploaded` | A preparation step verifies hosted files and writes missing objects to S3 before planning. It can stage both sites’ files or stage incoming files while retaining the destination’s current prefix. | The SQL-only export depends on the configured media locations, CDN and access policy. Test both incoming and retained files. |

## Further reading

- [Operator runbook](docs/MERGE-DOCKER.md) — media preparation, workbook decisions, recovery, export and cleanup.
- [Old-domain forwarding](docs/REDIRECTS.md) — deploy and test redirects after restore.
- [Maintainer guide](docs/MAINTAINERS.md) — code ownership, automated tests and synthetic rehearsals.
