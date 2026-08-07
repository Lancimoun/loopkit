"""Contracts for LOOPKIT's canonical iteration-lock writer.

The writer is the serialization boundary for every concurrent driver.  These
tests exercise the failure paths that prose cannot enforce: exclusive create,
strict bytes, immutable lease ownership, and release only after a real COMPLETE
scorecard.  Stdlib only; every path lives in a temporary directory.
"""

import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import uuid


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import iteration_lock  # noqa: E402
import audit_log  # noqa: E402


FIXED_TIME = "2026-08-07T05:12:50Z"
FIXED_LEASE = "00000000-0000-4000-8000-000000000001"


def values(**overrides):
    result = {
        "iteration": 7,
        "unit": "public serializer contract",
        "repo": "example/project",
        "branch": "feature/lock-writer",
        "owner": "primary",
        "pid": 1234,
        "checkpoint": "fixture ready",
        "resume": "finish the fixture",
        "started": FIXED_TIME,
        "lease_id": FIXED_LEASE,
    }
    result.update(overrides)
    return result


def complete_log(iteration=7):
    return (
        f"# Loop Log\n\n## 2026-08-07 — Iteration {iteration} COMPLETE (fixture)\n\n"
        "**shipped:** fixture\n\n**verified:** fixture\n\n"
        "**learned:** fixture\n\n**kaizen (outcome-grounded):** fixture\n\n"
        "**queue:**\n- next\n"
    )


class CanonicalBytes(unittest.TestCase):
    def test_round_trip_has_one_schema_and_strict_utf8_lf(self):
        record = iteration_lock.build_record(**values())
        payload = iteration_lock.serialize_record(record)
        self.assertEqual(tuple(record), iteration_lock.FIELD_ORDER)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertNotIn(b"\r", payload)
        self.assertEqual(iteration_lock.parse_record(payload.decode("utf-8")), record)

    def test_serialized_bytes_are_literal_and_reviewable(self):
        record = iteration_lock.build_record(**values())
        expected = (
            "lock_version=1\niteration=7\nunit=public serializer contract\n"
            "repo=example/project\nbranch=feature/lock-writer\nowner=primary\n"
            "pid=1234\nstarted=2026-08-07T05:12:50Z\nstate=in_progress\n"
            "lease_id=00000000-0000-4000-8000-000000000001\n"
            "checkpoint=fixture ready\nresume=finish the fixture\n"
        ).encode("utf-8")
        self.assertEqual(iteration_lock.serialize_record(record), expected)

    def test_duplicate_unknown_and_noncanonical_records_fail(self):
        text = iteration_lock.serialize_record(
            iteration_lock.build_record(**values())
        ).decode("utf-8")
        fixtures = [
            text.replace("iteration=7\n", "iteration=7\niteration=8\n"),
            text.replace("resume=", "unknown=x\nresume="),
            text.replace("state=in_progress", "state=done"),
            text.replace(FIXED_TIME, "2026-08-07 05:12:50"),
            text.replace(FIXED_LEASE, "not-a-uuid"),
            text.rstrip("\n"),
        ]
        for fixture in fixtures:
            with self.subTest(fixture=fixture[-80:]):
                with self.assertRaises(iteration_lock.LockValidationError):
                    iteration_lock.parse_record(fixture)


