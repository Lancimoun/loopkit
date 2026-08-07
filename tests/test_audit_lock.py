"""Contracts for the read-only auditor of LOOPKIT's canonical lease."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import audit_lock  # noqa: E402
import iteration_lock  # noqa: E402


LOG = (
    "# Loop Log\n\n"
    "## 2026-01-02 — Iteration 42 COMPLETE (shipped the thing)\n"
    "**shipped:** a thing\n"
    "**verified:** tests pass\n"
    "**learned:** a fact\n"
    "**kaizen (outcome-grounded):** evidence\n"
    "**queue:** next\n\n"
    "## 2026-01-01 — Iteration 41 COMPLETE (shipped another)\n"
    "**shipped:** another thing\n"
    "**verified:** tests pass\n"
    "**learned:** another fact\n"
    "**kaizen #1:** evidence\n"
    "**queue:** next\n"
)


def lock(iteration, owner="cron", pid=10032):
    record = iteration_lock.build_record(
        iteration=iteration,
        unit="audit fixture",
        repo="example/project",
        branch="feature/lock",
        owner=owner,
        pid=pid,
        checkpoint="ready",
        resume="finish",
        started="2026-01-01T00:00:00Z",
        lease_id="00000000-0000-4000-8000-000000000001",
    )
    return iteration_lock.serialize_record(record).decode("utf-8")


class OrphanDetection(unittest.TestCase):
    def test_fresh_or_old_completed_iteration_is_orphaned(self):
        for age in (0.1, 37.0):
            with self.subTest(age=age):
                problems, _ = audit_lock.audit(lock(42), LOG, age_hours=age)
                self.assertTrue(any("ORPHANED" in problem for problem in problems))

    def test_unfinished_iteration_is_clean(self):
        problems, _ = audit_lock.audit(lock(43), LOG, age_hours=0.2)
        self.assertEqual(problems, [])

    def test_heading_only_complete_is_incomplete_not_orphaned(self):
        heading_only = LOG + "\n## 2026-01-03 — Iteration 43 COMPLETE\n"
        problems, _ = audit_lock.audit(lock(43), heading_only, age_hours=0.1)
        self.assertTrue(any("INCOMPLETE" in problem for problem in problems))
        self.assertFalse(any("ORPHANED" in problem for problem in problems))

    def test_fenced_complete_example_does_not_end_a_real_lease(self):
        fenced = LOG + "\n~~~markdown\n" + (
            "## 2026-01-03 — Iteration 43 COMPLETE\n"
            "**shipped:** x\n**verified:** x\n**learned:** x\n"
            "**kaizen:** x\n**queue:** x\n~~~\n"
        )
        problems, _ = audit_lock.audit(lock(43), fenced, age_hours=0.1)
        self.assertEqual(problems, [])


class RefusesToGuess(unittest.TestCase):
    def test_old_unfinished_lock_is_advisory_not_failure(self):
        problems, notes = audit_lock.audit(lock(43), LOG, age_hours=37.0)
        self.assertEqual(problems, [])
        self.assertTrue(any("advisory" in note for note in notes))

    def test_pid_does_not_change_the_verdict(self):
        first = audit_lock.audit(lock(43, pid=1), LOG, age_hours=0.2)
        second = audit_lock.audit(lock(43, pid=99999), LOG, age_hours=0.2)
        self.assertEqual(first, second)


class Malformed(unittest.TestCase):
    def test_free_form_duplicate_unknown_and_missing_records_fail(self):
        canonical = lock(43)
        fixtures = [
            "iteration=43\nowner=cron\nstate=in_progress\n",
            canonical.replace("iteration=43\n", "iteration=43\niteration=44\n"),
            canonical.replace("resume=", "unknown=x\nresume="),
            canonical.replace("checkpoint=ready\n", ""),
        ]
        for fixture in fixtures:
            with self.subTest(fixture=fixture[-60:]):
                problems, _ = audit_lock.audit(fixture, LOG, age_hours=0.1)
                self.assertTrue(any("MALFORMED" in problem for problem in problems))

    def test_invalid_utf8_lock_fails_closed(self):
        problems, _ = audit_lock.audit(lock_bytes=b"\xff\xfe", log_text=LOG)
        self.assertTrue(any("MALFORMED" in problem for problem in problems))


class FilesystemFailures(unittest.TestCase):
    def test_existing_directory_lock_is_not_reported_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".iteration.lock").mkdir()
            (root / "LOG.md").write_text(LOG, encoding="utf-8")
            problems, _ = audit_lock.audit(
                lock_path=root / ".iteration.lock", log_path=root / "LOG.md"
            )
            self.assertTrue(any("UNREADABLE" in problem for problem in problems))

    def test_oversized_or_symlink_lock_is_not_reported_clean(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log_path = root / "LOG.md"
            log_path.write_text(LOG, encoding="utf-8")
            oversized = root / "oversized.lock"
            oversized.write_bytes(b"x" * (iteration_lock.MAX_LOCK_BYTES + 1))
            problems, _ = audit_lock.audit(lock_path=oversized, log_path=log_path)
            self.assertTrue(any("UNREADABLE" in problem for problem in problems))

            target, link = root / "target.lock", root / "link.lock"
            target.write_text(lock(43), encoding="utf-8")
            try:
                link.symlink_to(target)
            except OSError:
                return
            problems, _ = audit_lock.audit(lock_path=link, log_path=log_path)
            self.assertTrue(any("UNREADABLE" in problem for problem in problems))

    def test_invalid_utf8_log_is_unverifiable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".iteration.lock").write_text(lock(43), encoding="utf-8")
            (root / "LOG.md").write_bytes(b"\xff\xfe")
            problems, _ = audit_lock.audit(
                lock_path=root / ".iteration.lock", log_path=root / "LOG.md"
            )
            self.assertTrue(any("UNVERIFIABLE" in problem for problem in problems))

    def test_absent_lock_is_clear_even_when_log_is_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            problems, notes = audit_lock.audit(
                lock_path=root / ".iteration.lock", log_path=root / "LOG.md"
            )
            self.assertEqual(problems, [])
            self.assertTrue(any("no lock" in note for note in notes))

    def test_replacement_during_audit_is_reported_as_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock_path, log_path = root / ".iteration.lock", root / "LOG.md"
            lock_path.write_text(lock(42), encoding="utf-8")
            log_path.write_text(LOG, encoding="utf-8")

            def replace(_):
                lock_path.write_text(lock(43), encoding="utf-8")

            problems, _ = audit_lock.audit(
                lock_path=lock_path,
                log_path=log_path,
                _after_log_read=replace,
            )
            self.assertTrue(any("CHANGED" in problem for problem in problems))

    def test_cli_rejects_a_nonexistent_or_mistyped_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "not-a-loop"
            script = REPO / "tools" / "audit_lock.py"
            for args in ([str(missing)], [str(root)], ["--self-test"]):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [sys.executable, str(script), *args],
                        text=True,
                        capture_output=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


class SharedParser(unittest.TestCase):
    def test_auditor_and_writer_share_the_exact_parser(self):
        self.assertEqual(
            audit_lock.parse_lock(lock(43)), iteration_lock.parse_record(lock(43))
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
