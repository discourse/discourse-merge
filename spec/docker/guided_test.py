"""Synthetic terminal decisions. Exercise the real parser/lock, never run Docker."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HOST = Path(__file__).resolve().parents[2] / "docker"
sys.path.insert(0, str(HOST))
from guided import Guide, allowed, projects, start


class GuidedTest(unittest.TestCase):
    def setUp(self):
        self.ctx = contextlib.ExitStack()
        self.addCleanup(self.ctx.close)
        self.output = self.ctx.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.ctx.enter_context(patch.dict(os.environ, DOCKER_HOST="unix:///unused", DOCKER_CONTEXT=""))
        self.root = Path(self.ctx.enter_context(tempfile.TemporaryDirectory()))
        self.engine = runpy.run_path(str(HOST / "merge-env"))
        self.ctx.enter_context(patch.dict(self.engine["main"].__globals__, call=Mock(side_effect=AssertionError)))
        self.Run = self.engine["Run"]
        self.guide = Guide(self.engine, self.root)
        self.guide.name = "Spring"
        self.guide.run_id = "merge-" + "a" * 16
        self.guide.state = dict(owner="private", display_name="Spring", mode="copy", done=["workbook"])
        self.run = self.Run(self.root / self.guide.run_id, self.guide.state)
        self.run.project.mkdir(parents=True)
        (self.run.path / ".lock").touch()
        self.run.save()
        for name in ("merge.yml", "mappings.xlsx"):
            (self.run.project / name).write_text("fixture")
        self.preview = self.run.project / "preview.md"
        self.preview.write_text("Preview\x1b[2J")
        data = dict(group_access=dict(expansions=["expanded"]), redirects=dict(blocked=[]),
                    inputs_sha256={n: hashlib.sha256(b"fixture").hexdigest() for n in ("merge.yml", "mappings.xlsx")})
        self.plan = self.run.project / "plan.json"
        self.plan.write_text(json.dumps(data))
        self.digest = self.engine["file_hash"](self.plan)
        self.advance = self.ctx.enter_context(patch.object(self.Run, "advance"))

    def review(self, answers):
        with patch("builtins.input", side_effect=answers):
            self.guide.dispatch("continue", dict(stage="plan_review", attempt=self.guide.state.get("attempt")))

    def test_terminal_required(self):
        with patch.object(sys.stdin, "isatty", return_value=False):
            with self.assertRaisesRegex(ValueError, "interactive terminal"):
                start(self.engine, ["new"])

    def test_names_and_ambiguous_selection(self):
        second = self.root / ("merge-" + "b" * 16)
        second.mkdir()
        (second / "state.json").write_text('{}')
        status = Mock(return_value=dict(stage="cleaned", blockers=[], actions=[], artifacts=[], approvals=[]))
        with patch("builtins.input", return_value="2"):
            self.guide.existing("status", None, status)
        status.assert_called_once_with(self.root, second.name)
        with self.assertRaisesRegex(ValueError, "No matching"):
            self.guide.existing("status", "Spr", status)
        self.guide.existing("status", "spring", status)
        self.assertEqual(self.guide.name, "Spring")
        with self.assertRaisesRegex(ValueError, "already in use"):
            self.guide.confirm_setup(self.root, None, None)
        self.root.chmod(0o755)
        self.assertRaises(ValueError, projects, self.root)

    def test_new_checks_inputs_before_setup(self):
        with patch.object(self.guide, "invoke") as invoke, patch("builtins.input", side_effect=[
                "a.tar.gz", "b.tar.gz", "profile", "target"]):
            self.guide.new("Spring")
        self.assertEqual([c.args[0] for c in invoke.call_args_list], ["inspect", "setup"])
        self.assertEqual(invoke.call_args_list[0].args[1:], invoke.call_args_list[1].args[1:])
        with patch.object(self.guide, "invoke", side_effect=SystemExit(1)) as invoke, patch(
                "builtins.input", side_effect=["a.tar.gz", "b.tar.gz", "profile", "target"]):
            self.assertRaises(SystemExit, self.guide.new, "Spring")
        invoke.assert_called_once()

    def test_hosted_destination_rehearsal(self):
        pin = "https://github.com/discourse/discourse-merge.git@" + "a" * 40
        with patch.object(self.guide, "invoke") as invoke, patch("builtins.input", side_effect=[
                "a.tar.gz", "b.sql.gz", "1", "core", "https://source.test", pin, ""]):
            self.guide.new("Spring")
        self.assertEqual([c.args[0] for c in invoke.call_args_list], ["inspect", "setup"])
        setup = invoke.call_args_list[1].args
        self.assertIn(pin, setup)
        self.assertNotIn("--mode", setup)
        self.assertNotIn("--settings", setup)
        self.assertIn("nothing is written to hosted storage", self.output.getvalue())
        for answers, error in ((["a.tar.gz", "b.sql.gz", "2"], "full destination backup"),
                               (["a.sql.gz", "b.sql.gz"], "full source archive")):
            with patch.object(self.guide, "invoke") as invoke, patch("builtins.input", side_effect=answers):
                self.assertRaisesRegex(ValueError, error, self.guide.new, "Spring")
            invoke.assert_not_called()

    def test_planning_stops_before_apply(self):
        with patch.object(self.Run, "plan", return_value=self.digest), patch("builtins.input", return_value="PLAN Spring"):
            self.guide.dispatch("continue", dict(stage="workbook", attempt=None))
        state = json.loads((self.run.path / "state.json").read_text())
        self.assertEqual(state["guided_preview"]["plan.json"], self.digest)
        self.advance.assert_not_called()
        self.assertNotIn(self.digest, self.output.getvalue())

    def test_approval_binds_preview_and_separate_access(self):
        self.assertRaises(ValueError, self.review, [])
        self.guide.record_preview(self.run, self.digest)
        for answers in (["MERGE Spring"], ["ACCESS Spring", "MERGE Other"], ["ACCESS Spring", ""]):
            self.assertRaises(ValueError, self.review, answers)
        self.advance.assert_not_called()
        self.review(["ACCESS Spring", "MERGE Spring"])
        self.advance.assert_called_once_with(self.digest, True, False)
        self.assertNotIn("\x1b", self.output.getvalue())

    def test_stale_inputs_during_confirmation(self):
        for path in (self.plan, self.preview, self.run.project / "merge.yml", self.run.project / "mappings.xlsx"):
            original = path.read_bytes()
            self.guide.record_preview(self.run, self.digest)
            def change(prompt):
                if "ACCESS" in prompt:
                    return "ACCESS Spring"
                path.write_bytes(original + b" ")
                return "MERGE Spring"
            with self.assertRaisesRegex(ValueError, "changed"):
                self.review(change)
            path.write_bytes(original)
        self.advance.assert_not_called()

    def test_changed_state_before_lock(self):
        self.guide.record_preview(self.run, self.digest)
        (self.run.path / "state.json").write_text(json.dumps(dict(self.guide.state, attempt="d" * 16)))
        with self.assertRaisesRegex(ValueError, "Project changed"):
            self.review([])
        self.advance.assert_not_called()

    def test_unchanged_plan_does_not_require_unneeded_access_approval(self):
        plan = json.loads(self.plan.read_text())
        plan["group_access"]["expansions"] = []
        self.plan.write_text(json.dumps(plan))
        digest = self.engine["file_hash"](self.plan)
        self.guide.record_preview(self.run, digest)
        self.review(["MERGE Spring"])
        self.advance.assert_called_once_with(digest, False, False)

    def test_workbook_import_invalidates_previous_preview(self):
        self.guide.record_preview(self.run, self.digest)
        with patch.object(self.Run, "merge_cli") as handler, patch("builtins.input", return_value="IMPORT-WORKBOOK Spring"):
            self.guide.invoke("import-workbook", self.guide.run_id, str(self.run.project / "mappings.xlsx"))
        handler.assert_called_once()
        self.assertNotIn("guided_preview", json.loads((self.run.path / "state.json").read_text()))

    def test_cleanup_previews_before_confirmation(self):
        with patch.object(self.Run, "cleanup") as cleanup, patch("builtins.input", return_value="no"):
            self.assertRaises(ValueError, self.guide.invoke, "cleanup", self.guide.run_id, "--yes")
            cleanup.assert_called_once_with(False)

    def test_recovery_and_reset_are_distinct(self):
        self.assertEqual(allowed(dict(stage="recovery_required")), ["recover"])
        self.assertEqual(allowed(dict(stage="reset_pending")), ["reset"])
        self.assertEqual(allowed(dict(stage="unknown")), [])
        self.guide.state["reset"] = dict(recover_plan=self.digest)
        with patch.object(self.guide, "invoke") as invoke:
            self.guide.dispatch("recover", dict(stage="recovery_pending", attempt="b" * 16))
            invoke.assert_called_once_with("recover", self.guide.run_id, "--plan-sha256", self.digest,
                                           "--attempt", "b" * 16, "--yes")

    def test_attempt_is_bound_even_for_identical_plan(self):
        self.run.data["attempt"] = "b" * 16
        self.guide.record_preview(self.run, self.digest)
        self.run.data["attempt"] = "c" * 16
        self.run.save()
        with self.assertRaisesRegex(ValueError, "changed guided preview"):
            self.guide.invoke("continue", self.guide.run_id, "--plan-sha256", self.digest)
        self.advance.assert_not_called()