class ExclusiveAcquire(unittest.TestCase):
    def test_two_simultaneous_acquires_have_exactly_one_winner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".iteration.lock"
            barrier = threading.Barrier(2)
            outcomes = []

            def contender(owner):
                barrier.wait()
                try:
                    iteration_lock.acquire(
                        path,
                        **values(owner=owner, lease_id=str(uuid.uuid4())),
                    )
                    outcomes.append("won")
                except iteration_lock.LockBusyError:
                    outcomes.append("busy")

            threads = [
                threading.Thread(target=contender, args=("primary",)),
                threading.Thread(target=contender, args=("secondary",)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(sorted(outcomes), ["busy", "won"])

    def test_two_processes_have_exactly_one_winner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / ".iteration.lock"
            script = (
                "import sys, uuid; from pathlib import Path; "
                f"sys.path.insert(0, {str(REPO / 'tools')!r}); import iteration_lock; "
                "p=Path(sys.argv[1]); "
                "v=dict(iteration=7, unit='process race', repo='example/project', "
                "branch='feature/lock', owner=sys.argv[2], pid=1, checkpoint='ready', "
                "resume='finish', lease_id=str(uuid.uuid4())); "
                "\ntry: iteration_lock.acquire(p, **v); print('won')"
                "\nexcept iteration_lock.LockBusyError: print('busy')"
            )
            processes = [
                subprocess.Popen(
                    [sys.executable, "-c", script, str(path), owner],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for owner in ("primary", "secondary")
            ]
            outputs = []
            for process in processes:
                stdout, stderr = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, stderr)
                outputs.append(stdout.strip())
            self.assertEqual(sorted(outputs), ["busy", "won"])

    def test_existing_old_or_malformed_lock_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, seed in (("old", None), ("malformed", b"iteration=7\n")):
                with self.subTest(name=name):
                    path = Path(directory) / f"{name}.lock"
                    if seed is None:
                        iteration_lock.acquire(path, **values())
                        os.utime(path, (1_600_000_000, 1_600_000_000))
                    else:
                        path.write_bytes(seed)
                    before = path.read_bytes(), path.stat().st_mtime_ns
                    with self.assertRaises(iteration_lock.LockBusyError):
                        iteration_lock.acquire(path, **values(lease_id=str(uuid.uuid4())))
                    self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_directory_collision_and_invalid_utf8_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            collision = root / "directory.lock"
            collision.mkdir()
            with self.assertRaises(iteration_lock.LockBusyError):
                iteration_lock.acquire(collision, **values())

            malformed = root / "invalid-utf8.lock"
            malformed.write_bytes(b"\xff\xfe")
            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.read_status(malformed)

            oversized = root / "oversized.lock"
            oversized.write_bytes(b"x" * (iteration_lock.MAX_LOCK_BYTES + 1))
            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.read_status(oversized)

    def test_symlink_lock_is_never_treated_as_a_real_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target, link = root / "target.lock", root / "link.lock"
            target.write_bytes(
                iteration_lock.serialize_record(iteration_lock.build_record(**values()))
            )
            try:
                link.symlink_to(target)
            except OSError as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.read_status(link)

    def test_invalid_input_touches_nothing_and_partial_write_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            invalid = root / "invalid.lock"
            with self.assertRaises(iteration_lock.LockValidationError):
                iteration_lock.acquire(invalid, **values(unit="two\nlines"))
            self.assertFalse(os.path.lexists(invalid))

            partial = root / "partial.lock"

            def fail(fd, payload):
                os.write(fd, payload[:12])
                raise OSError("injected write failure")

            with self.assertRaises(iteration_lock.LockIOError):
                iteration_lock.acquire(partial, _writer=fail, **values())
            self.assertEqual(partial.stat().st_size, 12)
            with self.assertRaises(iteration_lock.LockBusyError):
                iteration_lock.acquire(partial, **values())


class LeasedRelease(unittest.TestCase):
    def test_wrong_tuple_and_premature_release_preserve_the_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            record = iteration_lock.acquire(path, **values())
            log.write_text("# Loop Log\n", encoding="utf-8")
            before = path.read_bytes(), path.stat().st_mtime_ns
            attempts = [
                dict(iteration=8, owner="primary", lease_id=record["lease_id"]),
                dict(iteration=7, owner="secondary", lease_id=record["lease_id"]),
                dict(iteration=7, owner="primary", lease_id=str(uuid.uuid4())),
                dict(iteration=7, owner="primary", lease_id=record["lease_id"]),
            ]
            for attempt in attempts:
                with self.assertRaises(iteration_lock.LockOwnershipError):
                    iteration_lock.release(path, log_path=log, **attempt)
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_mentions_fields_and_fenced_examples_cannot_fake_completion(self):
        fixtures = [
            "Queue: finish Iteration 7 COMPLETE someday.\n",
            "## 2026-08-07 — Iteration 7 COMPLETE (heading only)\n",
            "```markdown\n" + complete_log() + "```\n",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, text in enumerate(fixtures):
                path, log = root / f"{index}.lock", root / f"{index}.md"
                record = iteration_lock.acquire(path, **values())
                log.write_text(text, encoding="utf-8")
                with self.assertRaises(iteration_lock.LockOwnershipError):
                    iteration_lock.release(
                        path,
                        log_path=log,
                        iteration=7,
                        owner="primary",
                        lease_id=record["lease_id"],
                    )
                self.assertTrue(path.exists())

    def test_blank_and_commented_fields_cannot_fake_completion(self):
        fixtures = [
            complete_log().replace("**verified:** fixture", "**verified:**   "),
            complete_log().replace(
                "**verified:** fixture", "<!-- **verified:** fixture -->"
            ),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, text in enumerate(fixtures):
                path, log = root / f"blank-{index}.lock", root / f"blank-{index}.md"
                record = iteration_lock.acquire(path, **values())
                log.write_text(text, encoding="utf-8")
                with self.assertRaises(iteration_lock.LockOwnershipError):
                    iteration_lock.release(
                        path,
                        log_path=log,
                        iteration=7,
                        owner="primary",
                        lease_id=record["lease_id"],
                    )
                self.assertTrue(path.exists())

    def test_invalid_utf8_log_preserves_the_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            record = iteration_lock.acquire(path, **values())
            log.write_bytes(b"\xff\xfe")
            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.release(
                    path,
                    log_path=log,
                    iteration=7,
                    owner="primary",
                    lease_id=record["lease_id"],
                )
            self.assertTrue(path.exists())

    def test_noncanonical_iteration_markers_never_complete_history(self):
        fixtures = [
            complete_log(iteration="9" * 5000),
            complete_log(iteration="٧"),
            complete_log(iteration="0007"),
            complete_log(iteration="0"),
        ]
        for fixture in fixtures:
            with self.subTest(size=len(fixture)):
                self.assertEqual(iteration_lock.completed_iterations(fixture), set())
                self.assertEqual(iteration_lock.completed_scorecards(fixture), set())

    def test_exact_completed_lease_releases_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            record = iteration_lock.acquire(path, **values())
            installed_template = (REPO / "template" / "LOG.template.md").read_text(
                encoding="utf-8"
            )
            log.write_text(installed_template + "\n" + complete_log(), encoding="utf-8")
            released = iteration_lock.release(
                path,
                log_path=log,
                iteration=7,
                owner="primary",
                lease_id=record["lease_id"],
            )
            self.assertEqual(released, record)
            self.assertFalse(path.exists())
            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.release(
                    path,
                    log_path=log,
                    iteration=7,
                    owner="primary",
                    lease_id=record["lease_id"],
                )

    def test_fresh_log_template_can_close_its_first_iteration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            template = (REPO / "template" / "LOG.template.md").read_text(
                encoding="utf-8"
            )
            log.write_text(template, encoding="utf-8")
            args = [
                "acquire", "--iteration", "1", "--unit", "first unit",
                "--repo", "example/project", "--branch", "feature/lock",
                "--owner", "primary", "--pid", "1",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    iteration_lock.cli(args, lock_path=path, log_path=log), 0
                )
            record = iteration_lock.read_status(path)
            completed = template + "\n" + complete_log(iteration=1)
            log.write_text(completed, encoding="utf-8")
            self.assertEqual(audit_log.audit(completed), [])
            iteration_lock.release(
                path,
                log_path=log,
                iteration=1,
                owner="primary",
                lease_id=record["lease_id"],
            )
            self.assertFalse(path.exists())

    def test_replacement_between_verification_and_unlink_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            record = iteration_lock.acquire(path, **values())
            log.write_text(complete_log(), encoding="utf-8")
            replacement = iteration_lock.serialize_record(
                iteration_lock.build_record(
                    **values(iteration=8, lease_id=str(uuid.uuid4()))
                )
            )

            def replace(current):
                current.write_bytes(replacement)

            with self.assertRaises(iteration_lock.LockOwnershipError):
                iteration_lock.release(
                    path,
                    log_path=log,
                    iteration=7,
                    owner="primary",
                    lease_id=record["lease_id"],
                    _before_unlink=replace,
                )
            self.assertEqual(path.read_bytes(), replacement)


class CliContract(unittest.TestCase):
    def test_status_carries_the_full_resume_tuple_and_exit_codes_are_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            log.write_text("# Loop Log\n", encoding="utf-8")
            base = [
                "acquire", "--iteration", "7", "--unit", "cli contract",
                "--repo", "example/project", "--branch", "feature/lock",
                "--owner", "primary", "--pid", "1",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(iteration_lock.cli(base, lock_path=path, log_path=log), 0)
                self.assertEqual(iteration_lock.cli(base, lock_path=path, log_path=log), 3)
            record = iteration_lock.read_status(path)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    iteration_lock.cli(["status"], lock_path=path, log_path=log),
                    3,
                )
            for field in iteration_lock.FIELD_ORDER:
                self.assertIn(f"{field}={record[field]}", output.getvalue())

    def test_clear_status_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            log.write_text("# Loop Log\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    iteration_lock.cli(["status"], lock_path=path, log_path=log), 0
                )
            self.assertIn("CLEAR", output.getvalue())
            self.assertFalse(os.path.lexists(path))

    def test_every_advertised_exit_code_is_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "LOG.md"
            log.write_text("# Loop Log\n", encoding="utf-8")
            base = [
                "acquire", "--iteration", "7", "--unit", "exit codes",
                "--repo", "example/project", "--branch", "feature/lock",
                "--owner", "primary", "--pid", "1",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            invalid = base.copy()
            invalid[2] = "9" * 5000
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    iteration_lock.cli(
                        invalid, lock_path=root / "invalid.lock", log_path=log
                    ),
                    iteration_lock.EXIT_USAGE,
                )
                self.assertEqual(
                    iteration_lock.cli(
                        base,
                        lock_path=root / "missing" / ".iteration.lock",
                        log_path=log,
                    ),
                    iteration_lock.EXIT_IO,
                )

    def test_cli_refuses_to_reuse_a_completed_iteration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            log.write_text(complete_log(), encoding="utf-8")
            args = [
                "acquire", "--iteration", "7", "--unit", "reuse",
                "--repo", "example/project", "--branch", "feature/lock",
                "--owner", "primary", "--pid", "1",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    iteration_lock.cli(args, lock_path=path, log_path=log), 4
                )
            self.assertFalse(os.path.lexists(path))

    def test_cli_rolls_back_if_iteration_completes_during_acquire(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, log = root / ".iteration.lock", root / "LOG.md"
            log.write_text("# Loop Log\n", encoding="utf-8")
            args = [
                "acquire", "--iteration", "7", "--unit", "handoff race",
                "--repo", "example/project", "--branch", "feature/lock",
                "--owner", "secondary", "--pid", "2",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            real_acquire = iteration_lock.acquire

            def completion_before_create(*call_args, **call_kwargs):
                log.write_text(complete_log(), encoding="utf-8")
                return real_acquire(*call_args, **call_kwargs)

            with mock.patch.object(
                iteration_lock, "acquire", side_effect=completion_before_create
            ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    iteration_lock.cli(args, lock_path=path, log_path=log),
                    iteration_lock.EXIT_REFUSED,
                )
            self.assertFalse(os.path.lexists(path))

    def test_copied_bundle_works_from_an_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            loop = root / "hub with spaces ☃" / "LOOP"
            elsewhere = root / "elsewhere"
            loop.mkdir(parents=True)
            elsewhere.mkdir()
            for name in ("iteration_lock.py", "audit_lock.py", "audit_log.py"):
                shutil.copy2(REPO / "tools" / name, loop / name)
            log = loop / "LOG.md"
            log.write_text("# Loop Log\n", encoding="utf-8")
            writer = loop / "iteration_lock.py"
            acquire_args = [
                sys.executable, str(writer), "acquire", "--iteration", "7",
                "--unit", "installed contract", "--repo", "example/project",
                "--branch", "feature/lock", "--owner", "primary", "--pid", "1",
                "--checkpoint", "ready", "--resume", "finish",
            ]
            acquired = subprocess.run(
                acquire_args,
                cwd=elsewhere,
                env={**os.environ, "PYTHONIOENCODING": "ascii"},
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(acquired.returncode, 0, acquired.stderr)
            self.assertTrue((loop / ".iteration.lock").is_file())
            lease = iteration_lock.read_status(loop / ".iteration.lock")["lease_id"]

            held = subprocess.run(
                [sys.executable, str(loop / "audit_lock.py")],
                cwd=elsewhere,
                env={**os.environ, "PYTHONIOENCODING": "ascii"},
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(held.returncode, 0, held.stdout + held.stderr)
            status = subprocess.run(
                [sys.executable, str(writer), "status"],
                cwd=elsewhere,
                env={**os.environ, "PYTHONIOENCODING": "ascii"},
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(status.returncode, 3, status.stdout + status.stderr)

            template = (REPO / "template" / "LOG.template.md").read_text(
                encoding="utf-8"
            )
            log.write_text(template + "\n" + complete_log(), encoding="utf-8")
            released = subprocess.run(
                [
                    sys.executable, str(writer), "release", "--iteration", "7",
                    "--owner", "primary", "--lease-id", lease,
                ],
                cwd=elsewhere,
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(released.returncode, 0, released.stdout + released.stderr)
            self.assertFalse(os.path.lexists(loop / ".iteration.lock"))
            audited = subprocess.run(
                [sys.executable, str(loop / "audit_log.py")],
                cwd=elsewhere,
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(audited.returncode, 0, audited.stdout + audited.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
