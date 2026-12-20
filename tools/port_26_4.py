#!/usr/bin/env python3
"""Port the 26.2 Eaglercraft Java source patches to Minecraft 26.4.1.

Steps:
  1. Decompile the official 26.2 and 26.4.1 client JARs with Vineflower using
     the same flags as the 26.2 patcher.
  2. Apply the 26.2 source patch bundle to the decompiled 26.2 source.  This
     produces the accepted 26.2 Eaglercraft game source.
  3. Three-way merge every patched file onto the decompiled 26.4.1 source
     (git merge-file: ours = 26.4.1, base = 26.2, theirs = patched 26.2).
     Conflicts are kept with markers and listed in the report.
  4. Export the merged tree as a 26.4 source patch bundle in the patcher's own
     bundle format (patcher/source-patches/export_source_patches.py).
  5. Update the patcher's pinned constants (client JAR identity, version.json
     patterns, decompiled baseline manifest digest/count, bundle SHA-256) so
     the existing patcher runs against the 26.4.1 client JAR and bundle.

This is a mechanical port.  Conflicts and compile errors must be reviewed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "patcher" / "source-patches"))
import export_source_patches as esp  # noqa: E402

CHUNK = 1024 * 1024


def log(message: str) -> None:
    print(f"[port-26.4 {time.strftime('%H:%M:%S')}] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def decompile(java: str, vineflower: Path, jar: Path, output: Path, heap_mib: int,
              log_path: Path) -> None:
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    command = [
        java, "-Xms256m", f"-Xmx{heap_mib}m",
        "-Dfile.encoding=UTF-8", "-Duser.language=en", "-Duser.country=US",
        "-Duser.timezone=UTC", "-jar", str(vineflower),
        "--log-level=warn", "-dgs=1", "-rsy=1", str(jar), str(output),
    ]
    env = dict(os.environ)
    for key in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["TZ"] = "UTC"
    log(f"decompile {jar.name} -> {output.name} (heap {heap_mib} MiB)")
    with log_path.open("wb") as log_file:
        completed = subprocess.run(command, stdout=log_file, stderr=subprocess.STDOUT, env=env)
    if completed.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise SystemExit(f"ERROR: Vineflower failed for {jar.name} (exit {completed.returncode})\n{tail}")
    log_path_text = log_path.read_text(encoding="utf-8", errors="replace")
    if "OutOfMemoryError" in log_path_text:
        raise SystemExit(f"ERROR: Vineflower ran out of heap for {jar.name}; increase --heap-mib")


def copy_java_tree(source: Path, destination: Path) -> int:
    if destination.exists():
        shutil.rmtree(destination)
    count = 0
    for current, _dirs, files in os.walk(source):
        current_path = Path(current)
        for name in files:
            if not name.endswith(".java"):
                continue
            relative = current_path.joinpath(name).relative_to(source)
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(current_path / name, target)
            count += 1
    return count


def patcher_manifest_digest(java_root: Path) -> tuple[int, str]:
    """Replicate Main.manifestDigest: [["path","sha256",size],...] + newline."""
    records = []
    for current, _dirs, files in os.walk(java_root):
        current_path = Path(current)
        for name in files:
            if not name.endswith(".java"):
                continue
            path = current_path / name
            relative = path.relative_to(java_root).as_posix()
            data = path.read_bytes()
            records.append((relative, hashlib.sha256(data).hexdigest(), len(data)))
    records.sort()
    payload = "[" + ",".join(
        f"[{json.dumps(path)},{json.dumps(digest)},{size}]" for path, digest, size in records
    ) + "]\n"
    return len(records), hashlib.sha256(payload.encode("utf-8")).hexdigest()


def apply_bundle_to_tree(bundle: Path, base: Path, output: Path) -> None:
    """Apply every add/modify/delete operation to a copy of base (Java-only tree)."""
    if output.exists():
        shutil.rmtree(output)
    shutil.copytree(base, output)
    with zipfile.ZipFile(bundle) as archive:
        operations = json.loads(archive.read("operations.json"))["operations"]
        for operation in operations:
            kind = operation["op"]
            target = output / Path(*operation["path"].split("/"))
            if kind == "delete":
                if target.exists():
                    if sha256_file(target) != operation["pre_sha256"]:
                        raise SystemExit(f"ERROR: 26.2 delete preimage mismatch: {operation['path']}")
                    target.unlink()
                continue
            payload = archive.read(operation["payload"])
            if hashlib.sha256(payload).hexdigest() != operation["payload_sha256"]:
                raise SystemExit(f"ERROR: payload hash mismatch: {operation['path']}")
            if kind == "add":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            else:
                before = target.read_bytes()
                if hashlib.sha256(before).hexdigest() != operation["pre_sha256"]:
                    raise SystemExit(f"ERROR: 26.2 modify preimage mismatch: {operation['path']}")
                merged = esp._apply_delta(before, payload, label=operation["path"])
                target.write_bytes(merged)
            if sha256_file(target) != operation["post_sha256"] or target.stat().st_size != operation["post_size"]:
                raise SystemExit(f"ERROR: 26.2 postimage mismatch: {operation['path']}")
    log(f"applied {len(operations)} 26.2 patch operations -> {output.name}")


def three_way_merge(base_26_2: Path, final_26_2: Path, base_26_4: Path,
                    merged_26_4: Path, bundle: Path) -> dict:
    if merged_26_4.exists():
        shutil.rmtree(merged_26_4)
    shutil.copytree(base_26_4, merged_26_4)
    with zipfile.ZipFile(bundle) as archive:
        operations = json.loads(archive.read("operations.json"))["operations"]

    clean = 0
    identical_base = 0
    conflicts: list[dict] = []
    missing: list[str] = []
    add_over_existing: list[str] = []

    for operation in operations:
        relative = operation["path"]
        kind = operation["op"]
        target = merged_26_4 / Path(*relative.split("/"))
        base_file = base_26_2 / Path(*relative.split("/"))
        final_file = final_26_2 / Path(*relative.split("/"))

        if kind == "delete":
            if target.exists():
                if base_file.exists() and sha256_file(target) == sha256_file(base_file):
                    target.unlink()
                    clean += 1
                else:
                    target.unlink()
                    conflicts.append({"path": relative, "type": "delete-modified", "hunks": 1})
            continue

        final_bytes = final_file.read_bytes()
        if kind == "modify":
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(final_bytes)
                missing.append(relative)
                conflicts.append({"path": relative, "type": "modify-missing-in-26.4", "hunks": 1})
                continue
            if base_file.exists() and target.read_bytes() == base_file.read_bytes():
                target.write_bytes(final_bytes)
                identical_base += 1
                continue
            if not base_file.exists():
                target.write_bytes(final_bytes)
                conflicts.append({"path": relative, "type": "missing-26.2-base", "hunks": 1})
                continue
            completed = subprocess.run(
                ["git", "merge-file", "-p", str(target), str(base_file), str(final_file)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            if completed.returncode < 0 or completed.returncode > 127:
                raise SystemExit(f"ERROR: git merge-file failed on {relative}: {completed.stderr.decode()}")
            target.write_bytes(completed.stdout)
            if completed.returncode == 0:
                clean += 1
            else:
                conflicts.append({"path": relative, "type": "content", "hunks": completed.returncode})
        else:  # add
            if target.exists():
                if target.read_bytes() == final_bytes:
                    clean += 1
                else:
                    target.write_bytes(final_bytes)
                    add_over_existing.append(relative)
                    conflicts.append({"path": relative, "type": "add-over-existing", "hunks": 1})
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(final_bytes)
                clean += 1

    result = {
        "clean": clean,
        "identical_base": identical_base,
        "conflict_count": len(conflicts),
        "conflict_hunks": sum(item["hunks"] for item in conflicts if item["type"] == "content"),
        "conflicts": conflicts,
        "add_over_existing": add_over_existing,
    }
    log(f"merge complete: clean={clean} identical_base={identical_base} "
        f"conflicts={len(conflicts)} (content files={result['conflict_hunks']})")
    return result


def replace_once(text: str, pattern: str, replacement: str, label: str) -> str:
    new_text, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"ERROR: could not find patcher anchor for {label}")
    return new_text


def patch_pin_lines(text: str, constant: str, new_value: str) -> str:
    pattern = rf"(private static final \w+ {re.escape(constant)} =)(\s*)([^;]+)(;)"
    new_text, count = re.subn(
        pattern, lambda m: m.group(1) + " " + new_value + m.group(4), text, count=1)
    if count != 1:
        raise SystemExit(f"ERROR: could not find patcher constant {constant}")
    return new_text


def patch_pattern_line(text: str, constant: str, transform) -> str:
    pattern = re.compile(
        rf'(private static final Pattern {constant} = Pattern\.compile\(")(.*?)(",\s*Pattern\.MULTILINE\);)'
    )
    def repl(match: re.Match) -> str:
        return match.group(1) + transform(match.group(2)) + match.group(3)
    new_text, count = pattern.subn(repl, text, count=1)
    if count != 1:
        raise SystemExit(f"ERROR: could not find patcher pattern {constant}")
    return new_text


def java_int_literal(value: int) -> str:
    return f"{value:_}" if value >= 10_000 else str(value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-26-2", type=Path, required=True)
    parser.add_argument("--client-26-4", type=Path, required=True)
    parser.add_argument("--bundle-26-2", type=Path, required=True)
    parser.add_argument("--vineflower", type=Path, required=True)
    parser.add_argument("--java17", required=True, help="Java 17 executable")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out-bundle", type=Path, required=True)
    parser.add_argument("--patcher-dir", type=Path, required=True,
                        help="patcher/java-cli/src/main/java/com/eaglercraft/patcher")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--heap-mib", type=int, default=4096)
    args = parser.parse_args()

    work = args.work
    work.mkdir(parents=True, exist_ok=True)
    java17 = args.java17

    # 1. Decompile both jars (same Vineflower flags as the 26.2 patcher).
    decompiled_26_2 = work / "decompiled-26.2"
    decompiled_26_4 = work / "decompiled-26.4"
    decompile(java17, args.vineflower, args.client_26_2, decompiled_26_2, args.heap_mib,
              work / "vineflower-26.2.log")
    decompile(java17, args.vineflower, args.client_26_4, decompiled_26_4, args.heap_mib,
              work / "vineflower-26.4.log")

    # 2. Java-only trees and the accepted 26.2 patched source.
    base_26_2 = work / "java-26.2"
    final_26_2 = work / "java-26.2-patched"
    base_26_4 = work / "java-26.4"
    count_26_2 = copy_java_tree(decompiled_26_2, base_26_2)
    count_26_4 = copy_java_tree(decompiled_26_4, base_26_4)
    log(f"java files: 26.2={count_26_2} 26.4={count_26_4}")
    apply_bundle_to_tree(args.bundle_26_2, base_26_2, final_26_2)

    # 3. Three-way merge of the 26.2 patch set onto the 26.4.1 source.
    merged = work / "java-26.4-patched"
    merge_result = three_way_merge(base_26_2, final_26_2, base_26_4, merged, args.bundle_26_2)

    # 4. Export the 26.4 bundle in the patcher's format.
    args.out_bundle.parent.mkdir(parents=True, exist_ok=True)
    if args.out_bundle.exists():
        args.out_bundle.unlink()
    bundle_dir = work / "bundle-26.4-dir"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    export = esp.export_bundle(
        base_26_4, merged, bundle_dir, args.out_bundle,
        base_label="mojang-source", final_label="game/src/main/java",
    )
    bundle_sha = sha256_file(args.out_bundle)
    log(f"exported 26.4 bundle: sha256={bundle_sha} counts={export['counts']}")

    # 5. Compute pins and patch the patcher Java sources.
    client_26_4_size = args.client_26_4.stat().st_size
    client_26_4_sha1 = sha1_file(args.client_26_4)
    client_26_4_sha256 = sha256_file(args.client_26_4)
    with zipfile.ZipFile(args.client_26_4) as jar:
        version = json.loads(jar.read("version.json"))
    version_id = version["id"]
    world_version = int(version["world_version"])
    protocol_version = int(version["protocol_version"])
    java_major = int(version["java_version"])
    manifest_count, manifest_sha = patcher_manifest_digest(base_26_4)
    if manifest_count != count_26_4:
        raise SystemExit("ERROR: java file counts differ between scans")

    patcher_dir: Path = args.patcher_dir
    main_java = patcher_dir / "Main.java"
    engine_java = patcher_dir / "PatchEngine.java"

    main_text = main_java.read_text(encoding="utf-8")
    main_text = patch_pin_lines(main_text, "EXPECTED_CLIENT_SIZE", f"{client_26_4_size:_}L".replace("__", "_"))
    main_text = patch_pin_lines(main_text, "EXPECTED_CLIENT_SHA1", f'"{client_26_4_sha1}"')
    main_text = patch_pin_lines(main_text, "EXPECTED_CLIENT_SHA256", f'"{client_26_4_sha256}"')
    main_text = patch_pin_lines(main_text, "EXPECTED_MANIFEST_SHA256", f'"{manifest_sha}"')
    main_text = patch_pin_lines(main_text, "EXPECTED_JAVA_FILES", java_int_literal(manifest_count))
    main_text = patch_pattern_line(
        main_text, "VERSION_ID",
        lambda body: re.sub(
            r"26(\\+)\.2",
            lambda m: "26" + m.group(1) + ".4" + m.group(1) + ".1" if version_id == "26.4.1"
            else "26" + m.group(1) + "." + m.group(1).join(version_id.split(".", 1)[1].split(".")),
            body),
    )
    main_text = patch_pattern_line(
        main_text, "WORLD_VERSION", lambda body: body.replace("4903", str(world_version)))
    main_text = patch_pattern_line(
        main_text, "PROTOCOL_VERSION", lambda body: body.replace("776", str(protocol_version)))
    main_text = patch_pattern_line(
        main_text, "JAVA_COMPONENT_VERSION",
        lambda body: re.sub(r"(?<![0-9])25(?![0-9])", str(java_major), body, count=1))
    main_java.write_text(main_text, encoding="utf-8")

    engine_text = engine_java.read_text(encoding="utf-8")
    engine_text = patch_pin_lines(engine_text, "EXPECTED_BUNDLE_SHA256", f'"{bundle_sha}"')
    engine_java.write_text(engine_text, encoding="utf-8")
    log("updated patcher pins: Main.java, PatchEngine.java")

    report = {
        "status": "ported-mechanically",
        "client_26_4": {
            "size": client_26_4_size, "sha1": client_26_4_sha1, "sha256": client_26_4_sha256,
            "version_id": version_id, "world_version": world_version,
            "protocol_version": protocol_version, "java_major": java_major,
        },
        "base_java_count": manifest_count,
        "base_manifest_sha256": manifest_sha,
        "bundle": {
            "sha256": bundle_sha,
            "counts": export["counts"],
            "base_manifest_sha256": export["base_manifest_sha256"],
            "final_manifest_sha256": export["final_manifest_sha256"],
        },
        "merge": merge_result,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    log(f"report written: {args.report}")
    if merge_result["conflict_count"]:
        log(f"NOTE: {merge_result['conflict_count']} files have merge conflicts; "
            "the patched source keeps standard conflict markers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
