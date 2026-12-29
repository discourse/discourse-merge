"""Standalone synthetic host status tests; no Docker or Rails required."""
import fcntl
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "docker"))
from run_status import read_status


RUN = "merge-" + "a" * 16
ATTEMPT = "b" * 16
SECRET = "private-example"


class StatusTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / RUN
        self.project = self.run / "project"
        self.project.mkdir(parents=True)
        self.lock = self.run / ".lock"
        self.lock.touch()
        self.state = dict(done=["workbook"], mode="copy", owner=SECRET)
        self.inputs = {}
        for name in ("mappings.xlsx", "merge.yml"):
            (self.project / name).write_text(SECRET)
            self.inputs[name] = hashlib.sha256(SECRET.encode()).hexdigest()

    def status(self, **updates):
        self.state.update(updates)
        (self.run / "state.json").write_text(json.dumps(self.state))
        result = read_status(self.root, RUN)
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(result["run_id"], RUN)
        return result

    def test_paths_and_lock(self):
        self.status()
        for bad in ("../" + RUN, RUN + "\n", "merge-123"):
            self.assertRaises(ValueError, read_status, self.root, bad)
        self.root.chmod(0o750)
        self.assertRaises(ValueError, read_status, self.root, RUN)
        self.root.chmod(0o700)
        with self.lock.open() as held:
            fcntl.flock(held, fcntl.LOCK_SH)
            read_status(self.root, RUN)
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertRaises(ValueError, read_status, self.root, RUN)
        self.lock.unlink()
        self.assertRaises(ValueError, read_status, self.root, RUN)
        self.assertFalse(self.lock.exists())

    def test_links_and_malformed_state(self):
        self.status()
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        self.assertRaises(ValueError, read_status, alias, RUN)
        state = self.run / "state.json"
        for path in (self.run, self.lock, state, self.project, self.project / "mappings.xlsx"):
            target = path.rename(path.with_suffix(".real"))
            path.symlink_to(target)
            self.assertRaises(ValueError, read_status, self.root, RUN)
            path.unlink()
            target.rename(path)
        state.write_text("{")
        self.assertRaises(ValueError, read_status, self.root, RUN)
        self.assertRaises(ValueError, self.status, attempt=SECRET)

    def test_setup_and_retirement(self):
        result = self.status(done=[], active="restore-source")
        self.assertEqual(result["role"], "source")
        self.assertIsNone(result["attempt"])
        self.assertEqual(self.status(active=SECRET)["actions"], [])
        self.assertEqual(self.status(retiring=True)["stage"], "retiring")
        self.assertEqual(self.status(cleaned=True)["stage"], "cleaned")

    def test_hosted_and_preflight(self):
        self.assertEqual(self.status()["artifacts"], ["project/mappings.xlsx"])
        self.assertIn("hosted_uploads", self.status(mode="preuploaded")["approvals"])
        (self.project / "prepared-uploads.sqlite3").touch()
        self.assertEqual(self.status()["blockers"], ["receipts_unchecked"])
        (self.project / "media-review.json").touch()
        self.assertEqual(self.status()["stage"], "media_review")
        (self.project / "preflight.json").write_text(json.dumps(dict(status="blocked", blocker=SECRET)))
        self.assertEqual(self.status()["stage"], "preflight_blocked")

    def test_review_is_bound_to_inputs_and_attempt(self):
        path = self.project / "plan.json"
        (self.project / "preview.md").touch()
        plan = dict(inputs_sha256=self.inputs, redirects=dict(blocked=[SECRET]),
                    group_access=dict(expansions=[SECRET]))
        path.write_text(json.dumps(plan))
        report = self.project / "preflight.json"
        report.write_text(json.dumps(dict(status="blocked")))
        self.assertEqual(self.status()["stage"], "redirect_review")
        report.write_text(json.dumps(dict(status="ready")))
        plan["redirects"]["blocked"] = []
        path.write_text(json.dumps(plan))
        self.assertEqual(self.status()["approvals"], ["plan_sha256", "access_changes"])
        self.assertEqual(self.status(attempt=ATTEMPT)["stage"], "setup_pending")
        self.state["done"].append("prepared-baseline")
        self.assertEqual(self.status()["stage"], "preview_required")
        preview = dict(attempt=ATTEMPT, plan=hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertIn("attempt", self.status(preview=preview)["approvals"])
        path.write_text(json.dumps(plan) + "\n")
        self.assertEqual(self.status()["approvals"], [])
        (self.project / "mappings.xlsx").write_text("changed")
        self.assertEqual(self.status()["blockers"], ["inputs_changed"])

    def test_mutation_handoff_and_interrupted_recovery(self):
        path = self.project / "active-run.json"
        for status in ("applying", "failed", SECRET):
            path.write_text(json.dumps(dict(status=status)))
            self.assertEqual(self.status()["stage"], "unknown" if status == SECRET else "recovery_required")
        digest = "d" * 64
        path.write_text(json.dumps(dict(status="verified", run_dir=SECRET, plan_sha256=digest)))
        self.assertEqual(self.status()["stage"], "verified")
        record = dict(plan=digest, run=SECRET, name=SECRET)
        self.assertEqual(self.status(export=record)["stage"], "export_recorded")
        self.assertEqual(self.status(attempt=ATTEMPT)["stage"], "verified")
        record["complete"] = True
        self.assertEqual(self.status()["stage"], "export_complete")
        self.assertEqual(self.status(reset=dict(recover_plan=None))["stage"], "reset_pending")
        self.assertEqual(self.status(reset=dict(recover_plan=digest))["stage"], "recovery_pending")
        self.state.pop("reset")
        self.assertEqual(self.status(recovery_work=SECRET)["stage"], "recovery_pending")


if __name__ == "__main__":
    unittest.main()
