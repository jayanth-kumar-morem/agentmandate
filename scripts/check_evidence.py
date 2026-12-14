#!/usr/bin/env python3
"""Check that every QNX console / build line quoted in the docs is verbatim in docs/evidence/.

Quoted evidence is, by convention:
  - every non-blank line inside a ```console fence  -> must occur in docs/evidence/console-*.log
  - every non-blank line inside a ```build fence    -> must occur in docs/evidence/build-*.log
  - every inline `code span` that starts with a console tag ([armgate], [armsim], [logger],
    [tooluser, [planner, [startup], [am-boot], AM-SELFTEST) -> console-*.log
"Occurs" means: the quoted text (trailing blanks removed) is a substring of one log line after
CR and terminal escape sequences are stripped from the log. Also fails if a doc still holds a
"FILL AFTER" / "FILL:" placeholder or if no evidence is quoted at all.

usage: scripts/check_evidence.py [-q]     exit 0 all found, 1 otherwise. Stdlib only.
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCS = ["README.md", "DEMO.md", "devpost.md"]
EVID = REPO / "docs" / "evidence"
TAGS = ("[armgate]", "[armsim]", "[logger]", "[tooluser", "[planner", "[startup]", "[am-boot]", "AM-SELFTEST")
ANSI = re.compile(r"\x1b(\[[0-9;?]*[A-Za-z]|[A-Za-z])")


def log_lines(pattern: str) -> list[str]:
    out = []
    for p in sorted(EVID.glob(pattern)):
        text = p.read_bytes().decode("utf-8", "replace").replace("\r", "")
        out += [ANSI.sub("", ln) for ln in text.split("\n")]
    return out


def quotes(text: str):
    """yield (kind, line_no, quoted_text)"""
    kind, indent = None, 0
    for i, line in enumerate(text.split("\n"), 1):
        fence = re.match(r"^(\s*)```(\w*)\s*$", line)
        if fence:
            if kind is None:
                kind = fence.group(2) if fence.group(2) in ("console", "build") else "other"
                indent = len(fence.group(1))      # fences inside list items are indented
            else:
                kind = None
            continue
        if kind in ("console", "build"):
            if line.strip():
                body = line[indent:] if line[:indent].strip() == "" else line
                yield kind, i, body.rstrip()
        elif kind is None:
            for span in re.findall(r"`([^`\n]+)`", line):
                if span.startswith(TAGS):
                    yield "console", i, span.rstrip()


def main() -> int:
    quiet = "-q" in sys.argv[1:]
    logs = {"console": log_lines("console-*.log"), "build": log_lines("build-*.log")}
    if not logs["console"] or not logs["build"]:
        print(f"check_evidence: no console-*.log / build-*.log in {EVID}")
        return 1
    found = missing = 0
    problems = []
    for doc in DOCS:
        text = (REPO / doc).read_text(encoding="utf-8")
        for m in re.finditer(r"FILL AFTER|FILL:", text):
            problems.append(f"{doc}:{text[:m.start()].count(chr(10)) + 1}: placeholder left")
        for kind, ln, q in quotes(text):
            ok = any(q in l for l in logs[kind])
            found += ok
            missing += not ok
            if not ok or not quiet:
                print(f"{'FOUND  ' if ok else 'MISSING'} {doc}:{ln} [{kind}] {q}")
    for p in problems:
        print("PLACEHOLDER " + p)
    print(f"check_evidence: {found} quoted lines found verbatim, {missing} missing, "
          f"{len(problems)} placeholders left")
    return 0 if found and not missing and not problems else 1


if __name__ == "__main__":
    sys.exit(main())
