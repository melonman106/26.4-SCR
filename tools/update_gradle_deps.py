#!/usr/bin/env python3
"""Rewrite the vanilla dependency block in game/build.gradle.kts for a version JSON.

The 26.2 skeleton's ``game/build.gradle.kts`` lists the official 26.2 library
set.  Decompiled 26.4 source needs the 26.4 library set.  This script rebuilds
the dependency lines from Mojang's version JSON using the same layout as the
26.2 skeleton (implementation for plain jars, runtimeOnly natives-linux,
compileOnly for annotations/TeaVM/ObjC bridges).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

COMPILE_ONLY_EXTRA = [
    "org.jetbrains:annotations:26.0.2",
    "org.teavm:teavm-interop:0.13.1",
    "org.teavm:teavm-jso:0.13.1",
    "org.teavm:teavm-jso-apis:0.13.1",
    "ca.weblite:java-objc-bridge:1.1",
]


def build_block(version: dict) -> str:
    impl: list[str] = []
    natives: list[str] = []
    for lib in version.get("libraries", []):
        name = lib["name"]
        parts = name.split(":")
        if len(parts) == 3:
            impl.append(name)
        elif len(parts) == 4 and parts[3] == "natives-linux":
            natives.append(name)
        elif len(parts) == 4 and parts[3] == "natives-linux-arm64":
            natives.append(name)
    lines = []
    lines.append("\timplementation(project(\":platform\"))")
    lines.append("")
    lines.append(f"\t// Vanilla {version.get('id')} dependency set, generated from the official")
    lines.append("\t// version JSON (https://piston-meta.mojang.com/v1/packages/)")
    for name in impl:
        if name.startswith("org.lwjgl:lwjgl:") and name.endswith(":unsafe"):
            continue
        if any(name.rsplit(":", 1)[0] == extra.rsplit(":", 1)[0] for extra in COMPILE_ONLY_EXTRA):
            continue
        lines.append(f'\timplementation("{name}")')
    lines.append("")
    lines.append("\t// Compile-time only: referenced by decompiled sources, not shipped at runtime")
    for name in COMPILE_ONLY_EXTRA:
        lines.append(f'\tcompileOnly("{name}")')
    lines.append("")
    lines.append("\truntimeOnly natives")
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
    start = text.index("dependencies {")
    end = text.index("\n}\n", start) + len("\n}\n")
    block = "dependencies {\n" + build_block(version) + "\n}\n"
    args.gradle_file.write_text(text[:start] + block + text[end:], encoding="utf-8")
    print(f"rewrote dependencies in {args.gradle_file} for version {version.get('id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
