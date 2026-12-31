"""Run with python3 on the Docker host. All resources and inputs are synthetic."""
import argparse
import contextlib
import gzip
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ENTRY = Path(__file__).resolve().parents[2] / "docker/merge-env"
MERGE_REPO = "https://plugins.example.test/org/discourse-merge"
MERGE_REV = "a" * 40
MERGE_PIN = f"{MERGE_REPO}.git@{MERGE_REV}"
sys.path.insert(0, str(ENTRY.parent))
loader = importlib.machinery.SourceFileLoader("merge_env", str(ENTRY))
spec = importlib.util.spec_from_loader(loader.name, loader)
env = importlib.util.module_from_spec(spec)
loader.exec_module(env)
from guided_test import GuidedTest


class HostEnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.ctx = contextlib.ExitStack()
        self.addCleanup(self.ctx.close)
        self.tmp = Path(self.ctx.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.tmp / "runs"
        self.root.mkdir(mode=0o700)
        launcher = self.tmp / "launcher-tree"
        launcher.mkdir()
        (launcher / "launcher").touch()
        self.rows = []
        self.tag = None
        self.commands = []
        self.patch("containers", side_effect=lambda: self.rows.copy())
        self.patch("image_owner", side_effect=lambda tag: self.tag)
        self.patch("output", side_effect=self.output)
        self.patch("call", side_effect=self.call)
        self.ctx.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.media = self.tmp / "media"
        (self.media / "original").mkdir(parents=True)
        self.args = argparse.Namespace(launcher=launcher, revision="b"*40, source_url="https://source.test",
            review_host="review.test", plugin=[MERGE_PIN], mode="preuploaded", source_media=self.media,
            destination_media=None, space_gib=0, port=0, exclude_pms=False, exclude_tags=False)
        for n, side in enumerate(env.ROLES):
            backup = self.tmp / f"{side}-v2026010{n+1}000000.sql.gz"
            backup.write_bytes(gzip.compress(side.encode()))
            setattr(self.args, side, str(backup))
        # Model free space independently of the test runner's filesystem.
        self.ctx.enter_context(patch.object(env.shutil, "disk_usage", return_value=argparse.Namespace(free=20*2**30)))

    def patch(self, key, **kw):
        return self.ctx.enter_context(patch.object(env, key, **kw))

    def output(self, *args):
        if args[:2] == ("docker", "info"):
            return str(self.tmp)
        if args[:2] == ("docker", "ps"):
            return ""
        if args[:4] == ("docker", "inspect", "-f", "{{.Image}}"):
            return "sha256:pinned"
        raise AssertionError(args)

    def call(self, *args, **kw):
        self.commands.append(args)
        if args[:3] == ("docker", "rm", "-f"):
            self.rows[:] = [r for r in self.rows if r[0] != args[-1]]
        elif args[:3] == ("docker", "image", "rm"):
            self.tag = None
        else:
            raise AssertionError(args)

    def start(self):
        return env.new_run(self.args, self.root)

    def test_copy_warns_about_sql_only_inputs_before_setup_and_confirmation(self):
        self.args.mode = "copy"
        self.args.source_media = None
        self.backup_archive("destination", [("dump.sql.gz", gzip.compress(b"destination"))])
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            run = self.start()
            self.assertIn("source backup is SQL-only", warnings.getvalue())
            with patch.object(run, "identify", return_value=dict(title="Forum", topics=10)), patch(
                "builtins.input", side_effect=["", "", "n"]
            ), self.assertRaisesRegex(ValueError, "Stopped before mappings"):
                run.confirm(dict(source="src", destination="dst"))
            self.assertEqual(warnings.getvalue().count("source backup is SQL-only"), 2)
            self.assertNotIn("destination backup", warnings.getvalue())

    def test_remote_modes_expect_sql_only_backups(self):
        self.args.source_media = None
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            for self.args.mode in ("preserve_remote", "preuploaded"):
                self.start()
            self.assertEqual(warnings.getvalue(), "")

    def test_setup_requires_one_canonical_merge_plugin_pin(self):
        for pins, error in (
            ([], "Setup requires --plugin"),
            ([f"{MERGE_REPO}-fork@{MERGE_REV}"], "Setup requires --plugin"),
            ([f"{MERGE_REPO}@main"], "HTTPS-repository@full-commit"),
            ([f"{MERGE_REPO}@{MERGE_REV[:12]}"], "HTTPS-repository@full-commit"),
            ([MERGE_PIN.replace("https://", "http://")], "HTTPS-repository@full-commit"),
            ([MERGE_PIN, f"{MERGE_REPO}@{MERGE_REV}"], "Duplicate plugin install directory"),
        ):
            with self.subTest(pins=pins), self.assertRaisesRegex(ValueError, error):
                self.args.plugin = pins
                self.start()
        self.assertEqual(list(self.root.iterdir()), [])
        self.args.plugin = [f"{MERGE_REPO}@{MERGE_REV}"]
        run = self.start()
        self.assertEqual(json.loads((run.path / "state.json").read_text())["plugins"], [[MERGE_REPO, MERGE_REV]])

    def test_check_build_verifies_core_and_merge_pin_then_uses_disco(self):
        run = self.start()
        observed = [self.args.revision, MERGE_REV, "inspect-uploads --workbook"]
        with patch.object(env, "output", side_effect=observed) as result:
            run.check_build("cid", "destination")
        commands = [c.args for c in result.call_args_list]
        self.assertEqual(commands[0][-3:], ("/var/www/discourse", "rev-parse", "HEAD"))
        self.assertEqual(commands[1][-3:], ("/var/www/discourse/plugins/discourse-merge", "rev-parse", "HEAD"))
        self.assertEqual(commands[2], ("docker", "exec", "-u", "discourse", "-w", "/var/www/discourse", "cid",
                                       "script/disco", "merge", "--help"))

    def test_check_build_rejects_wrong_revision_before_restoring_each_site(self):
        valid = [self.args.revision, MERGE_REV, "inspect-uploads --workbook"]
        wrong = "c" * 40
        for role in env.ROLES:
            for revisions, error in (
                ([wrong], "Discourse revision"),
                ([self.args.revision, wrong], "revision of plugin discourse-merge"),
            ):
                with self.subTest(role=role, error=error):
                    run = self.start()
                    run.data["done"] = ["bootstrap"]
                    observed = valid + revisions if role == "destination" else revisions
                    with patch.object(run, "create", side_effect=env.ROLES), patch.object(run, "ready"), \
                            patch.object(env, "call"), patch.object(env, "output", side_effect=observed) as result, \
                            patch.object(run, "restore") as restore:
                        with self.assertRaisesRegex(ValueError, f"{role} image has a different {error}"):
                            run.setup()
                        self.assertEqual(result.call_count, len(observed))
                        self.assertEqual([c.args[0] for c in restore.call_args_list],
                                         ["source"] if role == "destination" else [])

    def test_review_command_passes_host_marker_and_workbook_stdin_through_disco(self):
        run = self.start()
        workbook = self.tmp / "returned.xlsx"
        workbook.write_bytes(b"workbook fixture")
        argv = [str(ENTRY), "--root", str(self.root), "import-workbook", run.name, str(workbook)]
        docker_exec = ["docker", "exec", "-i", "-u", "discourse", "-w", "/var/www/discourse", "cid"]

        def capture(*args, stdin):
            self.assertEqual(args, (*docker_exec, "env", "DISCOURSE_MERGE_HOST_WORKFLOW=1", "script/disco", "merge",
                                    "import-workbook", "--directory", "/shared/merge-project"))
            self.assertEqual(stdin.read(), workbook.read_bytes())

        with patch.object(env.Run, "destination_cli", return_value=docker_exec), patch.object(
            env, "call", side_effect=capture
        ) as perform, patch.object(env.sys, "argv", argv), patch.dict(os.environ, {"DOCKER_HOST": "unix:///docker.sock"}):
            os.environ.pop("DOCKER_CONTEXT", None)
            umask = os.umask(0o077)
            try:
                env.main()
            finally:
                os.umask(umask)
        self.assertEqual(perform.call_count, 1)

    def ready_run(self):
        run = self.start()
        run.data["done"].append("workbook")
        return run

    def test_continue_requires_explicit_s3_preparation_before_preview(self):
        run = self.ready_run()
        (run.project / "plan.json").write_text("{}")
        with patch.object(run, "destination_cli", return_value=["fixture"]), patch.object(
            env, "call", side_effect=lambda *args: self.commands.append(args)
        ):
            run.advance(None, False, False)
            self.assertEqual([command[-3] for command in self.commands], ["plan"])
            self.commands.clear()
            run.advance(None, False, True)
        self.assertEqual([command[5] for command in self.commands], ["prepare-uploads", "plan"])
        self.assertFalse(any("rm" in command for command in self.commands))
        self.assertEqual(self.commands[0][-2:], ("--settings", env.SETTINGS))

    def test_continue_binds_snapshot_and_apply_to_reviewed_hash_and_access_approval(self):
        run = self.ready_run()
        plan = run.project / "plan.json"
        plan.write_text(json.dumps({"group_access": {"expansions": [{"group": "example"}]}}))
        digest = env.file_hash(plan)
        steps = []
        with patch.object(run, "has_snapshot", return_value=False), patch.object(
            run, "baseline", side_effect=lambda *args: steps.append(("snapshot", *args))
        ), patch.object(run, "merge_cli", side_effect=lambda *args: steps.append(args)), patch.object(
            run, "finish", side_effect=lambda: steps.append(("finish",))
        ):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                run.advance("a" * 64, True, False)
            with self.assertRaisesRegex(ValueError, "approve-access-changes"):
                run.advance(digest, False, False)
            self.assertEqual(steps, [])
            run.advance(digest, True, False)
        self.assertEqual(steps, [("snapshot", digest), ("apply", "--plan-sha256", digest,
                                                        "--approve-access-changes"), ("finish",)])

    def test_continue_resumes_verified_handoff_but_does_not_retry_failed_apply(self):
        run = self.ready_run()
        digest = "b" * 64
        active = run.project / "active-run.json"
        state = {"status": "applying", "run_dir": str(run.project / "runs/fixture"), "plan_sha256": digest}
        active.write_text(json.dumps(state))
        with patch.object(run, "finish") as finish, patch.object(run, "merge_cli") as merger:
            with self.assertRaisesRegex(ValueError, "Recovery is required"):
                run.advance(digest, False, False)
            finish.assert_not_called()
            active.write_text(json.dumps(state | {"status": "verified"}))
            run.advance(digest, False, False)
            finish.assert_called_once_with()
            merger.assert_not_called()

    def test_printed_command_can_be_pasted_into_a_shell(self):
        run = env.Run(self.tmp / "private run's root" / "merge-0123456789abcdef", {"owner": "test"})
        executable = self.tmp / "merger tool"
        executable.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        executable.chmod(0o700)
        options = ["--plan-sha256", "a"*64, "--approve-access-changes"]
        with patch.object(env.sys, "argv", [str(executable)]), contextlib.redirect_stdout(io.StringIO()) as out:
            run.show_command("Apply reviewed plan", "apply", ["--plan-sha256", "a"*64], ["--approve-access-changes"])
        label, command = out.getvalue().strip().split("\n\n")
        self.assertEqual(label, "Apply reviewed plan")
        self.assertEqual(len(command.splitlines()), 5)
        args = subprocess.check_output(["sh", "-ec", command], text=True).splitlines()
        self.assertEqual(args, ["--root", str(run.path.parent), "apply", run.name, *options])

    def test_export_checks_exact_native_backup_and_can_be_repeated(self):
        run = self.start()
        evidence = run.project / "runs/fixture"
        evidence.mkdir(parents=True)
        plan = evidence / "plan.json"
        plan.write_text(json.dumps({"upload_policy": {"mode": "preuploaded"}}))
        (evidence / "verification.json").write_text(json.dumps({
            "status": "passed", "evidence_sha256": {"plan.json": env.file_hash(plan)}}))
        (run.project / "active-run.json").write_text(json.dumps({
            "status": "verified", "run_dir": "/shared/merge-project/runs/fixture",
            "plan_sha256": env.file_hash(plan)}))
        backups = run.runtime / "destination/backups/default"
        backups.mkdir(parents=True)
        (backups / "unrelated.sql.gz").write_bytes(b"preserve")
        native = backups / "fixture-v20261101000000.sql.gz"
        payload = gzip.compress(b"fixture handoff")
        def backup(*args, stdout, stderr):
            self.assertEqual(args[-2:], ("backup", "--sql-only"))
            native.write_bytes(payload)
            stdout.write("Output file is in: /shared/backups/default/" + native.name + "\n")
        with patch.object(run, "destination_cli", return_value=["docker"]), patch.object(env, "call", side_effect=backup) as perform:
            run.export()
            run.export()
            self.assertEqual(perform.call_count, 1)
            target = run.path / "exports" / native.name
            self.assertEqual(run.data["export"]["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(target.read_bytes(), payload)
            self.assertFalse(native.exists())
            self.assertEqual((backups / "unrelated.sql.gz").read_bytes(), b"preserve")
            target.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                run.export()

    def test_export_routes_are_bound_to_backup_and_verified_run(self):
        with patch.object(env, "free_port", return_value=5000):
            run = self.start()
        evidence = run.project / "runs/fixture"
        evidence.mkdir(parents=True)
        policy = dict(namespace="incoming", source_url="https://source.test", destination_url="http://review.test:5000")
        plan = evidence / "plan.json"
        plan.write_text(json.dumps(dict(redirects={"landing_paths": {"/": "/categories"}}, policy=policy, upload_policy=dict(mode="preuploaded"))))
        (run.project / "active-run.json").write_text(json.dumps(dict(
            status="verified", run_dir="/shared/merge-project/runs/fixture", plan_sha256=env.file_hash(plan))))
        redirects = evidence / "redirects.json"
        redirects.write_text(json.dumps(dict(
            version=2, namespace="incoming", source_host="source.test", destination_host="review.test:5000",
            topics={"3": 81, "4": 82}, rows=[
                dict(key="incoming/t/3", kind="topic", source_id=3, topic_id=81, restricted=False),
                dict(key="incoming/t/4", kind="topic", source_id=4, topic_id=82, restricted=True),
                dict(key="incoming/t/3/5", kind="post", source_id=6, post_id=93),
                dict(key="incoming/tag/7", kind="tag", source_name="help", source_id=7, tag_id=12),
                dict(key="incoming/tag/8", kind="tag", source_name="7", source_id=8, tag_id=19),
                dict(key="incoming/tag/9", kind="tag", source_name="70", source_id=9, tag_id=20),
                dict(key="incoming/tag/10", kind="tag", source_name="85", source_id=10, tag_id=21),
                dict(key="incoming/c/2", kind="category", source_id=2, category_id=14),
                dict(key="incoming/u/JaNe", kind="user", source_id=99, user_id=120),
                dict(key="incoming/g/Help", kind="group", source_id=11, external_url="/g/team"),
            ], legacy_aliases=[
                dict(key="news", source_path="/news", url="news", action="copied", source_id=1),
                dict(key="old-share", source_path="/p/6?u=saved", url="old-share", action="reused", source_id=2),
            ],
            media={"/uploads/image.png": "http://review.test:5000/uploads/dest.png",
                   "/uploads/stay.png": "https://source.test:443/uploads/stay.png",
                   "/uploads/moved.png": "https://source.test/stored.png",
                   "/uploads/cdn.jpg": "https://cdn.test/img.jpg"},
            review={"occupied_tag_ids": [7, 8, 9, 10, 85], "collisions": [{"key": "incoming/tag/85", "decision": "keep_destination"}],
                    "legacy_exceptions": [
                        {"source_path": "/p/6?u=old", "reason": "kept destination alias"},
                        {"source_path": "/p/6", "reason": "skipped reserved, ambiguous or unresolved alias"},
                    ]})))
        checks = dict(status="passed", evidence_sha256={"plan.json": env.file_hash(plan), "redirects.json": env.file_hash(redirects)})
        (evidence / "verification.json").write_text(json.dumps(checks))
        backups = run.runtime / "destination/backups/default"
        backups.mkdir(parents=True)
        native = backups / "fixture-v20261101000000.sql.gz"
        def backup(*args, stdout, stderr):
            native.write_bytes(gzip.compress(b"forum"))
            stdout.write("Output file is in: /shared/backups/default/" + native.name + "\n")
        with patch.object(run, "destination_cli", return_value=["docker"]), patch.object(env, "call", side_effect=backup) as perform:
            run.export()
            run.export()
            directory = run.path / "exports/redirects-fixture"
            self.assertTrue(directory.is_dir())
            self.assertEqual(directory.stat().st_mode & 0o077, 0)
            self.assertIn("python3 resolve.py https://source.test/p/6 --destination http://review.test:5000",
                          (directory / "README.md").read_text())
            binding = json.loads((directory / "handoff.json").read_text())
            routes = json.loads((directory / "routes.json").read_text())
            self.assertNotIn("/p/6", routes["paths"])
            self.assertNotIn("/tag/help", routes["paths"])
            self.assertEqual(routes["short_posts"], {"6": "/t/3/5"})
            self.assertEqual(binding["run"], "fixture")
            self.assertEqual(binding["plan_sha256"], env.file_hash(plan))
            self.assertEqual(binding["backup_sha256"], env.file_hash(directory.parent / native.name))
            self.assertEqual(binding["redirects_sha256"], env.file_hash(redirects))
            subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=directory, check=True)
            def resolve(path):
                return subprocess.check_output([
                    sys.executable, str(directory / "resolve.py"), "https://source.test" + path,
                    "--destination", "https://new.test"], text=True).strip()
            for path, target in {
                "/t/old-slug/3/last#first": "https://new.test/t/81/last",
                "/t/4/last": "unmapped", "/t/unknown/3/5": "https://new.test/incoming/t/3/5",
                "/t/3/777": "unmapped", "/p/6": "https://new.test/incoming/t/3/5",
                "/tag/help": "https://new.test/incoming/tag/7",
                "/tag/7": "https://new.test/incoming/tag/7", "/tag/stale/7": "https://new.test/incoming/tag/7",
                "/tag/0007": "https://new.test/incoming/tag/7",
                "/tag/stale/007": "https://new.test/incoming/tag/7",
                "/tag/70": "https://new.test/incoming/tag/9", "/tag/anything/70": "unmapped",
                "/tag/85": "unmapped", "/tag/85/10": "https://new.test/incoming/tag/10",
                "/p/6?u=saved": "https://new.test/old-share", "/p/6?u=old": "unmapped", "/p/999": "unmapped",
                "/users/JANE": "https://new.test/incoming/u/JaNe", "/tag/help/l/latest": "unmapped",
                "/t/3.rss": "unmapped", "/u/admin/preferences": "unmapped", "/news": "https://new.test/news",
                "/uploads/image.png": "https://new.test/uploads/dest.png", "/uploads/stay.png": "keep-origin",
                "/uploads/cdn.jpg": "https://cdn.test/img.jpg", "/uploads/moved.png": "unmapped",
                "/": "https://new.test/categories", "/categories": "unmapped",
                "/p/6/23?u=jane": "https://new.test/incoming/t/3/5",
                "/t/old/3/5/?u=alex": "https://new.test/incoming/t/3/5",
                "/users/jane/": "https://new.test/incoming/u/JaNe",
                "/groups/help": "https://new.test/incoming/g/Help",
                "/c/parent/new-slug/2/": "https://new.test/incoming/c/2",
                "/c/parent/2/l/latest/2": "unmapped", "/t/external_id/3": "unmapped",
                "/t/3?filter=summary": "unmapped",
            }.items():
                with self.subTest(path=path):
                    self.assertEqual(resolve(path), target)
            self.assertEqual(perform.call_count, 1)
            private = self.tmp / "private"
            private.mkdir(mode=0o700)
            copy = private / native.name
            copy.write_bytes((directory.parent / native.name).read_bytes())
            subprocess.run([str(ENTRY), "redirect-handoff", "--project", str(run.project), "--backup", str(copy)],
                           check=True, capture_output=True)
            self.assertEqual((private / directory.name / "SHA256SUMS").read_bytes(), (directory / "SHA256SUMS").read_bytes())
            (directory / "routes.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "checksum"):
                run.export()
            redirects.write_text("{}")
            with self.assertRaisesRegex(ValueError, "redirects.json"):
                run.export()

    def backup_archive(self, role, entries):
        archive = self.tmp / f"{role}-v20260101000000.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name, data in entries:
                item = tarfile.TarInfo(name)
                if data is None:
                    item.type = tarfile.SYMTYPE
                    item.linkname = "/tmp"
                    tar.addfile(item)
                else:
                    item.size = len(data)
                    tar.addfile(item, io.BytesIO(data))
        setattr(self.args, role, str(archive))
        setattr(self.args, role + "_media", None)
        return archive

    def test_setup_stages_source_archive_and_cleanup_protects_exports(self):
        sql = gzip.compress(b"source SQL")
        archive = self.backup_archive("source", [("./dump.sql.gz", sql), ("uploads/forum/original/1X/a", b"original"),
                                       ("uploads/forum/optimized/1X/a", b"thumbnail")])
        destination = Path(self.args.destination)
        originals = archive.read_bytes(), destination.read_bytes()
        run = self.start()
        run.data["done"].append("bootstrap")
        old_mask = os.umask(0o077)
        try:
            with patch.object(run, "create", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                run.setup()
        finally:
            os.umask(old_mask)
        run = env.Run(run.path, json.loads((run.path / "state.json").read_text()))
        self.assertIn("stage-source-archive", run.data["done"])
        dump = Path(run.restore_input("source")["path"])
        self.assertEqual(dump.name, "source-v20260101000000.sql.gz")
        self.assertEqual(dump.read_bytes(), sql)
        self.assertEqual(run.restore_input("destination")["path"], str(destination))
        media, writable = run.mounts("destination")["/mnt/source-uploads"]
        self.assertFalse(writable)
        self.assertEqual((media / "optimized/1X/a").read_bytes(), b"thumbnail")
        self.assertEqual((media / "original/1X/a").read_bytes(), b"original")
        for directory in (media, media / "original", media / "original/1X"):
            self.assertEqual(directory.stat().st_mode & 0o005, 0o005)
        self.assertTrue((media / "original/1X/a").stat().st_mode & 0o004)
        restored = run.runtime / "source/backups/default"
        restored.mkdir(parents=True)
        (restored / dump.name).write_bytes(sql)
        exported = restored / "merged-v20260202000000.sql.gz"
        exported.touch()
        with self.assertRaisesRegex(ValueError, "Move exported backup"):
            run.cleanup(True)
        exported.rename(run.path / exported.name)
        run.cleanup(True)
        self.assertEqual((archive.read_bytes(), destination.read_bytes()), originals)

    def test_archive_staging_resumes_after_interruption(self):
        self.backup_archive("source", [("dump.sql.gz", gzip.compress(b"sql")), ("uploads/site/original/a", b"a")])
        run = self.start()
        def interrupt(archive, dump, media):
            dump.write_bytes(b"partial")
            raise InterruptedError
        with patch.object(env, "unpack_archive", side_effect=interrupt), self.assertRaises(InterruptedError):
            run.stage("stage-source-archive", run.stage_archive, "source")
        self.assertFalse((run.runtime / "source-input").exists())
        run = env.Run(run.path, json.loads((run.path / "state.json").read_text()))
        run.stage("stage-source-archive", run.stage_archive, "source")
        self.assertEqual(gzip.decompress(Path(run.restore_input("source")["path"]).read_bytes()), b"sql")

    def test_two_archives_resume_and_restore_each_sites_own_files(self):
        inputs = {}
        for role in env.ROLES:
            data = role.encode()
            archive = self.backup_archive(role, [("dump.sql.gz", gzip.compress(data)),
                                                 ("uploads/default/original/1X/a", data)])
            inputs[archive] = archive.read_bytes()
        run = self.start()
        run.data["done"].append("bootstrap")
        unpack = env.unpack_archive
        def interrupt_destination(archive, dump, media):
            if archive == Path(self.args.destination):
                dump.write_bytes(b"partial")
                raise InterruptedError
            unpack(archive, dump, media)
        with patch.object(env, "unpack_archive", side_effect=interrupt_destination), self.assertRaises(InterruptedError):
            run.setup()
        run = env.Run(run.path, json.loads((run.path / "state.json").read_text()))
        self.assertEqual(run.data["active"], "stage-destination-archive")
        with patch.object(env, "unpack_archive", wraps=unpack) as retry, patch.object(
            run, "create", side_effect=InterruptedError
        ), self.assertRaises(InterruptedError):
            run.setup()
        self.assertEqual([c.args[0] for c in retry.call_args_list], [Path(self.args.destination)])

        for role in env.ROLES:
            dump = Path(run.restore_input(role)["path"])
            self.assertEqual(gzip.decompress(dump.read_bytes()), role.encode())
            media, writable = run.mounts("destination")[f"/mnt/{role}-uploads"]
            self.assertFalse(writable)
            self.assertEqual((media / "original/1X/a").read_bytes(), role.encode())
            restored = run.runtime / role / "backups/default"
            restored.mkdir(parents=True)
            (restored / dump.name).write_bytes(dump.read_bytes())
        exported = run.runtime / "destination/backups/default/merged-v20260202000000.sql.gz"
        exported.touch()
        with self.assertRaisesRegex(ValueError, "Move exported backup"):
            run.cleanup(True)
        exported.rename(run.path / exported.name)
        run.cleanup(True)
        for archive, original in inputs.items():
            self.assertEqual(archive.read_bytes(), original)

    def test_destination_archive_with_sql_source_and_external_media(self):
        self.backup_archive("destination", [("dump.sql.gz", gzip.compress(b"destination")),
                                            ("uploads/forum/original/a", b"a")])
        self.args.destination_media = self.media
        with self.assertRaisesRegex(ValueError, "Omit --destination-media"):
            self.start()
        self.args.destination_media = None
        run = self.start()
        run.data["done"].append("bootstrap")
        with patch.object(run, "create", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            run.setup()
        self.assertEqual(run.restore_input("source")["path"], self.args.source)
        self.assertEqual(run.mounts("destination")["/mnt/source-uploads"], (self.media, False))
        self.assertIn("stage-destination-archive", run.data["done"])
        self.assertNotIn("stage-source-archive", run.data["done"])

    def test_invalid_source_archives(self):
        dump = ("dump.sql.gz", gzip.compress(b"sql"))
        original = ("uploads/site/original/a", b"a")
        for entries, error in [
            ([original], "missing dump"), ([dump], "original/"), ([dump, dump], "one regular dump"),
            ([dump, original, ("uploads/other/original/a", b"a")], "multiple site"),
            ([dump, ("uploads/site/original/../../escape", b"a")], "Unsafe path"),
            ([dump, ("uploads/site/original/link", None)], "regular files"),
        ]:
            with self.subTest(error=error):
                self.backup_archive("source", entries)
                run = self.start()
                with self.assertRaisesRegex(ValueError, error):
                    run.stage_archive("source")
                self.assertFalse((run.runtime / "source-input").exists())
        self.args.source_media = self.media
        with self.assertRaisesRegex(ValueError, "Omit --source-media"):
            self.start()

    def test_guided_setup_records_the_reviewed_target_and_writes_private_configuration(self):
        run = self.start()
        target = dict(bucket="review", prefix="incoming", cdn="", region="eu-west-1",
                      read_prefixes=dict(destination="s3://production/retained"), access=[False, True, "acl", "public", "private"])
        private = self.tmp / "settings.yml"
        private.write_bytes(b"private settings fixture")
        run.data["settings_path"] = str(private)
        configs = []
        merge_commands = []
        def capture(*args, **kwargs):
            if "script/disco" in args:
                merge_commands.append(args)
            if "stdin" in kwargs:
                self.assertEqual(kwargs["stdin"].read(), private.read_bytes())
            if kwargs.get("input"):
                configs.append(json.loads(kwargs["input"]))
        with patch.object(run, "identify", return_value=dict(title="Forum", topics=10)), patch.object(
            env, "output", return_value="Booting plugin runtime\n" + json.dumps(target)
        ) as resolver, patch.object(env, "call", side_effect=capture), patch("builtins.input", side_effect=[
            "https://review.example", "incoming_site", "yes", "y"
        ]):
            run.confirm(dict(source="src", destination="dst"))
            run.workbook("dst")
        resolver.assert_called_once_with("docker", "exec", "-u", "discourse", "-w", "/var/www/discourse", "dst",
                                         "bundle", "exec", "ruby", "plugins/discourse-merge/docker/upload-target.rb",
                                         "/shared/private/hosted-review-uploads.yml")
        prefix = ("docker", "exec", "-i", "-u", "discourse", "-w", "/var/www/discourse", "dst",
                  "flock", "/shared/merge-project/setup.lock", "script/disco", "merge")
        self.assertEqual(merge_commands, [
            (*prefix, "init", "--workbook", "--directory", "/shared/merge-project"),
            (*prefix, "export-workbook", "--directory", "/shared/merge-project"),
        ])
        self.assertEqual(configs[0]["preupload_locations"], dict(write="s3://review/incoming", read_prefixes=target["read_prefixes"]))
        self.assertEqual(configs[0]["destination_url"], "https://review.example")
        self.assertEqual(configs[0]["namespace"], "incoming_site")
        self.assertTrue(configs[0]["preserve_destination_uploads"])
        self.assertNotIn("private settings fixture", (run.path / "state.json").read_text())

    def test_storage_keys_leave_the_container_after_each_use(self):
        run = self.ready_run()
        private = self.tmp / "settings.yml"
        private.write_bytes(b"private settings fixture")
        run.data["settings_path"] = str(private)
        remove = ("docker", "exec", "-u", "discourse", "dst", "rm", "-f", env.SETTINGS, env.SETTINGS + ".part")
        for failure in (None, "prepare-uploads", "sh"):
            events = []
            def record(*args, **kwargs):
                events.append(args)
                if failure in args:
                    raise subprocess.CalledProcessError(1, "fixture")
            with patch.object(run, "destination_cli", return_value=["docker", "exec", "dst"]), patch.object(
                    env, "call", side_effect=record):
                if failure:
                    self.assertRaises(subprocess.CalledProcessError, run.prepare_uploads)
                else:
                    run.prepare_uploads()
            self.assertEqual(events[-1], remove)
            self.assertEqual(sum("prepare-uploads" in event for event in events), 0 if failure == "sh" else 1)
        with patch.object(env, "call") as calls, patch.object(env, "output", side_effect=InterruptedError):
            self.assertRaises(InterruptedError, run.upload_decisions, "dst", {})
        self.assertEqual(calls.call_args.args, remove)

    def test_snapshot_and_cleanup_do_not_retain_storage_keys(self):
        run = self.ready_run()
        self.runtime(run, "destination")
        (run.project / "plan.json").write_text("{}")
        (run.project / "workflow.lock").touch()
        events = []
        with patch.object(env, "call", side_effect=lambda *args, **kw: events.append(args)), patch.object(
                run, "copy_baseline", side_effect=lambda *args: events.append("copy")):
            run.baseline(env.file_hash(run.project / "plan.json"))
        self.assertIn("rm", events[-2])
        self.assertEqual(events[-1], "copy")

        name = Path(env.SETTINGS).name
        old = [run.path / "snapshot-old/destination/private" / name,
               run.path / "before-recovery-x/new-destination/private" / name]
        for path in old:
            path.parent.mkdir(parents=True)
            path.write_text("key")
        outside = self.tmp / name
        outside.write_text("keep")
        link = run.path / "snapshot-link/destination/private"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.tmp)
        run.cleanup(False)
        self.assertTrue(all(path.exists() for path in old))
        run.cleanup(True)
        self.assertFalse(any(path.exists() for path in old))
        old[0].write_text("key")
        run.cleanup(False)
        self.assertTrue(old[0].exists())
        run.cleanup(True)
        self.assertFalse(old[0].exists())
        self.assertEqual(outside.read_text(), "keep")

    def test_blocked_redirect_plan_resumes_at_review_and_refuses_snapshot(self):
        run = self.start()
        self.runtime(run, "destination")
        run.data["done"].append("workbook")
        (run.project / "mappings.xlsx").touch()
        plan = run.project / "plan.json"
        plan.write_text(json.dumps({"redirects": {"blocked": [{"key": "incoming/tag/8"}]}}))
        digest = env.file_hash(plan)
        for action in (run.review, lambda: run.show_plan_review(digest, snapshot_taken=True)):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                action()
            self.assertIn("redirect_decisions", out.getvalue())
            self.assertNotIn("--plan-sha256", out.getvalue())
        with self.assertRaisesRegex(ValueError, "redirect conflicts"):
            run.baseline(digest)
        self.assertFalse((run.path / ("snapshot-" + digest)).exists())

    def test_recovery_uses_both_cold_copies_and_preserves_failed_storage(self):
        run = self.start()
        self.runtime(run, "destination")
        run.data["storage"] = {}
        run.data["done"].append("workbook")
        root = run.runtime / "destination"
        markers = [root / "postgres", root / "redis", root / "media", run.project / "plan.json"]
        for path in markers:
            path.write_bytes(b'{"reviewed":true}')
        (run.project / "workflow.lock").touch()
        digest = env.file_hash(run.project / "plan.json")
        calls = []
        def simulated(*args, **kwargs):
            if args[0] == "cp":
                return subprocess.run(args, check=True)
            calls.append(args)
        with patch.object(env, "call", side_effect=simulated):
            run.baseline(digest)
            for path in markers:
                path.write_bytes(b"failed")
            run.baseline(digest, recover=True)
        for path in markers:
            self.assertEqual(path.read_bytes(), b'{"reviewed":true}')
        previous = next(run.path.glob("before-recovery-*"))
        self.assertEqual((previous / "project/plan.json").read_bytes(), b"failed")
        self.assertIn(("docker", "stop", "destination"), calls)
        self.assertIn(("docker", "start", "destination"), calls)

    def runtime(self, run, role):
        mounts = [{"Destination": dst, "Source": str(src), "RW": rw}
                  for dst, (src, rw) in run.mounts(role).items()]
        self.rows.append((role, run.name_for(role), run.owner, mounts))
        run.data["image"] = "sha256:pinned"
        run.data.setdefault("containers", {})[role] = role
        (run.runtime / role).mkdir()
        run.save()

    def host_command(self, run, command, *options):
        argv = [str(ENTRY), "--root", str(self.root), command, run.name, *options]
        with patch.object(env.sys, "argv", argv), patch.dict(os.environ, {"DOCKER_HOST": "unix:///docker.sock"}):
            os.environ.pop("DOCKER_CONTEXT", None)
            umask = os.umask(0o077)
            try:
                env.main()
            finally:
                os.umask(umask)

    def repeat_state(self, run):
        return json.loads((run.path / "state.json").read_text())

    def repeatable_run(self):
        self.args.mode = "preserve_remote"
        self.args.source_media = None
        run = self.ready_run()
        self.runtime(run, "destination")
        destination = run.runtime / "destination"
        backups = destination / "backups/default"
        backups.mkdir(parents=True)
        markers = {"postgres": b"prepared databases", "redis": b"prepared queue", "uploads/original": b"prepared media"}
        for name, contents in markers.items():
            path = destination / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(contents)
        (run.project / "mappings.xlsx").write_bytes(b"initial workbook")
        run.data["storage"] = {"destination": env.directory_id(destination)}
        run.save()
        native = backups / "fixture-v20261202000000.sql.gz"
        plan = json.dumps({"upload_policy": {"mode": "preserve_remote", "destination_has_local_uploads": False}})
        running = True

        def inspect(*args):
            if args[:8] == ("docker", "exec", "-u", "discourse", "destination", "psql", "-XAt", "-d"):
                self.assertTrue(running)
                self.assertEqual((destination / "postgres").read_bytes(), markers["postgres"])
                return json.dumps({"title": args[8], "topics": 1})
            return self.output(*args)

        def simulate(*args, **kwargs):
            nonlocal running
            if args[0] == "cp":
                return subprocess.run(args, check=True, **kwargs)
            self.commands.append(args)
            if args in (("docker", "stop", "destination"), ("docker", "start", "destination")):
                running = args[1] == "start"
                if running:
                    self.assertTrue(destination.is_dir())
                return
            self.assertTrue(running)
            if args == ("docker", "exec", "-u", "discourse", "destination", "touch", env.PROJECT + "/workflow.lock"):
                (run.project / "workflow.lock").touch()
            elif args[:3] == ("docker", "exec", "destination") and args[3] in ("sv", "sh"):
                pass  # Service controls and readiness probe.
            elif args[:7] == ("docker", "exec", "-u", "discourse", "destination", "sh", "-ec"):
                pass  # Mounted directories' permissions probe.
            elif args[:8] == ("docker", "exec", "-i", "-u", "discourse", "-w", "/var/www/discourse", "destination"):
                if args[10:13] == ("script/disco", "merge", "plan") and args[9] == "DISCOURSE_MERGE_HOST_WORKFLOW=1":
                    (run.project / "plan.json").write_text(plan)
                    (run.project / "preview.md").write_text("reviewed preview")
                elif args[-3] == "backup" and args[-1] == "--sql-only":
                    native.write_bytes(gzip.compress(b"verified rehearsal"))
                    kwargs["stdout"].write(f"Output file is in: /shared/backups/default/{native.name}\n")
                else:
                    raise AssertionError(args)
            else:
                raise AssertionError(args)

        self.patch("call", side_effect=simulate)
        self.patch("output", side_effect=inspect)
        self.host_command(run, "resume")
        (run.project / "mappings.xlsx").write_bytes(b"operator workbook edits")
        self.host_command(run, "plan")
        digest = env.file_hash(run.project / "plan.json")
        approval = ["--plan-sha256", digest, "--attempt", run.data["attempt"]]
        self.host_command(run, "snapshot", *approval)
        for name in markers:
            (destination / name).write_bytes(b"mutated storage")
        self.commands.clear()
        return run, destination, markers, native.name, approval

    def record_apply(self, run, status, digest):
        evidence = run.project / "runs/fixture"
        evidence.mkdir(parents=True)
        (evidence / "plan.json").write_bytes((run.project / "plan.json").read_bytes())
        (run.project / "active-run.json").write_text(json.dumps(dict(
            status=status, run_dir=env.PROJECT + "/runs/fixture", plan_sha256=digest)))
        if status == "verified":
            (evidence / "verification.json").write_text(json.dumps(dict(
                status="passed", evidence_sha256={"plan.json": digest})))
        return evidence

    def test_repeat_preview_prints_the_current_attempt_and_rejects_hash_only_approval(self):
        run, _, _, _, approval = self.repeatable_run()
        with patch.object(run, "show_command") as show:
            run.show_plan_review(approval[1])
        self.assertEqual(show.call_args.args[1:], ("continue", approval[:2], approval[2:]))
        with self.assertRaisesRegex(ValueError, "different attempt"):
            self.host_command(run, "continue", *approval[:2])

    def test_repeat_reset_resumes_after_first_rename_and_rejects_old_attempt_approval(self):
        run, destination, markers, name, approval = self.repeatable_run()
        evidence = self.record_apply(run, "verified", approval[1])
        self.host_command(run, "export")
        original = self.repeat_state(run)
        export = run.path / "exports" / name
        exported = export.read_bytes()
        self.assertEqual(gzip.decompress(exported), b"verified rehearsal")
        archive = run.path / "attempts" / approval[-1]
        rename = Path.rename

        def interrupt_staged_install(path, target):
            if path == archive / "new-destination" and target == destination:
                raise InterruptedError("stopped after first rename")
            return rename(path, target)

        with patch.object(Path, "rename", interrupt_staged_install):
            with self.assertRaisesRegex(InterruptedError, "stopped after first rename"):
                self.host_command(run, "reset", "--yes")
        self.assertFalse(destination.exists())
        pending = self.repeat_state(run)
        self.assertEqual(pending["attempt"], approval[-1])
        self.assertEqual(pending["reset"]["source_storage"], env.directory_id(archive / "destination"))
        self.assertEqual(pending["reset"]["staged_storage"], env.directory_id(archive / "new-destination"))
        self.commands.clear()
        for command, options in (("plan", []), ("apply", approval)):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "Complete the interrupted reset"):
                self.host_command(run, command, *options)
        self.assertEqual(self.commands, [])

        self.host_command(run, "reset", "--yes")
        restored = self.repeat_state(run)
        self.assertNotEqual(restored["attempt"], approval[-1])
        self.assertEqual(restored["storage"]["destination"], pending["reset"]["staged_storage"])
        self.assertEqual(restored["containers"], original["containers"])
        for key in ("reset", "preview", "reviewed_snapshot", "export"):
            self.assertNotIn(key, restored)
        for path, contents in markers.items():
            self.assertEqual((destination / path).read_bytes(), contents)
            self.assertEqual((archive / "destination" / path).read_bytes(), b"mutated storage")
        self.assertFalse((run.project / "active-run.json").exists())
        self.assertEqual((archive / "project/plan.json").read_bytes(), (evidence / "plan.json").read_bytes())
        self.assertEqual((archive / "project/preview.md").read_text(), "reviewed preview")
        self.assertTrue((archive / "project/active-run.json").is_file())
        self.assertEqual((run.project / "mappings.xlsx").read_bytes(), b"operator workbook edits")
        self.assertEqual(export.read_bytes(), exported)
        self.assertEqual(json.loads((archive / "export.json").read_text()), original["export"])
        self.assertEqual([args for args in self.commands if args[1] != "exec"], [
            ("docker", "stop", "destination"), ("docker", "start", "destination")])

        self.host_command(run, "plan")
        self.assertEqual(env.file_hash(run.project / "plan.json"), approval[1])
        self.host_command(run, "snapshot", *approval[:-1], restored["attempt"])
        self.commands.clear()
        with self.assertRaisesRegex(ValueError, "Approval is for a different attempt"):
            self.host_command(run, "apply", *approval)
        self.assertEqual(self.commands, [])

    def test_repeat_reset_requires_completed_verified_export(self):
        run, destination, _, name, approval = self.repeatable_run()
        self.record_apply(run, "verified", approval[1])
        returned = self.tmp / "updated.xlsx"
        returned.write_bytes(b"returned workbook")
        with self.assertRaisesRegex(ValueError, "before importing a returned workbook"):
            self.host_command(run, "import-workbook", str(returned))
        self.assertEqual((run.project / "mappings.xlsx").read_bytes(), b"operator workbook edits")
        # The native backup and its receipt exist, but publication did not finish.
        with patch.object(env.os, "link", side_effect=OSError("cannot publish")):
            with self.assertRaisesRegex(OSError, "cannot publish"):
                self.host_command(run, "export")
        before = self.repeat_state(run)
        self.assertEqual(before["export"]["name"], name)
        self.assertFalse(before["export"].get("complete"))
        self.commands.clear()
        with self.assertRaisesRegex(ValueError, "Finish the verified export before resetting"):
            self.host_command(run, "reset", "--yes")
        self.assertEqual(self.repeat_state(run), before)
        self.assertTrue((destination / "backups/default" / name).is_file())
        self.assertFalse((run.path / "attempts").exists())
        self.assertEqual(self.commands, [])
        self.host_command(run, "export")
        self.assertTrue(self.repeat_state(run)["export"]["complete"])
        self.assertEqual(self.commands, [])  # Reuses the completed native backup.

    def test_repeat_recover_failed_apply_resumes_after_readiness_failure(self):
        run, destination, markers, _, approval = self.repeatable_run()
        self.record_apply(run, "failed", approval[1])
        archive = run.path / "attempts" / approval[-1]
        with self.assertRaisesRegex(ValueError, "Recover the failed apply"):
            self.host_command(run, "reset", "--yes")
        with self.assertRaisesRegex(ValueError, "failed apply's reviewed plan SHA-256"):
            self.host_command(run, "recover", "--plan-sha256", "0" * 64, "--attempt", approval[-1], "--yes")
        call = env.call

        def fail_readiness(*args, **kwargs):
            if args[:5] == ("docker", "exec", "destination", "sh", "-ec") and "pg_isready" in args[-1]:
                raise subprocess.CalledProcessError(1, args)
            return call(*args, **kwargs)

        with patch.object(env, "call", side_effect=fail_readiness), self.assertRaises(subprocess.CalledProcessError):
            self.host_command(run, "recover", *approval, "--yes")
        pending = self.repeat_state(run)
        self.assertEqual(pending["reset"]["recover_plan"], approval[1])
        self.assertEqual(pending["attempt"], approval[-1])
        self.assertFalse((run.project / "active-run.json").exists())
        with self.assertRaisesRegex(ValueError, "Complete the interrupted reset"):
            self.host_command(run, "reset", "--yes")

        self.host_command(run, "recover", *approval, "--yes")
        restored = self.repeat_state(run)
        self.assertNotIn("reset", restored)
        self.assertNotEqual(restored["attempt"], approval[-1])
        self.assertEqual(env.directory_id(destination), pending["reset"]["staged_storage"])
        for path, contents in markers.items():
            self.assertEqual((destination / path).read_bytes(), contents)
            self.assertEqual((archive / "destination" / path).read_bytes(), b"mutated storage")
        state = json.loads((archive / "project/active-run.json").read_text())
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["plan_sha256"], approval[1])
        self.assertEqual((run.project / "mappings.xlsx").read_bytes(), b"operator workbook edits")

    def test_allocation_and_collisions(self):
        a = self.start()
        b = self.start()
        self.assertNotEqual(a.name, b.name)
        self.assertNotEqual(a.data["port"], b.data["port"])
        self.args.port = a.data["port"]
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.args.port = s.getsockname()[1]
            with self.assertRaises(OSError):
                self.start()
        self.args.port = 0
        self.tag = ("sha256:foreign", "")
        with self.assertRaisesRegex(ValueError, "occupied"):
            self.start()

    def test_bootstrap_uses_private_templates_and_a_single_pinned_image(self):
        self.args.plugin.append("https://plugins.example.test/org/demo.git@" + "c" * 40)
        a = self.start()
        launcher = self.args.launcher
        (launcher / "templates").mkdir()
        for name in env.TEMPLATES:
            (launcher / "templates" / f"{name}.template.yml").write_text("run: []")
        def bootstrap(*argv, **kwargs):
            self.assertEqual(argv[0], a.runtime / "launcher")
            self.assertEqual(argv[1:3], ("bootstrap", a.name))
            self.assertIn(f"--label {env.LABEL}={a.owner}", argv)
            self.tag = ("sha256:pinned", a.owner)
        with (a.path / ".lock").open("a") as lock, patch.object(env, "call", side_effect=bootstrap):
            a.lock_fd = lock.fileno()
            a.stage("bootstrap", a.build)
        cfg = json.loads((a.runtime / "containers" / (a.name + ".yml")).read_text())
        self.assertEqual(cfg["params"]["version"], self.args.revision)
        self.assertEqual(Path(cfg["volumes"][0]["volume"]["host"]), a.runtime / "seed")
        hook = cfg["hooks"]["after_code"][0]["exec"]
        self.assertEqual(hook["cd"], "$home/plugins")
        self.assertEqual(hook["cmd"], [
            f"git clone {MERGE_REPO}.git discourse-merge",
            f"git -C discourse-merge checkout --detach {MERGE_REV}",
            "git clone https://plugins.example.test/org/demo.git demo",
            "git -C demo checkout --detach " + "c" * 40,
        ])
        self.assertEqual(json.loads((a.path / "state.json").read_text())["image"], "sha256:pinned")
        self.assertFalse((launcher / "containers").exists())

    def test_deliverables_survive_retirement(self):
        a = self.start()
        backups = a.runtime / "destination/backups/default"
        backups.mkdir(parents=True)
        export = backups / "merged-v20260202000000.sql.gz"
        export.write_bytes(gzip.compress(b"merged"))
        with self.assertRaisesRegex(ValueError, "Move exported backup"):
            a.cleanup(True)
        retained = a.path / export.name
        export.rename(retained)
        workbook = a.project / "mappings.xlsx"
        workbook.write_bytes(b"reviewer's edits")
        a.data["done"].append("workbook")
        a.setup()
        a.cleanup(True)
        self.assertEqual(gzip.decompress(retained.read_bytes()), b"merged")
        self.assertEqual(workbook.read_bytes(), b"reviewer's edits")

    def test_partial_and_repeat_cleanup(self):
        a, b = self.start(), self.start()
        self.runtime(a, "source")
        self.runtime(b, "destination")
        # A stopped neighbor started from the run image can inherit its label.
        self.rows.append(("neighbor", "other", a.owner, []))
        self.tag = ("sha256:pinned", a.owner)
        workbook = a.project / "mappings.xlsx"
        workbook.write_bytes(b"reviewed")
        with contextlib.redirect_stdout(io.StringIO()) as preview:
            a.cleanup(False)
        self.assertIn("cleanup " + a.name, preview.getvalue())
        self.assertIn("--yes", preview.getvalue())
        self.assertNotIn("Cleaned " + a.name, preview.getvalue())
        self.assertTrue(a.runtime.exists())
        self.assertFalse(self.commands)
        with contextlib.redirect_stdout(io.StringIO()) as failed:
            with patch.object(env, "call", side_effect=subprocess.CalledProcessError(1, "docker")), self.assertRaises(subprocess.CalledProcessError):
                a.cleanup(True)
        self.assertNotIn("Cleaned " + a.name, failed.getvalue())
        self.assertFalse(json.loads((a.path / "state.json").read_text()).get("cleaned", False))
        with contextlib.redirect_stdout(io.StringIO()) as success:
            a.cleanup(True)
        self.assertIn("Cleaned " + a.name, success.getvalue())
        self.assertIn(str(a.project), success.getvalue())
        self.assertTrue(json.loads((a.path / "state.json").read_text())["cleaned"])
        first = self.commands.copy()
        a.cleanup(True)
        self.assertEqual(self.commands, first)
        self.assertEqual(workbook.read_bytes(), b"reviewed")
        self.assertFalse(a.runtime.exists())
        self.assertTrue(b.runtime.exists())
        self.assertEqual([r[0] for r in self.rows], ["destination", "neighbor"])
        self.assertTrue((self.media / "original").is_dir())
        self.assertEqual(gzip.decompress(Path(self.args.source).read_bytes()), b"source")

    def test_replaced_container_or_shared_storage_blocks_cleanup(self):
        a = self.start()
        self.runtime(a, "destination")
        row = self.rows[0]
        self.rows[0] = ("replaced", *row[1:])
        with self.assertRaisesRegex(ValueError, "identity changed"):
            a.cleanup(True)
        self.rows[0] = row
        row[-1][0]["Source"] = str(self.media)
        with self.assertRaisesRegex(ValueError, "Mounts changed"):
            a.cleanup(True)
        self.rows[:] = [("foreign", "neighbor", "", [{"Source": str(a.runtime / "source")}])]
        with self.assertRaisesRegex(ValueError, "neighbor still mounts"):
            a.cleanup(True)
        self.assertTrue(a.runtime.exists())
        self.assertFalse(self.commands)

    def test_restore_retry_discards_only_interrupted_role(self):
        a = self.start()
        self.runtime(a, "source")
        a.data.update(active="restore-source", done=["bootstrap"])
        # Stop at the next create, after the owned half-restored role was retired.
        with patch.object(a, "create", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            a.setup()
        self.assertEqual(self.commands, [("docker", "rm", "-f", "source")])
        self.assertFalse((a.runtime / "source").exists())
        state = json.loads((a.path / "state.json").read_text())
        self.assertEqual(state["active"], "restore-source")
        self.assertEqual(state["done"], ["bootstrap"])
        a.cleanup(True)
        self.assertTrue(a.project.is_dir())

    def test_space_and_replaced_paths(self):
        self.args.space_gib = 30
        with self.assertRaisesRegex(ValueError, "Insufficient space"):
            self.start()
        self.args.space_gib = 0
        a = self.start()
        a.runtime.rename(self.tmp / "original-runtime")
        a.runtime.symlink_to(self.media, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "replaced"):
            a.cleanup(True)
        self.assertTrue(self.media.exists())

    def test_stage_failure_and_changed_backup(self):
        a = self.start()
        Path(self.args.source).write_bytes(gzip.compress(b"changed"))
        with self.assertRaisesRegex(ValueError, "backup has changed"):
            (a.runtime / "source").mkdir()
            a.restore("source", "source")
        def migration_failure():
            raise subprocess.CalledProcessError(1, ["discourse", "restore"])
        with self.assertRaises(subprocess.CalledProcessError):
            a.stage("restore-source", migration_failure)
        self.assertEqual(a.data["done"], [])
        self.assertEqual(json.loads((a.path / "state.json").read_text())["active"], "restore-source")


if __name__ == "__main__":
    # The documented host test entry point also runs the read-only CLI suites.
    from inspection_test import InspectionTest
    from run_status_test import StatusTest

    unittest.main()
