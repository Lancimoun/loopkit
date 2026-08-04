"""Prose that names code must name code that exists.

Why this exists
---------------
Every other auditor in a loop checks *numbers*: test counts, commit SHAs, tallies,
reachable URLs. Numbers get checked because checking them is obvious. So the
claims that survive longest unexamined are the ones that merely **look** verified.

The incident this generalises: a loop's fleet dashboard described a library's four
states as ``FRESH`` / ``LATE`` / ``SILENT`` / ``NEVER_RAN``. Three of the four did
not exist — the real names were ``OK`` / ``STALE`` / ``FAILING`` / ``NEVER_RAN``.
They were plausible names for that kind of library, written from an idea of what
it *should* be called rather than read out of the source. Every gate stayed green
for thirteen iterations, because no gate compared prose to code.

Backticks are a claim about provenance. They say *this was copied from the
source*, and that appearance is the whole reason nobody re-checks it.

The rule that makes it trustworthy
----------------------------------
**A mention is not a definition.** The first version of this checker searched raw
text, so a fabricated name counted as real the moment any file mentioned it —
including the very test written to guard against it. Evidence that can be
satisfied by the sentence denying a claim is not evidence. Identifiers are
therefore resolved against the **AST**: a name must be assigned, or be a function
or class, somewhere in the repository.

Deliberately narrow
-------------------
Only shapes that are unambiguously code are examined — ``UPPER_SNAKE``,
``a_call()``, ``dotted.attr``, and file paths. A bare word in backticks is
ordinary prose emphasis and is never flagged. Provider vocabulary (``SUCCESS``,
``FAILED``) and common acronyms are excluded by name. A noisy auditor gets
ignored, and an ignored auditor is worse than none.

Usage
-----
    python tools/audit_prose_claims.py DOC.md --repo PATH
    python tools/audit_prose_claims.py --selftest
"""

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

IDENT = re.compile(
    r"`([\w./-]+\.(?:py|ya?ml|json|toml|cfg|ini)"      # a path or file
    r"|[A-Z][A-Z0-9_]{2,}"                              # UPPER_SNAKE constant
    r"|[a-z_][a-z0-9_]*\(\)"                            # a call
    r"|[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)`"            # dotted.attribute
)

FILENAME = re.compile(r"^[\w./-]+\.(py|ya?ml|json|toml|cfg|ini)$")

# UPPER-shaped tokens that are English or infrastructure vocabulary rather than
# identifiers. Every entry here was added because a real run reported it, not in
# anticipation — an exclusion list written from imagination is how a checker
# quietly stops checking.
NOT_CODE = frozenset({
    "NOT", "AND", "THE", "ALL", "NEW", "OLD", "RED", "YES", "MIT", "API", "CI",
    "HTTP", "HTTPS", "JSON", "HTML", "CSS", "SQL", "AST", "URL", "PDF", "PNG",
    "README", "TODO", "WIP", "LIVE", "PASS", "FAIL", "OK", "SHA", "UUID", "RAG",
    "SUCCESS", "FAILED", "REMOVED", "DEPLOYING", "CRASHED", "SKIPPED", "QUEUED",
})


