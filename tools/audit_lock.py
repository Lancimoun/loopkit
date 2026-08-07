"""Audit LOOPKIT's canonical concurrency lease without changing it.

The sibling iteration_lock.py is the only normal writer. This auditor uses that
same strict parser and the same completed-scorecard predicate, so it cannot
declare a lock orphaned when the writer would still refuse to release it.

Usage:
    python LOOP/audit_lock.py                 # installed beside LOG.md
    python tools/audit_lock.py path/to/LOOP   # audit an explicit hub
    python LOOP/audit_lock.py --selftest

Age is advisory only. A PID is diagnostic only. The tool never deletes,
renames, repairs, quarantines, or steals a lock.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

from iteration_lock import (
    LockValidationError,
    MAX_LOCK_BYTES,
    build_record,
    completed_iterations,
    completed_scorecards,
    parse_record,
    serialize_record,
)


LOOP = Path(__file__).resolve().parent
LOCK_NAME = ".iteration.lock"
LOG_NAME = "LOG.md"
LOCK = LOOP / LOCK_NAME
LOG = LOOP / LOG_NAME
ADVISORY_AGE_HOURS = 2.0


def parse_lock(text: str) -> dict[str, str]:
    """Parse only the canonical v1 record; ambiguous legacy text fails closed."""
    return parse_record(text)


def _fingerprint(stat_result) -> tuple[int, int, int, int, int]:
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


def _stable_bytes(path: Path) -> tuple[bytes, tuple[int, int, int, int, int]]:
    """Read one bounded regular-file snapshot through one descriptor."""
    path_before = path.lstat()
    if not stat.S_ISREG(path_before.st_mode):
        raise OSError(f"{path} is not a regular file")
    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise OSError(f"{path} is not a regular file")
        payload = bytearray()
        while len(payload) <= MAX_LOCK_BYTES:
            chunk = os.read(fd, min(4096, MAX_LOCK_BYTES + 1 - len(payload)))
            if not chunk:
                break
            payload.extend(chunk)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if len(payload) > MAX_LOCK_BYTES:
        raise OSError(f"{path} exceeds {MAX_LOCK_BYTES} bytes")
    path_after = path.lstat()
    identity = _fingerprint(before)
    path_identity = lambda item: (item.st_dev, item.st_ino)
    if (
        identity != _fingerprint(after)
        or path_identity(before) != path_identity(path_before)
        or path_identity(before) != path_identity(path_after)
    ):
        raise OSError(f"{path} changed while it was being audited")
    return bytes(payload), identity


def audit(
    lock_text: str | None = None,
    log_text: str | None = None,
    age_hours: float | None = None,
    lock_bytes: bytes | None = None,
    *,
    lock_path: Path = LOCK,
    log_path: Path = LOG,
    _after_log_read=None,
) -> tuple[list[str], list[str]]:
    """Return (problems, notes). Empty problems means the guard is coherent."""
    if lock_text is not None and lock_bytes is not None:
        raise ValueError("inject lock_text or lock_bytes, not both")

    lock_path = Path(lock_path)
    log_path = Path(log_path)
    notes: list[str] = []
    original_snapshot = None

    if lock_text is None and lock_bytes is None:
        if not os.path.lexists(lock_path):
            return [], ["no lock present — no iteration claims to be mid-flight"]
        try:
            lock_bytes, identity = _stable_bytes(lock_path)
            original_snapshot = (lock_bytes, identity)
            age_hours = (time.time() - identity[3] / 1_000_000_000) / 3600.0
        except OSError as exc:
            return [f"UNREADABLE: lock exists but cannot be read safely: {exc}"], notes

    if lock_bytes is not None:
        try:
            lock_text = lock_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            return [f"MALFORMED: lock is not strict UTF-8: {exc}"], notes

    if log_text is None:
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as exc:
            return [f"UNVERIFIABLE: cannot read strict UTF-8 LOG at {log_path}: {exc}"], notes

    if original_snapshot is not None:
        if _after_log_read is not None:
            _after_log_read(lock_path)
        try:
            current_snapshot = _stable_bytes(lock_path)
        except OSError as exc:
            return [f"CHANGED: lock changed during audit; rerun from fresh state: {exc}"], notes
        if current_snapshot != original_snapshot:
            return ["CHANGED: lock was replaced during audit; rerun from fresh state"], notes

    try:
        fields = parse_lock(lock_text or "")
    except LockValidationError as exc:
        return [f"MALFORMED: canonical lock schema violation: {exc}"], notes

    number = int(fields["iteration"])
    age_hours = 0.0 if age_hours is None else age_hours
    releasable = completed_scorecards(log_text)
    headings = completed_iterations(log_text)

    if number in releasable:
        return [
            f"ORPHANED: iteration {number} (owner={fields['owner']}, "
            f"lease_id={fields['lease_id']}) has a canonical COMPLETE scorecard. "
            "The exact owner must release this lease; the auditor will not remove it."
        ], notes

    if number in headings:
        return [
            f"INCOMPLETE: LOG has an Iteration {number} COMPLETE heading but its "
            "shipped/verified/learned/kaizen/queue scorecard is missing or blank. "
            "Release is correctly refused; finish or correct the scorecard."
        ], notes

    if age_hours >= ADVISORY_AGE_HOURS:
        notes.append(
            f"advisory: lock for iteration {number} is {age_hours:.1f}h old and the "
            "iteration is not complete. It may be long-running or abandoned; verify "
            "recent commits/session/file activity. PID alone is not authoritative."
        )
    else:
        notes.append(
            f"lock held for iteration {number} ({age_hours:.1f}h old) — work is in progress"
        )
    return [], notes


def selftest() -> int:
    """Prove live, orphaned, malformed, and clear directions in a temp hub."""
    failures: list[str] = []
    record = build_record(
        iteration=1,
        unit="self-test",
        repo="example/project",
        branch="feature/lock",
        owner="selftest",
        pid=1,
        checkpoint="ready",
        resume="finish",
        started="2026-01-01T00:00:00Z",
        lease_id="00000000-0000-4000-8000-000000000001",
    )
    payload = serialize_record(record)
    unfinished = "# Loop Log\n"
    completed = (
        "# Loop Log\n\n## 2026-01-01 — Iteration 1 COMPLETE\n"
        "**shipped:** fixture\n**verified:** fixture\n**learned:** fixture\n"
        "**kaizen (outcome-grounded):** fixture\n**queue:** next\n"
    )

    def check(label: str, condition: bool) -> None:
        print(f"  {'PASS' if condition else 'FAIL'} {label}")
        if not condition:
            failures.append(label)

    check(
        "canonical unfinished lease is coherent",
        audit(lock_bytes=payload, log_text=unfinished)[0] == [],
    )
    check(
        "canonical completed lease is orphaned",
        any("ORPHANED" in p for p in audit(lock_bytes=payload, log_text=completed)[0]),
    )
    check(
        "malformed bytes fail closed",
        any("MALFORMED" in p for p in audit(lock_bytes=b"iteration=1\n", log_text=unfinished)[0]),
    )
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        check(
            "absent lock is clear",
            audit(lock_path=root / LOCK_NAME, log_path=root / LOG_NAME)[0] == [],
        )

    if failures:
        print(f"\n{len(failures)} concurrency-audit self-test(s) failed")
        return 1
    print("\nAll concurrency-audit self-tests passed.")
    return 0


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("loop_dir", nargs="?", type=Path, default=LOOP)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv[1:])
    if args.selftest:
        if args.loop_dir != LOOP:
            parser.error("--selftest does not accept LOOP_DIR")
        return selftest()

    loop_dir = args.loop_dir
    if not loop_dir.is_dir():
        print(f"invalid LOOP_DIR (directory does not exist): {loop_dir}", file=sys.stderr)
        return 2
    lock_path = loop_dir / LOCK_NAME
    log_path = loop_dir / LOG_NAME
    if not log_path.is_file():
        print(
            f"invalid LOOP_DIR (regular {LOG_NAME} is missing): {loop_dir}",
            file=sys.stderr,
        )
        return 2
    problems, notes = audit(lock_path=lock_path, log_path=log_path)
    print("=== concurrency-guard audit ===")
    for note in notes:
        print("  ", note)
    if problems:
        for problem in problems:
            print("  FAIL:", problem)
        return 1
    if os.path.lexists(lock_path):
        print("  PASS — canonical lease and LOG agree that work remains in progress.")
    else:
        print("  PASS — no lock is holding the guard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
