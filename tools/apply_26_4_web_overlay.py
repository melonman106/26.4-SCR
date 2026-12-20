#!/usr/bin/env python3
"""Apply the curated 26.4 web/TeaVM overlay to a created project-26.4 tree.

The ported client patch bundle covers the game module.  The browser backend in
platform-teavm and the standalone HTML tooling come from the 26.2 project
skeleton, so they need the 26.4 renderpearl API port and the 26.4 dependency
pins as a separate overlay after ``create-dev``.

The archive contains ``manifest.json`` with SHA-256 digests for every file and a
list of paths to delete.  Any mismatch stops the build.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path


def log(message: str) -> None:
    print(f"[web-overlay {__import__('time').strftime('%H:%M:%S')}] {message}", flush=True)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="created project-26.4 directory")
    parser.add_argument("--archive", type=Path, required=True, help="curated overlay zip")
    args = parser.parse_args()

    project = args.project
    if not project.is_dir():
        raise SystemExit(f"ERROR: project directory does not exist: {project}")
    if not args.archive.is_file():
        raise SystemExit(f"ERROR: overlay archive does not exist: {args.archive}")

    with zipfile.ZipFile(args.archive) as archive:
        try:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        except KeyError as exc:
            raise SystemExit("ERROR: overlay archive has no manifest.json") from exc
        files = manifest.get("files", {})
        deletes = manifest.get("delete", [])
        if not files:
            raise SystemExit("ERROR: overlay manifest has no files")

        for relative, expected in sorted(files.items()):
            try:
                data = archive.read(relative)
            except KeyError as exc:
                raise SystemExit(f"ERROR: overlay file missing from archive: {relative}") from exc
            actual = sha256(data)
            if actual != expected:
                raise SystemExit(f"ERROR: overlay SHA-256 mismatch for {relative}: {actual} != {expected}")

        written = 0
        for relative, expected in sorted(files.items()):
            target = project / Path(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(relative))
            written += 1

        removed = 0
        for relative in deletes:
            target = project / Path(*relative.split("/"))
            if target.is_file():
                target.unlink()
                removed += 1
            elif target.is_dir():
                raise SystemExit(f"ERROR: overlay delete target is a directory, not a file: {relative}")
            parent = target.parent
            while parent != project and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent

    log(f"wrote {written} files and removed {removed} obsolete files in {project}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