def defined_names(source):
    """Names a Python source actually DEFINES: assignments, functions, classes."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    def bound(target, into):
        """Names a single assignment target binds, unpacking as deep as it goes.

        Tuple unpacking is not an edge case — it is how constant blocks are
        conventionally written:

            PASSED, FAILED, BLOCKED = "PASSED", "FAILED", "BLOCKED"

        The first version only looked at `ast.Name` targets, so every constant
        declared that way read as undefined. Run against the repository that
        ships this file, it reported two of its own real state names as
        fabrications. A checker that cannot see a common declaration form does
        not report "unknown" — it reports a false accusation, which is the more
        expensive direction.
        """
        if isinstance(target, ast.Name):
            into.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                bound(element, into)
        elif isinstance(target, ast.Starred):
            bound(target.value, into)

    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                bound(target, out)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            bound(node.target, out)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            bound(node.target, out)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            bound(node.optional_vars, out)
    return out


def scan_repo(repo):
    """(text, relative-paths, defined-names) for a repository.

    Prefers `git ls-files` so untracked scratch files cannot vouch for a claim,
    and falls back to a filesystem walk when the path is not a git repository.
    """
    root = Path(repo)
    paths = None
    try:
        p = subprocess.run(["git", "-C", str(root), "ls-files"],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if p.returncode == 0:
            paths = [x for x in p.stdout.splitlines() if x]
    except OSError:
        paths = None
    if paths is None:
        paths = [str(f.relative_to(root)).replace("\\", "/")
                 for f in root.rglob("*") if f.is_file()]

    blob, defined = [], set()
    for rel in paths:
        f = root / rel
        if f.suffix.lower() in (".png", ".jpg", ".ico", ".pdf", ".woff", ".woff2"):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        blob.append(text)
        if f.suffix == ".py":
            defined |= defined_names(text)
    return "\n".join(blob), paths, defined


def identifiers(text):
    """Backticked tokens confidently shaped like code."""
    return [t for t in IDENT.findall(text)
            if not (t.isupper() and t.replace("_", "").isalnum() and t in NOT_CODE)]


def audit(doc_text, repo_scan):
    """Identifiers the document claims that the repository does not define."""
    blob, paths, defined = repo_scan
    problems = []
    for token in identifiers(doc_text):
        bare = token.rstrip("()")
        if FILENAME.match(bare):
            # A path claim: its name lives in the file list, never in the file's
            # own contents. `verdict.py` does not appear inside verdict.py.
            if not any(p == bare or p.endswith("/" + bare) for p in paths):
                problems.append(token)
        elif bare.isupper() or token.endswith("()"):
            if bare not in defined:
                problems.append(token)
        elif bare not in blob:
            problems.append(token)
    return problems


def _selftest():
    print("=== audit_prose_claims self-test ===")
    bad = 0

    def check(name, cond):
        nonlocal bad
        bad += not cond
        print(f"  {'ok  ' if cond else 'FAIL'} {name}")

    body = ("STATE_OK = 'ok'\n"
            "def judge(x):\n    return STATE_OK\n"
            "# FRESH is only mentioned in this comment\n")
    scan = (body, ["pkg/verdict.py", "README.md"], defined_names(body))

    check("a defined constant passes", audit("uses `STATE_OK`", scan) == [])
    check("a defined function passes", audit("call `judge()`", scan) == [])
    check("an invented constant is caught", audit("the `FRESH` state", scan) == ["FRESH"])
    check("an invented call is caught", audit("call `nope()`", scan) == ["nope()"])

    # The rule that makes it worth trusting.
    check("a name that is only MENTIONED is not accepted as defined",
          audit("`FRESH` appears in a comment", scan) == ["FRESH"])

    # Files resolve by path, not by contents.
    check("a real file resolves via the path list", audit("see `pkg/verdict.py`", scan) == [])
    check("a missing file is caught", audit("see `pkg/gone.py`", scan) == ["pkg/gone.py"])

    # Usability: prose must not be flagged, or nobody keeps the checker.
    check("plain prose in backticks is ignored",
          audit("the `MIT` licence and its `API`, over `HTTP`", scan) == [])
    check("a provider status is not code", audit("reported `SUCCESS`", scan) == [])

    check("an empty document is clean", audit("", scan) == [])

    # The regression found by running this against its own repository: constants
    # declared by tuple unpacking were invisible, so two real state names were
    # reported as fabrications.
    unpacked = "PASSED, FAILED, BLOCKED = 'PASSED', 'FAILED', 'BLOCKED'\n"
    tuple_scan = (unpacked, ["tools/graph.py"], defined_names(unpacked))
    check("constants declared by tuple unpacking are seen as defined",
          audit("states `PASSED`, `FAILED` and `BLOCKED`", tuple_scan) == [])
    check("...and an invented one beside them is still caught",
          audit("state `GHOSTED`", tuple_scan) == ["GHOSTED"])
    print()
    print("  all pass" if not bad else f"  {bad} FAILED")
    return 1 if bad else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("document", nargs="?", help="markdown/text file to audit")
    parser.add_argument("--repo", default=".", help="repository the document describes")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.selftest:
        return _selftest()
    if not args.document:
        parser.error("a document is required (or --selftest)")

    doc = Path(args.document)
    problems = audit(doc.read_text(encoding="utf-8", errors="replace"), scan_repo(args.repo))
    print(f"=== prose-claim audit: {doc.name} against {args.repo} ===")
    if not problems:
        print("  PASS - every backticked identifier exists in the code.")
        return 0
    for token in problems:
        print(f"  FAIL: `{token}` is named here but not defined in the repository")
    print(f"\n{len(problems)} unverifiable identifier(s). Backticks claim the name "
          f"was copied from the source; write it from there, not from memory.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
