# Guided merge rehearsal

Use an interactive terminal in the plugin checkout on a separate rehearsal host. Run `bin/merge` for the menu, or start at a specific action:

```text
bin/merge [--root PATH] new|list|status|continue|import|preview|report|export|reset|recover|cleanup
```

Keep the same private run root throughout. Use `list` to find projects. Choose one from the menu or pass its exact display name, for example `bin/merge status --project 'Spring rehearsal'`. For an older unnamed run, select its run ID instead. `status` reads local evidence, not live Docker health or permission to proceed.

## From backups to handoff

1. **Create.** Choose `new` for two full local backups with uploads (`copy`, default launcher `/var/discourse`). If the destination's files are already in hosted storage, use its `.sql.gz` for a [rehearsal without storage access](#rehearse-a-hosted-destination). Name the project. Confirm which site contributes content (source) and which keeps its identity (destination). Supply the source URL and full core and plugin commit pins, including discourse-merge, or use a trusted private profile (see [Inspection](INSPECTION.md)) for this exact backup pair plus the independently confirmed target core commit.
2. **Review mappings.** Check `mappings.xlsx`, especially account matches, categories, groups and private messages. Use `import` to install a reviewed workbook returned separately.
3. **Plan.** Choose `continue`. It generates the plan and preview, then **stops before apply**. Resolve blockers and replan after changes. If `docker/merge-env` created the plan, run guided `preview` before proceeding, even if `preview.md` already exists.
4. **Approve or stop.** On the next `continue`, review the preview for this project, attempt and exact plan. Check omissions, redirects and changes to who can see restricted content. Only if satisfied, type the project-specific confirmation shown. Access expansions require separate confirmation. Never automate either approval.
5. **Check the result.** After verification, inspect the report, account outcomes, backup and redirect handoff. Use `report` or `export` to finish an interrupted verified handoff without reapplying. Restore the backup separately before relying on it.

For [advanced setup](MERGE-DOCKER.md), use the machine CLI (`docker/merge-env`). Hosted upload writes belong **only** in that CLI, after separate approval of the exact storage target. Workbook and plan approval do not authorize S3 writes.

If mutation started but verification did not finish, inspect the evidence and explicitly `recover` before retrying. Use `reset` after export to repeat from the prepared baseline, not to bypass recovery. Review the fresh attempt and plan again. Use `cleanup` only after saving the handoff and checking which resources will be removed.

## Rehearse a hosted destination

You do not need an S3 account to rehearse merging a self-hosted source into a hosted destination. Use a full source archive and the destination's `.sql.gz`, then choose **Already in hosted storage**.

- Incoming files are checked and copied into the local rehearsal. S3 uploads are turned off.
- Destination files stay at their existing URLs. The tool does not check them, but browsers viewing the restored site can load them.
- When both sites have the same file, the merge reuses the destination's copy after matching the recorded hash and size.
- This tests accounts, content, permissions, redirects and incoming files. It does **not** test hosted uploads or storage permissions.

**Do not launch from this export.** For the real migration, start a new run and [prepare hosted uploads](MERGE-DOCKER.md#3-prepare-hosted-uploads).

## Hands-on acceptance — pending

Run later on a separate disposable rehearsal host with synthetic backups only. Keep hosted writes disabled.

- [ ] Start `new` with explicit pins. Try a second project with a private profile: reject a mismatched target, then use the correct one. Check source and destination roles.
- [ ] Reopen the menu. Compare `list` and `status` with exact-name selection under the same `--root`. Try a partial name and select an older unnamed run by ID.
- [ ] Import a workbook with a known access expansion. Run `continue` once and check that planning stopped without apply. On subsequent prompts try a wrong project confirmation and decline access separately. Verify neither applies.
- [ ] Create a plan with the machine CLI. Check that guided approval requires guided `preview`. Change a mapping and check that the stale plan cannot be approved.
- [ ] Review a fresh plan, confirm both prompts and check verification, `report` and `export`. Restore separately; check matched accounts, restricted access, attachments and an old link.
- [ ] Save the handoff, then `reset`. Check the attempt changed and old approval cannot carry over. On a disposable failed-apply fixture, check `continue` blocks retry until explicit `recover`.
- [ ] Cancel `cleanup` and check the project remains. Confirm cleanup for just the disposable project and check the other project is untouched.
