# Run a Discourse merge

Choose one setup path below. Both produce a private project with `merge.yml` and an editable `mappings.xlsx`. Keep backups, credentials and project files outside the checkout. [Merge outcomes and upload modes](../README.md)

## Which command should I use?

| Current state | Next step on the Docker host |
| --- | --- |
| No run yet | Start with `setup` below. If you lost your run ID, check `docker/merge-env list` first. |
| Interrupted setup | `resume RUN_ID` **continues** setup and may restore data. It is not a read-only status check. |
| Workbook ready | Review the workbook and [prepare hosted uploads if needed](#3-prepare-hosted-uploads). Use `continue RUN_ID` to generate a preview. |
| Preview ready | Read `preview.md`. Run the **entire printed approval command**, including `--attempt` when shown. Never reuse an earlier command, even when the plan hash matches. |
| Apply verified, export incomplete | Use `continue RUN_ID` to finish reporting and export without applying again. |
| Apply failed after writes began | Preserve evidence and follow the printed `recover` instructions, not `reset`. |
| Export complete, same backups but different mappings | [Reset a repeatable run](#7-try-another-workbook-from-the-same-backups) only after securing the handoff. New backups require a new run. |

## 1. Set up the merge environment

**Before changing anything**, [inspect the backups or check a run](INSPECTION.md). Use `docker/merge-env status RUN_ID` for a read-only check; `resume` can restart provisioning and restores. For a reviewed pair of full local archives, `--profile` with `--target` replaces manual build pins and the source URL.

**Prerequisites.** Run as root on a Linux host with Python 3.9+, Git, GNU coreutils, a local Docker daemon and the standard all-in-one launcher (default `/var/discourse`). Have both native backups on the host and space for the image, restored databases, prepared source, media, recovery snapshot and export. Pin a fetchable Discourse core commit that provides `script/disco` and plugin Gemfile activation, and supports both backups’ migrations and plugins. The merger and its workbook dependency are installed with the plugin, not patched into core. [Discourse Docker installation](https://github.com/discourse/discourse_docker)

From the **plugin checkout root on the Docker host**, set `CORE_COMMIT` and `MERGE_COMMIT` to the full, 40-character lowercase hexadecimal commits for Discourse core and this plugin respectively. The example uses the upstream repository. If testing a fork, change the repository URL to the fork containing the pinned commit. Keep the native backup filenames and version suffixes intact.

Setup requires exactly one pin for `https://HOST/OWNER/discourse-merge[.git]@FULL_COMMIT` (the `.git` suffix is optional). The repository basename must be `discourse-merge` so the launcher installs it at `plugins/discourse-merge`. The launcher fetches the repository over HTTPS and checks out the supplied commit; the local host checkout is not mounted or copied into the image. Use repositories the launcher can fetch. Pin any other required plugins with additional `--plugin` arguments, each with a distinct install directory.

```bash
MERGE_ENV=docker/merge-env
MERGE_PLUGIN="https://github.com/discourse/discourse-merge.git@$MERGE_COMMIT"
"$MERGE_ENV" setup --revision "$CORE_COMMIT" --plugin "$MERGE_PLUGIN" \
  --source /backups/source-v20260101000000.tar.gz --source-url https://old.example.test \
  --destination /backups/destination-v20260201000000.tar.gz
```

- **Local uploads** use the default `copy` mode. Use `.tar.gz` backups that include uploads. Setup warns for each `.sql.gz` in copy mode because SQL alone contains no media files. Continue in copy mode only if those sites need no local files. Otherwise stop before confirmation and repeat setup with the correct backups or upload mode.
- **Preupload both self-hosted sites to Discourse hosting.** Pass both original archives directly. From the checkout root, substitute your backup paths and original source URL.

  ```bash
  "$MERGE_ENV" setup --mode preuploaded --settings /private/uploads_importer.yml \
    --revision "$CORE_COMMIT" --plugin "$MERGE_PLUGIN" \
    --source /backups/source-v20260101000000.tar.gz --source-url https://old.example.test \
    --destination /backups/destination-v20260201000000.tar.gz
  ```

  Setup keeps both backups intact. Each full archive must contain `dump.sql.gz` and one `uploads/<site>/original/` tree. Setup stages each site's SQL dump separately and mounts its originals and available thumbnails read-only at `/mnt/source-uploads` or `/mnt/destination-uploads`. Hosted uploads happen after workbook review.
- **Mix full and SQL-only backups in preuploaded mode.** For example, with a full source and SQL-only destination, use the same command with `--destination /backups/destination-v20260201000000.sql.gz`. Either side can take a SQL-only backup. If that side supplies local files, add `--source-media /path/to/uploads` or `--destination-media /path/to/uploads` as appropriate. Each directory contains `original/`.
- **Preserve remote uploads** with `--mode preserve_remote` and SQL-only backups. For a full archive, first stage `dump.sql.gz` with the original backup basename and the `.sql.gz` extension.

Save the printed run ID. Setup restores and migrates both forums on the selected build. Discourse’s native restore checks backup compatibility; it does not select a newer build or discover missing third-party plugins for you. Setup shows the backup schema hints when present, site titles and topic counts, and asks for the destination URL for rewritten links and the namespace for imported IDs. The local review container keeps its loopback address.

For preuploads, give setup the **host** path to your private uploader YAML using `--settings` or enter it at the prompt. Supply uploader YAML with `site_settings` and, if needed, `preupload_read_prefixes`. Confirm the storage values independently with hosting. Setup copies the file into the container, resolves the bucket, folder and optional multisite tenant, and displays the read and write locations, region, CDN and access policy. The host invokes the following as `discourse` from `/var/www/discourse` in the destination container:

```bash
bundle exec ruby plugins/discourse-merge/docker/upload-target.rb /shared/private/hosted-review-uploads.yml
```

The helper activates the plugin runtime and prints the resolved metadata as JSON on its last stdout line. It does not write hosted objects. Review each site's action:

| Media available | What to confirm |
|---|---|
| Incoming local files, existing public hosted destination | Supply the destination read prefix in the uploader YAML. Answer yes to retaining that prefix. Setup stages incoming files and checks the retained destination inventory. |
| Local destination files, incoming files already hosted | Prepare the destination. Confirm where the incoming objects are available: at the write target or at a configured source read prefix. A SQL dump alone supplies no file bytes. Keeping arbitrary source URLs in place is unsupported in this mode. |
| Local files for both | Prepare both sites. Setup mounts each archive's upload tree separately. |

Answer the site confirmation after reviewing the choices. Setup saves the complete configuration and exports a fresh workbook with all categories available for review. A resumed run preserves confirmed decisions. If you explicitly provide your own `project/merge.yml` before confirmation, setup uses that file; follow the manual settings instructions below.

Copy the command block under the action you want to take. Each block includes the executable, run root and run ID, so it also works in a new shell. Setup prints a **resume** command. If you lose it, run `docker/merge-env list` from the checkout and use the listed ID with `resume RUN_ID`. For a custom run root, include `--root PATH` before each action.

<details>
<summary id="bring-your-own-environment">Bring your own environment</summary>

Restore and migrate both backups on the same build and plugins. Make the prepared source database readable from the destination application. Point Rails at the restored destination database and isolated Redis. Stage the media for your chosen mode, install the plugin at `plugins/discourse-merge`, and enable the core `generic_import` bundle group (used for SQLite upload receipts).

Keep PostgreSQL and Redis ready, disable email, and stop supervised Unicorn or Pitchfork and Sidekiq. The application user must see `down:` from `sv status` for each configured web and worker service under `/etc/service`. Grant traversal on the supervise directory, read access to `status` and write access to the `ok` FIFO. Keep service control with root.

In the **destination Discourse checkout as the application user**, install the bundle with `BUNDLE_WITH=generic_import bin/bundle install`. Choose a writable private project path and run:

```bash
# Confirm that this checkout can load the CLI and workbook dependency before setup.
RAILS_ENV=production DISCOURSE_DISABLE_EMAILS=yes BUNDLE_WITH=generic_import script/disco merge --help

PROJECT=/absolute/path/to/private/merge-project
merge_cli() {
  RAILS_ENV=production DISCOURSE_DISABLE_EMAILS=yes BUNDLE_WITH=generic_import \
    script/disco merge "$@" --directory "$PROJECT"
}
merge_cli init
merge_cli export-workbook
```

Choose `docker` for the all-in-one socket defaults or `custom` for your own database connections. During `init`, enter the original source URL, the destination URL for rewritten links, and the short label for imported IDs (the namespace). When reusing a reviewed workbook, match its source and destination origins (including scheme and port), database names, and namespace. Match an omitted namespace by accepting the automated setup default without typing a label. Confirm the site identities. Open `$PROJECT/mappings.xlsx`.

Continue with step 2. In the steps below, custom environments use the `merge_cli` function defined above.

</details>

## 2. Review and import the workbook

Share the generated `mappings.xlsx` privately. It contains topic titles and group names. Ask the reviewer to open **Start Here**, edit the yellow cells and keep the generated IDs. To route **Questions** to **Product Support**, for example, select **Use existing category** on **Category Mapping** and pick **Product Support** under **Discussions go to**. Use **Topic Exceptions** for individual discussions. Review group memberships and staff roles as well.

Download and return the workbook through your usual private transfer channel. Save the customer's reply to a separate file on the host. Run the printed **import-workbook** command with that file's path. The command checks forum identity, inventory and decisions before installing the workbook under the application account. A failed import leaves the current workbook available. A root trailing slash on either forum URL is accepted. A returned workbook supplies decisions for this run. Each new project creates its own media receipts and approvals.

For example, from the checkout on the Docker host, use the run ID printed by setup and the actual returned filename.

```bash
docker/merge-env import-workbook merge-0123456789abcdef /private/returned.xlsx
```

For a custom environment run `merge_cli import-workbook < /private/returned.xlsx` as the application user. If you edited the generated workbook directly, use `merge_cli validate-workbook` in a custom environment. Docker users can continue with the next printed command, which validates the workbook.

## 3. Prepare hosted uploads

For **preuploaded** mode, run the printed `continue --prepare-hosted-uploads` command after reviewing the S3 target. It reads the private settings file you gave setup and generates a preview only after successful preparation. The individual `prepare-uploads` command is available if you want to stage objects separately. For **copy** or **preserve_remote**, use `continue` without the flag.

Preparation compares the storage settings with the reviewed target before hosted writes. It checks existing objects and access policy, transfers verified originals, and prepares missing thumbnails where possible. An absent optimized image is a separate finding from a missing original. Verified transfers have receipts that preparation checks on a retry.

If originals need a decision, open the private `media-review.xlsx` at the printed host path. Each row names an upload, its recorded use, the issue and the digest of available bytes. Available previews and video checks help the reviewer identify a poster independently of the video.

- **Recover a file.** Place a verified replacement in the project's `media-replacements/source/` or `media-replacements/destination/` directory, readable by the application account. Rerun preparation. The tool checks the recorded size and digest when matching replacements.
- **Confirm reviewed bytes.** Mark eligible same-size originals **Confirmed** after checking their previews and post links. Give every row for an upload the same decision. Upload collisions across forums require investigation.
- **Report a missing attachment.** Choose **Omit** for a reviewed public source attachment with supported post uses. The merge records the affected uses and removes the unavailable poster or marks the attachment unavailable. Keep other unresolved cases **Pending**.

Import the saved workbook with the printed **import-media-review** command and rerun preparation. Both commands use the current run. For an individual discrepancy, the diagnostic `inspect-uploads --side source --id ID` reports the table, file path, size and hashes. The single-original command `approve-original --side source --id ID --sha256 HASH` confirms the exact reviewed bytes and storage target.

For individual inspection in a Docker run, substitute the run and upload IDs in this example. The container's source files are under `/mnt/source-uploads/` at the reported relative key.

```bash
docker exec -it -u discourse -w /var/www/discourse merge-0123456789abcdef \
  script/disco merge inspect-uploads \
  --directory /shared/merge-project --side source --id 3594
```

<details>
<summary>Hosted uploads in a custom environment</summary>

Set `preupload_locations.write`, side-specific `preupload_locations.read_prefixes` and the corresponding local upload roots in `merge.yml`. Set `preserve_destination_uploads: true` when retaining existing public destination files. With multisite enabled the resolver appends `uploads/<multisite_db_name>` to the bucket and folder. Grant the application user read access to the private settings path inside its environment.

Run `merge_cli prepare-uploads --settings /private/uploads_importer.yml`. For returned media decisions use `merge_cli import-media-review < /private/returned-media.xlsx`, then repeat preparation. Run the individual diagnostic commands above through `merge_cli`.

</details>

### Where storage keys are kept

The file you pass with `--settings` stays where it is on the host. The run records its path, not its contents. Setup and each upload preparation copy it into the container, then remove that copy, even if the step fails. **Keep the host file in place until preparation succeeds**, then delete it if you no longer need it.

If a step is killed before it can remove the copy, the tool removes it before taking the recovery snapshot. This also applies to a file you placed in the container yourself, so stage it again if you later rerun preparation.

Older versions copied the file into recovery snapshots, where it survived cleanup. **Update the tool, then run `cleanup` again on those runs**, including runs already marked as cleaned. The preview lists any copies it found; confirm with `--yes` to remove them. If a snapshot was backed up or shared, revoke its keys as well.

## 4. Review the plan and take a recovery snapshot

Run **continue** (or the individual **plan** command) and open the printed `preview.md`. Review routing, account and group access changes, prepared and retained media, unavailable attachments, and existing broken references in posts and edit history. The frozen plan identifies the affected records. If you change an input, generate and review a new plan.

Read **Old-host redirect review** in the preview. Check generated permalink counts, destination collisions and the existing normalization rules. The merger appends its reviewed namespace rules to the destination setting. For an unresolved collision, enter one of the listed choices in the project's `merge.yml` under `redirect_decisions`. To send an old landing page to a specific new public section, set exact paths under `redirect_landings`. For example, the following maps the old homepage to the destination category list.

```yaml
redirect_landings:
  "/": "/categories"
```

Rerun **plan** and review the new digest after each change. Leave unselected landings, unrecognized plugin routes, filters and feeds for the old-host operator to disposition.

Keep the prepared source frozen. For a new `copy` or `preserve_remote` run, **setup** takes one cold checkpoint after source and workbook preparation. The host temporarily stops PostgreSQL and Redis while copying the destination's `/shared` storage. This includes both the destination database and the prepared incoming database used by the merger. The operator project and exports are not part of the checkpoint. The approved **continue** command binds the reviewed plan to that checkpoint and the current attempt. If stepping through manually, run `snapshot RUN_ID --attempt ATTEMPT_ID --plan-sha256 REVIEWED_HASH` before `apply` with the same arguments. Use the exact attempt ID printed with the preview even if the plan hash happens to be the same as a previous attempt.

Existing runs created before repeat-run support, and `preuploaded` runs, keep the plan-specific cold snapshot workflow; for those runs omit `--attempt`. Web and workers stay stopped in both cases.

For custom environments, run `merge_cli plan`, review the preview, and take a cold recovery snapshot of the destination database, Redis, local uploads and project files before applying.

## 5. Apply and verify

Run the **continue** command printed after planning, or **apply** if stepping through manually after a snapshot. If the preview shows access expansions, explicitly approve those changes before using the printed approval flag. Apply checks the frozen plan and source again before changing the restored destination. Wait for **Apply verified** and the verification check count.

If apply fails after mutation begins, keep the run evidence. Inspect the failure, then use the printed **recover** command for the reviewed snapshot. Recovery keeps the failed storage and logs at the reported path. For repeatable runs it restores the prepared checkpoint, preserves the workbook, and gives the next attempt a new ID. The legacy recovery restores the pre-apply project too. If interrupted, repeat the same recovery command. After a correction, return to step 4 and review a fresh preview.

For custom environments, use the apply command printed by planning. Restore all four baseline components after a failed mutation. A logical database restore can change the database identity even when the content is identical. Generate and review a new plan after restoring; never reuse the old hash or delete the failed run marker to force a retry.

## 6. Export and hand off the backup

The approved **continue** command reports and exports automatically after verified apply. If stepping through manually, run **report** then **export** on the host. Export runs the native Discourse backup for the verified plan, publishes the file in the run's private `exports/` directory and prints its absolute host path and SHA-256. The adjacent private `exports/redirects-<run>/` directory contains the verified manifest, forwarding maps, instructions and a local lookup tool. The printed handoff checksum covers both the routing files and the exact backup. Repeating export checks those files. Older verified projects retain their original topic map and can still export their backup. The customer report and account outcomes CSV are in the project directory.

From a new host shell, the equivalent export command from the checkout uses the run ID printed by setup.

```bash
docker/merge-env export merge-0123456789abcdef
```

Preuploaded mode produces a SQL-only backup. Copy mode produces a full backup. Preserve-remote mode uses SQL-only when the destination has no local uploads. Restore-test the backup on an isolated site. For retained destination media, open a sample attachment from each of the incoming and retained prefixes. Record the results in the verified run's `restore-review.md` before cutover.

<details>
<summary>Export from a custom environment</summary>

Run `merge_cli report` and use the exact native backup command printed by apply or verify. For a preuploaded project, run the following from the destination checkout as the application user.

```bash
RAILS_ENV=production DISCOURSE_BACKUP_LOCATION=local bundle exec ruby script/discourse backup --sql-only
```

Use the exact path in **Output file is in** to copy the backup to your private handoff directory. Run `sha256sum` on both files and check that the checksums match. From the checkout with read access to the verified project, build the routing directory beside that copy. Supply the actual backup filename produced for this run.

```bash
docker/merge-env redirect-handoff \
  --project "$PROJECT" --backup /private/handoff/merged-v20260201000000.sql.gz
```

</details>

Hand the backup and adjacent routing directory to the old-domain operator through a private channel. Configure the old host’s CNAME, TLS and path-preserving rule for reviewed ordinary links. Give the exported resolver or equivalent service rules priority for short post links, name-only tag links, user and group case variants, last-post links and exact exceptions. Test each route family against the restored backup with a staging origin override. At cutover, use the final verified run's files and the reviewed production destination origin. Keep control of the old domain, TLS and retained media origins. See [old-domain deployment guidance](REDIRECTS.md) and follow the sample smoke tests in the exported routing directory’s `README.md`.

## 7. Try another workbook from the same backups

For a new `copy` or `preserve_remote` run, edit the same `project/mappings.xlsx` in place. Once the current attempt has a complete verified export, run:

```bash
docker/merge-env reset RUN_ID --yes
# If editing a separate copy, import it now with import-workbook RUN_ID /path/to/returned.xlsx.
docker/merge-env continue RUN_ID
# Review the fresh preview, then run the whole approval command it printed.
```

Replace `RUN_ID` with your own ID and include `--root PATH` before the subcommand if you used a custom root. If apply verified but the handoff failed, rerun `continue RUN_ID` or `export RUN_ID` first; these do not reapply. If apply failed after mutation, use the printed `recover` command instead of `reset`.

Reset stops and starts the **same** destination container. It restores PostgreSQL, Redis and local media together from the cold checkpoint; it does not rebuild the image, restore either input backup, or start/stop the original source container. Previous outputs remain under `exports/`, verified/failed run evidence under `project/runs/`, and displaced destination storage, preview, reports and export receipt under `attempts/ATTEMPT_ID/`. Allow disk space for retained storage. The workbook stays under `project/` and the next apply needs a new preview and explicit approval. A reset interrupted after either directory move resumes with the same `reset RUN_ID --yes`; planning, apply and other mutating host commands are blocked until it completes. Do not run raw engine commands or start containers manually while a host reset is in progress.

Repeat-run reset is not supported for `preuploaded` mode: local reset does not roll back S3. Use a new run for different backup inputs; transferring mapping decisions to fresh backups is not part of repeat-run reset.

## 8. Retire a Docker run

After securing the handoff, run the **cleanup** command printed by export. To retire an unfinished rehearsal, use `docker/merge-env cleanup RUN_ID` from the checkout. Check the resources and paths in the preview, then copy the confirmation command. Successful cleanup prints **Cleaned**, the run ID and the retained paths. Keep exports and recovery snapshots outside `runtime/`. The workbook, project, reports and run logs survive cleanup. Storage settings found in [older recovery snapshots](#where-storage-keys-are-kept) do not.
