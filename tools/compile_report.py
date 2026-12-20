#!/usr/bin/env python3
"""Summarize a Gradle/javac compile log for the 26.4 SRC workflow.

--annotation  print one GitHub Actions ::error:: line with the totals, the first
              error per file, and the log tail.
--markdown    print a Markdown section for GITHUB_STEP_SUMMARY.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

JAVAC_RE = re.compile(r"^(?P<file>[^\s:][^:]*\.java):(?P<line>\d+): error: (?P<msg>.*)$")
KEY_MARKERS = (
    " FAILURE", "What went wrong", "Execution failed", "Could not resolve",
    "Caused by", "OutOfMemory", "e: file", "BUILD FAILED",
)
MAX_FILES = 15


def shorten(path: str) -> str:
    marker = "game/src/main/java/"
    index = path.find(marker)
    if index >= 0:
        return path[index:]
    return path


def analyze(text: str):
    lines = text.splitlines()
    total = 0
    first_by_file: "OrderedDict[str, str]" = OrderedDict()
    per_file: Counter[str] = Counter()
    for line in lines:
        match = JAVAC_RE.match(line)
        if match:
            total += 1
            name = shorten(match.group("file"))
            per_file[name] += 1
            first_by_file.setdefault(name, f"{match.group('line')}: {match.group('msg')}")
        elif line.startswith("e: file"):
            total += 1
            name = shorten(line[:160])
            per_file[name] += 1
            first_by_file.setdefault(name, line[:240])
    return lines, total, first_by_file, per_file


def annotation(text: str) -> str:
    lines, total, first_by_file, per_file = analyze(text)
    if total:
        items = list(first_by_file.items())
        shown = " | ".join(
            f"{name} ({per_file[name]}x): {first_by_file[name]}" for name, _ in items[:MAX_FILES]
        )
        more = len(items) - MAX_FILES
        head = f"{total} javac error lines in {len(items)} files. First error per file: {shown}"
        if more > 0:
            head += f" | ... and {more} more files"
    else:
        key = [l for l in lines if any(k in l for k in KEY_MARKERS)][:20]
        head = "no javac error lines found; key log lines: " + " | ".join(key)
    tail = " | ".join(lines[-15:])
    msg = (head + " || TAIL: " + tail).replace("%", "%25").replace("\r", "")
    return "::error title=Compile failed (diagnostic)::" + msg[:30000]


def markdown(text: str) -> str:
    lines, total, first_by_file, per_file = analyze(text)
    out = ["### Compile log summary", ""]
    if total:
        out.append(f"- {total} javac error lines in {len(first_by_file)} files")
        out.append("")
        out.append("| File | Errors | First error |")
        out.append("| --- | ---: | --- |")
        for name in list(first_by_file)[:40]:
            first = first_by_file[name].replace("|", "\\|")
            out.append(f"| `{name}` | {per_file[name]} | {first} |")
        if len(first_by_file) > 40:
            out.append("")
            out.append(f"... and {len(first_by_file) - 40} more files (full log in the artifact).")
    else:
        out.append("- No javac error lines found; last 40 log lines:")
        out.append("")
        out.append("```")
        out.extend(lines[-40:])
        out.append("```")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--annotation", action="store_true")
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args()
    text = args.log.read_text(errors="replace") if args.log.exists() else ""
    if args.annotation:
        print(annotation(text))
    if args.markdown:
        print(markdown(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
