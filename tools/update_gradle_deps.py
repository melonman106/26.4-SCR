#!/usr/bin/env python3
"""Rewrite the vanilla dependency block in game/build.gradle.kts for a version JSON.

The 26.2 skeleton's ``game/build.gradle.kts`` lists the official 26.2 library
set.  Decompiled 26.4 source needs the 26.4 library set.  This script rebuilds
the dependency lines from Mojang's launcher version JSON (the one from
piston-meta, not the small ``version.json`` inside client.jar) using the same
layout as the 26.2 skeleton:
  - implementation for plain jars and the Linux x86_64 Netty epoll jar
  - runtimeOnly for ``natives-linux`` classifier jars
  - compileOnly for annotations/TeaVM/ObjC bridges
OSX and Windows only entries (from the library ``rules``) are skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

COMPILE_ONLY_EXTRA = [
    "org.jetbrains:annotations:26.0.2",
    "org.teavm:teavm-interop:0.13.1",
    "org.teavm:teavm-jso:0.13.1",
    "org.teavm:teavm-jso-apis:0.13.1",
    "ca.weblite:java-objc-bridge:1.1",
]


def linux_allowed(lib: dict) -> bool:
    rules = lib.get("rules")
    if not rules:
        return True
    allowed = False
    for rule in rules:
        os_name = (rule.get("os") or {}).get("name")
        if os_name is None or os_name == "linux":
            allowed = rule.get("action") == "allow"
    return allowed


def base_coord(name: str) -> str:
    parts = name.split(":")
    return ":".join(parts[:2])


def build_block(version: dict) -> str:
    libs = version.get("libraries")
    if not isinstance(libs, list) or not libs:
        raise SystemExit("ERROR: version JSON has no 'libraries' list; pass the piston-meta version JSON")
    impl: list[str] = []
    natives: list[str] = []
    extra_bases = {base_coord(x) for x in COMPILE_ONLY_EXTRA}
    for lib in libs:
        if not linux_allowed(lib):
            continue
        name = lib["name"]
        parts = name.split(":")
        if len(parts) == 3:
            if base_coord(name) in extra_bases:
                continue
            impl.append(name)
        elif len(parts) == 4:
            classifier = parts[3]
            if classifier == "natives-linux":
                natives.append(name)
            elif classifier == "linux-x86_64":
                impl.append(name)
            # other classifiers (natives-macos*, natives-windows*, linux-aarch_64) are not used
    lines = []
    lines.append("\timplementation(project(\":platform\"))")
    lines.append("")
    lines.append(f"\t// Vanilla {version.get('id')} dependency set, generated from the official")
    lines.append("\t// launcher version JSON (piston-meta.mojang.com, pinned by SHA-1 in the workflow)")
    for name in impl:
        lines.append(f'\timplementation("{name}")')
    lines.append("")
    lines.append("\t// Compile-time only: referenced by decompiled sources, not shipped at runtime")
    for name in COMPILE_ONLY_EXTRA:
        lines.append(f'\tcompileOnly("{name}")')
    lines.append("")
    lines.append("\t// Native libraries for the Linux build host")
    for name in natives:
        lines.append(f'\truntimeOnly("{name}")')
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version_json", type=Path)
    parser.add_argument("gradle_file", type=Path)
    args = parser.parse_args()
    version = json.loads(args.version_json.read_text(encoding="utf-8"))
    text = args.gradle_file.read_text(encoding="utf-8")
    try:
        start = text.index("dependencies {")
        end = text.index("\n}\n", start) + len("\n}\n")
    except ValueError:
        raise SystemExit(f"ERROR: no closed 'dependencies {{ ... }}' block found in {args.gradle_file}")
    block = "dependencies {\n" + build_block(version) + "\n}\n"
    args.gradle_file.write_text(text[:start] + block + text[end:], encoding="utf-8")
    print(f"rewrote dependencies in {args.gradle_file} for version {version.get('id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
