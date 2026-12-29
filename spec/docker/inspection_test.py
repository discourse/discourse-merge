"""Exercise read-only reports and the private, exact-input setup path."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from merge_env_test import env, MERGE_PIN, MERGE_REV


class InspectionTest(unittest.TestCase):
    def setUp(self):
        self.ctx = contextlib.ExitStack()
        self.addCleanup(self.ctx.close)
        self.base = Path(self.ctx.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.base / "runs"
        self.launcher = self.base / "launcher"
        (self.launcher / "templates").mkdir(parents=True)
        (self.launcher / "launcher").touch(mode=0o700)
        for name in env.TEMPLATES:
            (self.launcher / "templates" / f"{name}.template.yml").touch()
        self.inputs = ["--launcher", str(self.launcher)]
        self.paths = []
        self.profile = self.base / "private.json"
        self.revision = "b" * 40
        self.build = dict(version=1, revision=self.revision, plugins=[MERGE_PIN],
                          source_url="https://private.example.test", target_schema="20260201000000")
        for role, date in zip(env.ROLES, ("20260101000000", "20260201000000")):
            path = self.base / f"private-{role}-v2026-1-0-latest-{date}.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                data = tarfile.TarInfo("dump.sql.gz")
                data.size = len(role)
                archive.addfile(data, io.BytesIO(role.encode()))
            self.build[role + "_sha256"] = env.file_hash(path)
            self.paths.append(path)
            self.inputs.extend(["--" + role, str(path)])
        self.profile.write_text(json.dumps(self.build))
        self.profile.chmod(0o600)
        self.flags = ["--profile", str(self.profile), "--target", self.revision]
        self.ctx.enter_context(patch.dict(os.environ, {"DOCKER_HOST": "unix:///tmp/fake", "DOCKER_CONTEXT": ""}))
        self.call = self.ctx.enter_context(patch.object(env, "call"))
        self.call.return_value.stdout = str(self.base)
        self.ctx.enter_context(patch.object(env.shutil, "disk_usage")).return_value.free = 20 * 2**30

    def cli(self, *args):
        with patch.object(sys, "argv", ["merge-env", "--root", str(self.root), *args]):
            env.main()

    def report(self, *flags):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            try:
                self.cli("inspect", *self.inputs, *flags, "--json")
                code = 0
            except SystemExit as exc:
                code = exc.code
        self.assertNotIn("private", stream.getvalue())
        self.assertNotIn(str(self.base), stream.getvalue())
        self.assertFalse(self.root.exists())
        result = json.loads(stream.getvalue())
        self.assertEqual(result["version"], 1)
        self.assertEqual(code, int(bool(result["blockers"])))
        return result

    def test_inspect_never_infers_compatibility(self):
        result = self.report()
        self.assertEqual(result["schema_relation"], "source_older_hint")
        self.assertEqual(result["compatibility"], "unverified")
        self.assertIsNone(result["build"])
        result = self.report(*self.flags)
        self.assertEqual(result["build"]["plugin_commits"], [MERGE_REV])
        self.assertTrue(all(c.args[:2] == ("docker", "info") for c in self.call.call_args_list))

    def test_reports_bad_archive_and_same_file_without_docker(self):
        self.assertIn("same_backup", self.report("--source", str(self.paths[1]))["blockers"])
        self.paths[1].write_bytes(b"\x1f\x8bgarbage")
        self.assertEqual(self.report()["role"], "destination")
        self.call.assert_not_called()

    def test_remote_context_and_missing_host_prerequisites(self):
        with patch.dict(os.environ, {"DOCKER_HOST": "ssh://remote"}):
            result = self.report("--launcher", str(self.base / "missing"))
        self.assertIn("local_docker_unavailable", result["blockers"])
        self.assertIn("templates_missing", result["blockers"])
        self.call.assert_not_called()

    def test_status_cli_never_invokes_docker_or_creates_a_lock(self):
        run = self.root / ("merge-" + "c" * 16)
        self.root.mkdir(mode=0o700)
        (run / "project").mkdir(parents=True)
        (run / "state.json").write_text(json.dumps(dict(done=[], active="restore-source")))
        for locked in (False, True):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream), self.assertRaises(SystemExit):
                self.cli("status", run.name, "--json")
            result = json.loads(stream.getvalue())
            self.assertEqual(result["command"], "status")
            self.assertEqual(result["blockers"], ["setup_incomplete" if locked else "unreadable_run"])
            self.assertEqual((run / ".lock").exists(), locked)
            (run / ".lock").touch()
        self.call.assert_not_called()

    def test_space_accounts_for_shared_filesystem(self):
        env.shutil.disk_usage.return_value.free = 14 * 2**30
        self.assertIn("insufficient_space", self.report()["blockers"])

    def test_no_fallback_on_target_input_or_permissions_mismatch(self):
        self.assertIn("target_required", self.report(*self.flags[:2])["blockers"])
        for flags in (["--target", "c" * 40], ["--source", str(self.paths[1]), "--destination", str(self.paths[0])]):
            self.assertIn("profile_not_matched", self.report(*self.flags, *flags)["blockers"])
        self.profile.chmod(0o644)
        self.assertIsNone(self.report(*self.flags)["build"])

    def test_setup_blocks_older_target_and_mixed_options_before_allocation(self):
        with self.assertRaisesRegex(ValueError, "local copy"):
            self.cli("setup", *self.inputs, *self.flags, "--revision", self.revision)
        self.profile.write_text(json.dumps(dict(self.build, target_schema="20260101000000")))
        with self.assertRaisesRegex(ValueError, "destination"):
            self.cli("setup", *self.inputs, *self.flags)
        self.call.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_selected_pins_use_existing_setup_and_revalidate_before_restore(self):
        with patch.object(env, "containers", return_value=[]), patch.object(env, "image_owner", return_value=None), \
                patch.object(env, "allocate_port", return_value=9000), patch.object(env.Run, "setup", autospec=True) as setup, \
                contextlib.redirect_stdout(io.StringIO()):
            self.cli("setup", *self.inputs, *self.flags)
        run = setup.call_args.args[0]
        self.assertEqual(run.data["revision"], self.revision)
        self.assertEqual(run.data["plugins"][0][1], MERGE_REV)
        self.assertEqual(run.data["urls"]["source"], self.build["source_url"])
        (run.runtime / "source").mkdir()
        with patch.object(env, "file_hash", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "no longer matches"):
                run.restore("source", "fake")


if __name__ == "__main__":
    unittest.main()
