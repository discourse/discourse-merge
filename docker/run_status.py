"""Read-only host workflow hints, not authorization or live Docker checks."""
import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path


STEPS = ("bootstrap", "stage-source-archive", "stage-destination-archive", "restore-source",
         "restore-destination", "prepare-source", "confirm-sites", "workbook", "prepared-baseline")
ARTIFACTS = ("mappings.xlsx", "media-review.json", "media-review.xlsx", "preflight.json",
             "plan.json", "preview.md", "customer-report.md", "account-outcomes.csv")


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def regular(parent, name):
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected regular file")
    return True


def reader(parent, name):
    if not regular(parent, name):
        raise ValueError("Missing run file")
    return os.fdopen(os.open(name, os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent), "rb")


def document(parent, name):
    with reader(parent, name) as stream:
        raw = stream.read()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Expected object")
    return data, hashlib.sha256(raw).hexdigest()


def read_status(root: Path, run_id: str):
    try:
        root = root.absolute()
        if root.resolve(strict=True) != root or not re.fullmatch("merge-[a-f0-9]{16}", run_id):
            raise ValueError
        with directory(root) as base:
            info = os.fstat(base)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError
            with directory(run_id, base) as run, reader(run, ".lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                state, _ = document(run, "state.json")
                attempt = state.get("attempt")
                if "attempt" in state and not re.fullmatch("[0-9a-f]{16}", attempt):
                    raise ValueError
                return dict(run_id=run_id, attempt=attempt, **_status(run, state, attempt))
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("Invalid, busy or unavailable run") from None


def _status(run, state, attempt):
    artifacts = []

    def result(stage, blocker=None, action=None, approvals=(), role=None):
        return dict(stage=stage, blockers=[blocker] if blocker else [], role=role,
                    actions=[action] if action else [], approvals=list(approvals), artifacts=artifacts)

    if state.get("cleaned"):
        return result("cleaned")
    if state.get("retiring"):
        return result("retiring", "cleanup_pending", "review_cleanup")
    if state.get("recovery_work") or ("reset" in state and state["reset"]["recover_plan"]):
        return result("recovery_pending", "recovery_interrupted", "review_recovery", ["recover"])
    if "reset" in state:
        return result("reset_pending", "reset_interrupted", "review_reset", ["reset"])

    done, active = state["done"], state.get("active")
    if not isinstance(done, list) or any(step not in STEPS for step in done) or (
            active is not None and active not in STEPS):
        return result("unknown", "unknown_setup_state")
    with directory("project", run) as project:
        files = [name for name in ARTIFACTS if regular(project, name)]
        artifacts.extend("project/" + name for name in files)
        # Mutation evidence takes precedence over all planning and setup hints.
        if regular(project, "active-run.json"):
            applied, _ = document(project, "active-run.json")
            if applied["status"] in ("failed", "applying"):
                return result("recovery_required", "mutation_started", "inspect_evidence", ["recover"])
            if applied["status"] != "verified":
                return result("unknown", "unknown_apply_state")
            if not re.fullmatch("[a-f0-9]{64}", applied["plan_sha256"]):
                raise ValueError
            record = state.get("export", {})
            if (record and record["plan"] == applied["plan_sha256"] and
                    record["run"] == Path(applied["run_dir"]).name):
                if attempt and record.get("complete") is True:
                    return result("export_complete", action="review_handoff")
                if not attempt:  # Legacy exports are journaled before publication.
                    return result("export_recorded", action="check_handoff")
            return result("verified", action="finish_handoff")
        if state.get("export"):
            return result("unknown", "missing_apply_evidence")
        if active or "workbook" not in done or (attempt and "prepared-baseline" not in done):
            role = next((r for r in ("source", "destination") if active and r in active), None)
            return result(active or "setup_pending", "setup_incomplete", "review_setup", role=role)

        if "mappings.xlsx" not in files:
            return result("unknown", "missing_workbook")
        # A redirect conflict writes both the plan and a blocked preflight.
        if "plan.json" in files:
            plan, digest = document(project, "plan.json")
            if not isinstance(plan["redirects"]["blocked"], list):
                raise ValueError
            if plan["redirects"]["blocked"]:
                return result("redirect_review", "redirect_conflicts", "review_redirects")
        if "preflight.json" in files:
            report, _ = document(project, "preflight.json")
            if report["status"] != "ready":
                return result("preflight_blocked", "preflight_not_ready", "review_preflight")
        if state["mode"] not in ("copy", "preserve_remote", "preuploaded"):
            return result("unknown", "unknown_upload_mode")
        if "plan.json" not in files:
            if state["mode"] == "preuploaded":
                if "media-review.json" in files:
                    return result("media_review", "media_decisions", "review_media")
                # File presence alone cannot establish completion. Never open SQLite journals.
                if regular(project, "prepared-uploads.sqlite3") or regular(project, "prepared-incoming-uploads.sqlite3"):
                    return result("upload_review", "receipts_unchecked", "check_upload_preparation")
                return result("hosted_uploads", action="review_workbook_and_target",
                              approvals=["workbook", "hosted_uploads"])
            return result("workbook", action="review_workbook", approvals=["workbook"])

        for name in ("mappings.xlsx", "merge.yml"):
            with reader(project, name) as stream:
                current = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    current.update(chunk)
                if plan["inputs_sha256"].get(name) != current.hexdigest():
                    return result("workbook", "inputs_changed", "review_workbook")
        if not isinstance(plan["group_access"]["expansions"], list):
            raise ValueError
        if "preview.md" not in files or (attempt and state.get("preview") != dict(attempt=attempt, plan=digest)):
            return result("preview_required", "missing_or_stale_preview", "generate_preview")
        approvals = ["plan_sha256"]
        if attempt:
            approvals.append("attempt")
        if plan["group_access"]["expansions"]:
            approvals.append("access_changes")
        return result("plan_review", action="review_preview", approvals=approvals)
