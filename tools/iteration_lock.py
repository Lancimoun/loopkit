"""Own the concurrency-lock schema, atomic acquisition, and leased release.

The loop used to tell every driver to "create ``.iteration.lock`` atomically"
while leaving the spelling of that file to the driver.  That is not a protocol:
one malformed free-form write can make every later fire guess whether work is in
progress.  This module is the single writer for the lock.

Normal use after copying this file into a hub's ``LOOP/`` directory (PowerShell)::

    python LOOP/iteration_lock.py acquire --iteration 1 --unit "..." `
      --repo hub --branch main --owner codex --pid $PID `
      --checkpoint "..." --resume "..."

The command prints a random ``lease_id``.  Retain that value and, only after the
matching ``YYYY-MM-DD — Iteration N COMPLETE`` scorecard (or the same-month
range form ``YYYY-MM-DD/DD — ...``) is in the sibling ``LOG.md``, release with::

    python LOOP/iteration_lock.py release --iteration 1 --owner codex `
      --lease-id <value-returned-by-acquire>

Acquisition is one exclusive create (``O_CREAT | O_EXCL``).  It has no force,
overwrite, age, PID-liveness, or stale-steal path.  Release fails closed unless
the canonical file still has the exact iteration, owner, and lease that acquired
it and the LOG proves the iteration complete.  A recorded PID is diagnostic
context only; this module never queries process liveness.

Exit codes: 0 success/clear; 2 invalid input; 3 held/collision; 4 safe release or
schema refusal; 5 filesystem failure.  ``--selftest`` uses only temporary locks.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import stat
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


LOOP = Path(__file__).resolve().parent
LOCK = LOOP / ".iteration.lock"
LOG = LOOP / "LOG.md"

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_BUSY = 3
EXIT_REFUSED = 4
EXIT_IO = 5

LOCK_VERSION = "1"
FIELD_ORDER = (
    "lock_version",
    "iteration",
    "unit",
    "repo",
    "branch",
    "owner",
    "pid",
    "started",
    "state",
    "lease_id",
    "checkpoint",
    "resume",
)
TEXT_LIMITS = {
    "unit": 400,
    "repo": 520,
    "branch": 255,
    "owner": 64,
    "checkpoint": 1200,
    "resume": 2000,
}
MAX_LOCK_BYTES = 8192
MAX_DECIMAL_DIGITS = 20
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
COMPLETE_RE = re.compile(
    r"^##\s+[0-9]{4}-[0-9]{2}-[0-9]{2}(?:/[0-9]{2})?\s+\N{EM DASH}\s+"
    r"Iteration\s+([1-9][0-9]{0,19})\s+COMPLETE\b",
    re.MULTILINE,
)
SCORECARD_FIELDS = {
    "shipped": re.compile(r"^\*\*shipped:\*\*[ \t]*(.*)$", re.MULTILINE),
    "verified": re.compile(r"^\*\*verified:\*\*[ \t]*(.*)$", re.MULTILINE),
    "learned": re.compile(r"^\*\*learned:\*\*[ \t]*(.*)$", re.MULTILINE),
    "kaizen": re.compile(
        r"^\*\*kaizen(?:\s+#[0-9]+|\s+\(outcome-grounded\))?:\*\*[ \t]*(.*)$",
        re.MULTILINE,
    ),
    "queue": re.compile(r"^\*\*queue:\*\*[ \t]*(.*)$", re.MULTILINE),
}
FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
HTML_COMMENT_RE = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
FIELD_BOUNDARY_RE = re.compile(r"^(?:\*\*[^\n*]+:\*\*|##\s+)", re.MULTILINE)


class LockProtocolError(Exception):
    """Base class for failures with stable CLI meaning."""


class LockValidationError(LockProtocolError):
    """A caller value or on-disk record is not canonical."""


class LockBusyError(LockProtocolError):
    """Exclusive creation lost to an existing path."""


class LockOwnershipError(LockProtocolError):
    """Release cannot prove it owns the exact current lease."""


class LockIOError(LockProtocolError):
    """The filesystem could not complete a safe operation."""


def _line_value(name: str, value: object, limit: int) -> str:
    value = str(value)
    if not value or value != value.strip():
        raise LockValidationError(f"{name} must be non-empty with no surrounding whitespace")
    if len(value) > limit:
        raise LockValidationError(f"{name} exceeds {limit} characters")
    if not value.isprintable():
        raise LockValidationError(f"{name} must be one printable line (no control characters)")
    return value


def _positive_decimal(name: str, value: object) -> str:
    raw = str(value)
    if (
        not raw.isascii()
        or not raw.isdigit()
        or len(raw) > MAX_DECIMAL_DIGITS
        or not raw.strip("0")
    ):
        raise LockValidationError(f"{name} must be a positive decimal integer")
    return raw.lstrip("0")


def _utc_timestamp(value: str) -> str:
    value = _line_value("started", value, 20)
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise LockValidationError("started must be canonical UTC YYYY-MM-DDTHH:MM:SSZ") from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise LockValidationError("started must be canonical UTC YYYY-MM-DDTHH:MM:SSZ")
    return value


def _lease(value: str) -> str:
    value = _line_value("lease_id", value, 36)
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise LockValidationError("lease_id must be a canonical UUIDv4") from exc
    if parsed.version != 4 or str(parsed) != value:
        raise LockValidationError("lease_id must be a canonical UUIDv4")
    return value


def visible_markdown(markdown: str) -> str:
    """Remove fenced examples and HTML comments before reading scorecards."""
    visible: list[str] = []
    fence: tuple[str, int] | None = None
    for line in markdown.splitlines(keepends=True):
        match = FENCE_RE.match(line)
        if fence is None and match:
            marker = match.group(1)
            fence = (marker[0], len(marker))
            visible.append("\n" if line.endswith(("\n", "\r")) else "")
            continue
        if fence is not None:
            if match:
                marker = match.group(1)
                remainder = line[match.end() :].strip()
                if marker[0] == fence[0] and len(marker) >= fence[1] and not remainder:
                    fence = None
            visible.append("\n" if line.endswith(("\n", "\r")) else "")
            continue
        visible.append(line)
    visible_text = "".join(visible)
    return HTML_COMMENT_RE.sub(
        lambda match: "\n" * match.group(0).count("\n"), visible_text
    )


def completed_iterations(log_text: str) -> set[int]:
    """Return iteration numbers in canonical dated COMPLETE headings."""
    return {int(number) for number in COMPLETE_RE.findall(visible_markdown(log_text))}


def completed_scorecards(log_text: str) -> set[int]:
    """Return dated COMPLETE headings with five present, nonblank fields."""
    log_text = visible_markdown(log_text)
    complete: set[int] = set()
    for match in COMPLETE_RE.finditer(log_text):
        next_heading = re.search(r"^##\s+", log_text[match.end() :], re.MULTILINE)
        end = match.end() + next_heading.start() if next_heading else len(log_text)
        block = log_text[match.end() : end]
        if all(_scorecard_field_has_content(block, pattern) for pattern in SCORECARD_FIELDS.values()):
            complete.add(int(match.group(1)))
    return complete


def _scorecard_field_has_content(block: str, pattern: re.Pattern[str]) -> bool:
    """A marker is evidence only when it owns real inline or following content."""
    match = pattern.search(block)
    if match is None:
        return False
    if match.group(1).strip():
        return True
    following = block[match.end() :]
    boundary = FIELD_BOUNDARY_RE.search(following)
    if boundary:
        following = following[: boundary.start()]
    return any(line.strip().lstrip("-* ").strip() for line in following.splitlines())


def validate_record(fields: dict[str, str]) -> dict[str, str]:
    """Validate and return a canonical copy in the one allowed field order."""
    if tuple(fields) != FIELD_ORDER:
        missing = [name for name in FIELD_ORDER if name not in fields]
        extra = [name for name in fields if name not in FIELD_ORDER]
        detail = []
        if missing:
            detail.append("missing=" + ",".join(missing))
        if extra:
            detail.append("unknown=" + ",".join(extra))
        if not detail:
            detail.append("fields are out of canonical order")
        raise LockValidationError("lock schema mismatch (" + "; ".join(detail) + ")")

    canonical: dict[str, str] = {}
    if str(fields["lock_version"]) != LOCK_VERSION:
        raise LockValidationError(f"lock_version must be {LOCK_VERSION}")
    canonical["lock_version"] = LOCK_VERSION
    canonical["iteration"] = _positive_decimal("iteration", fields["iteration"])

    for name in ("unit", "repo", "branch"):
        canonical[name] = _line_value(name, fields[name], TEXT_LIMITS[name])

    owner = _line_value("owner", fields["owner"], TEXT_LIMITS["owner"])
    if not OWNER_RE.fullmatch(owner):
        raise LockValidationError("owner may contain only letters, digits, dot, underscore, and hyphen")
    canonical["owner"] = owner
    canonical["pid"] = _positive_decimal("pid", fields["pid"])
    canonical["started"] = _utc_timestamp(fields["started"])

    if fields["state"] != "in_progress":
        raise LockValidationError("state must be in_progress")
    canonical["state"] = "in_progress"
    canonical["lease_id"] = _lease(fields["lease_id"])

    for name in ("checkpoint", "resume"):
        canonical[name] = _line_value(name, fields[name], TEXT_LIMITS[name])
    return canonical


def build_record(
    *,
    iteration: object,
    unit: object,
    repo: object,
    branch: object,
    owner: object,
    pid: object,
    checkpoint: object,
    resume: object,
    started: str | None = None,
    lease_id: str | None = None,
) -> dict[str, str]:
    """Build the record; callers supply values, never schema or generated fields."""
    started = started or datetime.now(timezone.utc).replace(microsecond=0).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    lease_id = lease_id or str(uuid.uuid4())
    fields = {
        "lock_version": LOCK_VERSION,
        "iteration": str(iteration),
        "unit": str(unit),
        "repo": str(repo),
        "branch": str(branch),
        "owner": str(owner),
        "pid": str(pid),
        "started": started,
        "state": "in_progress",
        "lease_id": lease_id,
        "checkpoint": str(checkpoint),
        "resume": str(resume),
    }
    return validate_record(fields)


def serialize_record(fields: dict[str, str]) -> bytes:
    """Return the sole canonical UTF-8 representation, including final newline."""
    canonical = validate_record(fields)
    payload = ("\n".join(f"{name}={canonical[name]}" for name in FIELD_ORDER) + "\n").encode(
        "utf-8"
    )
    if len(payload) > MAX_LOCK_BYTES:
        raise LockValidationError(f"serialized lock exceeds {MAX_LOCK_BYTES} bytes")
    return payload


def parse_record(text: str) -> dict[str, str]:
    """Strictly parse a canonical v1 record; ambiguity is a hard refusal."""
    if not text or not text.endswith("\n") or "\r" in text:
        raise LockValidationError("lock must be LF-delimited and end with one newline")
    if len(text.encode("utf-8")) > MAX_LOCK_BYTES:
        raise LockValidationError(f"lock exceeds {MAX_LOCK_BYTES} bytes")

    fields: dict[str, str] = {}
    keys: list[str] = []
    for line in text[:-1].split("\n"):
        if not line or "=" not in line:
            raise LockValidationError("each lock line must be non-empty key=value")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise LockValidationError(f"invalid lock key: {key!r}")
        if key in fields:
            raise LockValidationError(f"duplicate lock key: {key}")
        fields[key] = value
        keys.append(key)

    if tuple(keys) != FIELD_ORDER:
        # validate_record supplies useful missing/unknown/order detail.
        return validate_record(fields)
    canonical = validate_record(fields)
    if serialize_record(canonical).decode("utf-8") != text:
        raise LockValidationError("lock is not in canonical serialized form")
    return canonical


def _write_all(fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    written = 0
    while written < len(payload):
        count = os.write(fd, view[written:])
        if count <= 0:
            raise OSError("short write while creating lock")
        written += count
    os.fsync(fd)


def acquire(path: Path = LOCK, *, _writer=None, **values: object) -> dict[str, str]:
    """Validate first, then exclusively create ``path`` without a pre-check race."""
    path = Path(path)
    fields = build_record(**values)
    payload = serialize_record(fields)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY

    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise LockBusyError(f"lock already exists: {path}") from exc
    except OSError as exc:
        # Windows reports an existing directory/some reparse points as
        # PermissionError rather than FileExistsError.  This check classifies an
        # already-present path *after* the exclusive create failed; it is never
        # used to decide whether creation is safe.
        if os.path.lexists(path):
            raise LockBusyError(f"lock path already exists and was not replaced: {path}") from exc
        raise LockIOError(f"cannot exclusively create {path}: {exc}") from exc

    try:
        (_writer or _write_all)(fd, payload)
    except Exception as exc:
        # Fail closed.  An empty/partial lock still excludes a second writer and
        # audit_lock reports it as malformed; deleting after an uncertain write
        # would reopen the race this guard exists to prevent.
        raise LockIOError(
            f"exclusive create succeeded but the record write failed; {path} remains fail-closed: {exc}"
        ) from exc
    finally:
        os.close(fd)
    return fields


def _fingerprint(stat_result) -> tuple[int, int, int, int, int]:
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


def _snapshot(path: Path) -> tuple[bytes, tuple[int, int, int, int, int]]:
    """Read one bounded regular-file snapshot through one descriptor."""
    path = Path(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        path_before = path.lstat()
        if not stat.S_ISREG(path_before.st_mode):
            raise LockOwnershipError("lock path is not a regular file; nothing was released")
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise LockOwnershipError("lock does not exist; nothing was released") from exc
    except LockOwnershipError:
        raise
    except OSError as exc:
        raise LockIOError(f"cannot read lock safely: {exc}") from exc

    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise LockOwnershipError("opened lock is not a regular file; nothing was released")
        payload = bytearray()
        while len(payload) <= MAX_LOCK_BYTES:
            chunk = os.read(fd, min(4096, MAX_LOCK_BYTES + 1 - len(payload)))
            if not chunk:
                break
            payload.extend(chunk)
        after = os.fstat(fd)
    except LockOwnershipError:
        raise
    except OSError as exc:
        raise LockIOError(f"cannot read lock safely: {exc}") from exc
    finally:
        os.close(fd)

    if len(payload) > MAX_LOCK_BYTES:
        raise LockOwnershipError(
            f"lock exceeds {MAX_LOCK_BYTES} bytes; nothing was released"
        )
    try:
        path_after = path.lstat()
    except OSError as exc:
        raise LockOwnershipError(
            "lock path changed while it was being read; nothing was released"
        ) from exc

    first = _fingerprint(before)
    path_identity = lambda item: (item.st_dev, item.st_ino)
    if (
        first != _fingerprint(after)
        or path_identity(before) != path_identity(path_before)
        or path_identity(before) != path_identity(path_after)
    ):
        raise LockOwnershipError("lock changed while it was being read; nothing was released")
    return bytes(payload), first


def read_status(path: Path = LOCK) -> dict[str, str] | None:
    """Return the canonical current record, or None when no path exists."""
    path = Path(path)
    try:
        payload, _ = _snapshot(path)
    except LockOwnershipError:
        if not os.path.lexists(path):
            return None
        raise
    try:
        text = payload.decode("utf-8", errors="strict")
        return parse_record(text)
    except (UnicodeDecodeError, LockValidationError) as exc:
        raise LockOwnershipError(f"current lock is not canonical: {exc}") from exc


def release(
    path: Path = LOCK,
    *,
    log_path: Path = LOG,
    iteration: object,
    owner: object,
    lease_id: object,
    _before_unlink=None,
) -> dict[str, str]:
    """Remove only the exact lease, only after its COMPLETE scorecard exists.

    Portable path APIs do not offer compare-and-unlink.  The second byte/identity
    snapshot narrows the final window; safety across that last syscall relies on
    the protocol's stronger rule that no actor replaces or removes a live lock
    outside this CLI.  A conforming acquire cannot replace it because O_EXCL wins.
    """
    path = Path(path)
    expected_iteration = _positive_decimal("iteration", iteration)
    expected_owner = _line_value("owner", owner, TEXT_LIMITS["owner"])
    if not OWNER_RE.fullmatch(expected_owner):
        raise LockValidationError("owner may contain only letters, digits, dot, underscore, and hyphen")
    expected_lease = _lease(str(lease_id))

    payload, identity = _snapshot(path)
    try:
        record = parse_record(payload.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, LockValidationError) as exc:
        raise LockOwnershipError(f"current lock is not canonical; nothing was released: {exc}") from exc

    expected = (expected_iteration, expected_owner, expected_lease)
    actual = (record["iteration"], record["owner"], record["lease_id"])
    if actual != expected:
        raise LockOwnershipError(
            "lease mismatch; nothing was released "
            f"(expected iteration={expected_iteration}, owner={expected_owner}, lease_id={expected_lease})"
        )

    try:
        log_text = Path(log_path).read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeError) as exc:
        raise LockOwnershipError(f"cannot prove completion from {log_path}; nothing was released: {exc}") from exc
    if int(expected_iteration) not in completed_scorecards(log_text):
        raise LockOwnershipError(
            f"LOG has no canonical `Iteration {expected_iteration} COMPLETE` scorecard "
            "with shipped/verified/learned/kaizen/queue; nothing was released"
        )

    if _before_unlink is not None:
        _before_unlink(path)

    current_payload, current_identity = _snapshot(path)
    if current_payload != payload or current_identity != identity:
        raise LockOwnershipError("lock changed after ownership was verified; nothing was released")

    try:
        path.unlink()
    except FileNotFoundError as exc:
        raise LockOwnershipError("lock vanished before release; success cannot be claimed") from exc
    except OSError as exc:
        raise LockIOError(f"cannot remove verified lock: {exc}") from exc
    return record


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    take = sub.add_parser("acquire", help="exclusively create the canonical real lock")
    take.add_argument("--iteration", required=True)
    take.add_argument("--unit", required=True)
    take.add_argument("--repo", required=True)
    take.add_argument("--branch", required=True)
    take.add_argument("--owner", required=True)
    take.add_argument("--pid", required=True)
    take.add_argument("--checkpoint", required=True)
    take.add_argument("--resume", required=True)

    drop = sub.add_parser("release", help="release the exact completed lease")
    drop.add_argument("--iteration", required=True)
    drop.add_argument("--owner", required=True)
    drop.add_argument("--lease-id", required=True)

    sub.add_parser("status", help="read the canonical lock without changing it")
    return parser


def cli(argv: list[str], *, lock_path: Path = LOCK, log_path: Path = LOG) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "acquire":
            try:
                log_text = Path(log_path).read_text(encoding="utf-8", errors="strict")
            except (OSError, UnicodeError) as exc:
                raise LockOwnershipError(
                    f"cannot prove iteration availability from {log_path}; no lock was created: {exc}"
                ) from exc
            if int(_positive_decimal("iteration", args.iteration)) in completed_scorecards(log_text):
                raise LockOwnershipError(
                    f"Iteration {args.iteration} already has a canonical COMPLETE scorecard; "
                    "refusing to reuse finished history"
                )
            record = acquire(
                lock_path,
                iteration=args.iteration,
                unit=args.unit,
                repo=args.repo,
                branch=args.branch,
                owner=args.owner,
                pid=args.pid,
                checkpoint=args.checkpoint,
                resume=args.resume,
            )
            # The pre-create LOG read prevents ordinary history reuse, while
            # this post-create read closes the handoff race: another owner may
            # have appended COMPLETE and released after our first read but
            # before our O_EXCL create.  In that case, remove only the exact
            # lease we just created through the normal verified release path.
            try:
                current_log = Path(log_path).read_text(
                    encoding="utf-8", errors="strict"
                )
            except (OSError, UnicodeError) as exc:
                raise LockOwnershipError(
                    f"cannot revalidate iteration availability from {log_path}; "
                    f"the new canonical lease remains fail-closed: {exc}"
                ) from exc
            if int(record["iteration"]) in completed_scorecards(current_log):
                try:
                    release(
                        lock_path,
                        log_path=log_path,
                        iteration=record["iteration"],
                        owner=record["owner"],
                        lease_id=record["lease_id"],
                    )
                except LockProtocolError as exc:
                    raise LockOwnershipError(
                        "iteration became complete during acquisition, but the "
                        f"exact new lease could not be rolled back safely: {exc}"
                    ) from exc
                raise LockOwnershipError(
                    f"Iteration {record['iteration']} became COMPLETE during "
                    "acquisition; the exact new lease was rolled back"
                )
            print(
                f"ACQUIRED iteration={record['iteration']} owner={record['owner']} "
                f"lease_id={record['lease_id']}"
            )
            print(f"path={lock_path}")
            return EXIT_OK

        if args.command == "release":
            record = release(
                lock_path,
                log_path=log_path,
                iteration=args.iteration,
                owner=args.owner,
                lease_id=args.lease_id,
            )
            print(
                f"RELEASED iteration={record['iteration']} owner={record['owner']} "
                f"lease_id={record['lease_id']}"
            )
            return EXIT_OK

        record = read_status(lock_path)
        if record is None:
            print(f"CLEAR no lock at {lock_path}")
            return EXIT_OK
        print("HELD canonical iteration lease (resume values follow)")
        for name in FIELD_ORDER:
            print(f"{name}={record[name]}")
        return EXIT_BUSY
    except LockBusyError as exc:
        print(f"BUSY: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except LockValidationError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except LockOwnershipError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except LockIOError as exc:
        print(f"IO ERROR: {exc}", file=sys.stderr)
        return EXIT_IO



def selftest() -> int:
    """Exercise the public protocol without touching a real hub."""
    failures: list[str] = []

    def check(label, condition):
        if condition:
            print(f"  PASS {label}")
        else:
            failures.append(label)
            print(f"  FAIL {label}")

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / ".iteration.lock"
        log = root / "LOG.md"
        values = dict(
            iteration=1,
            unit="self-test",
            repo="example/project",
            branch="feature/lock",
            owner="selftest",
            pid=os.getpid(),
            checkpoint="fixture ready",
            resume="finish fixture",
        )
        record = acquire(path, **values)
        check("exclusive acquire creates a canonical lease", read_status(path) == record)
        try:
            acquire(path, **values)
        except LockBusyError:
            check("a second writer loses atomically", True)
        else:
            check("a second writer loses atomically", False)

        log.write_text("# Loop Log\n", encoding="utf-8")
        try:
            release(
                path,
                log_path=log,
                iteration=1,
                owner="selftest",
                lease_id=record["lease_id"],
            )
        except LockOwnershipError:
            check("release refuses an unfinished iteration", path.exists())
        else:
            check("release refuses an unfinished iteration", False)

        log.write_text(
            "# Loop Log\n\n"
            "## 2026-01-01 — Iteration 1 COMPLETE (self-test)\n"
            "**shipped:** fixture\n\n"
            "**verified:** fixture\n\n"
            "**learned:** fixture\n\n"
            "**kaizen #1:** fixture\n\n"
            "**queue:**\n- next\n",
            encoding="utf-8",
        )
        released = release(
            path,
            log_path=log,
            iteration=1,
            owner="selftest",
            lease_id=record["lease_id"],
        )
        check("the exact completed lease releases once", released == record and not path.exists())

    if failures:
        print(f"\n{len(failures)} self-test contract(s) failed")
        return 1
    print("\nAll iteration-lock self-tests passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--selftest"]:
        return selftest()
    return cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
