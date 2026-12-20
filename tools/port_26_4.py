#!/usr/bin/env python3
"""Port the 26.2 Eaglercraft Java source patches to Minecraft 26.4.1.

Steps:
  1. Decompile the official 26.2 and 26.4.1 client JARs with Vineflower using
     the same flags as the 26.2 patcher.
  2. Apply the 26.2 source patch bundle to the decompiled 26.2 source.  This
     produces the accepted 26.2 Eaglercraft game source.
  3. Three-way merge every patched file onto the decompiled 26.4.1 source
     (git merge-file: ours = 26.4.1, base = 26.2, theirs = patched 26.2).
     Type/import-only hunks are auto-resolved.  Files still different from
     26.4.1 are replaced from the curated overlay
     (tools/26.4-resolutions.zip), which resolves the raw conflicts and the
     javac errors in the merged 26.4 tree.
  4. Export the merged tree as a 26.4 source patch bundle in the patcher's own
     bundle format (patcher/source-patches/export_source_patches.py).
  5. Update the patcher's pinned constants (client JAR identity, version.json
     patterns, decompiled baseline manifest digest/count, bundle SHA-256) so
     the existing patcher runs against the 26.4.1 client JAR and bundle.

The raw merge conflicts are listed in the report, and the curated overlay
verifies that no conflict markers remain in the merged tree.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from collections import defaultdict
from pathlib import Path, PurePosixPath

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


def _matching_angle_end(text: str, start: int) -> int | None:
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "<":
            depth += 1
        elif text[index] == ">":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def _remove_method_type_arguments(text: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == "." and index + 1 < len(text) and text[index + 1] == "<":
            end = _matching_angle_end(text, index + 1)
            if end is not None and end < len(text) and (text[end].isalnum() or text[end] == "_"):
                output.append(".")
                index = end
                continue
        output.append(text[index])
        index += 1
    return "".join(output)


_CTOR_TYPE_ARGS = re.compile(r"new\s+([A-Za-z_][\w.]*)\s*<")


def _remove_constructor_type_arguments(text: str) -> str:
    output: list[str] = []
    index = 0
    while True:
        match = _CTOR_TYPE_ARGS.search(text, index)
        if not match:
            output.append(text[index:])
            break
        end = _matching_angle_end(text, match.end() - 1)
        if end is None:
            output.append(text[index:])
            break
        output.append(text[index:match.start()])
        output.append("new " + match.group(1))
        index = end
    return "".join(output)


def _remove_casts(text: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == "(":
            match = re.match(r"\(\s*[A-Za-z_][\w.]*\s*", text[index:])
            if match:
                after_name = index + match.end()
                if after_name < len(text) and text[after_name] == "<":
                    angle_end = _matching_angle_end(text, after_name)
                    if angle_end is not None:
                        close = re.match(r"\s*\)", text[angle_end:])
                        if close:
                            next_index = angle_end + close.end()
                            if next_index < len(text) and (
                                text[next_index] in "(!\"" or text[next_index].isalnum()
                            ):
                                index = next_index
                                continue
                else:
                    close = re.match(r"\)", text[after_name:])
                    if close:
                        type_name = match.group(0)[1:].strip()
                        next_index = after_name + 1
                        if type_name and type_name[0].isupper() and next_index < len(text) and (
                            text[next_index] in "(\"_!" or text[next_index].isalnum()
                        ):
                            index = next_index
                            continue
        output.append(text[index])
        index += 1
    return "".join(output)


def normalize_type_noise_line(line: str) -> str:
    """Drop explicit generic type arguments and casts so cosmetic edits compare equal."""
    text = re.sub(r"\s+", " ", line.strip())
    if not text:
        return ""
    text = _remove_method_type_arguments(text)
    text = _remove_constructor_type_arguments(text)
    text = _remove_casts(text)
    text = re.sub(r"\s*([()\[\]{}.,;<>?:])\s*", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_type_noise_block(lines: list[str]) -> list[str]:
    return [item for item in (normalize_type_noise_line(line) for line in lines) if item]


def _is_import_block(lines: list[str]) -> bool:
    return all((not line.strip()) or line.strip().startswith("import ") for line in lines)


def _merge_import_blocks(ours: list[str], base: list[str], theirs: list[str]) -> list[str]:
    """Keep 26.4 imports and add imports that the Eaglercraft patch introduced."""
    result = list(ours)
    present = {line.strip() for line in ours}
    base_set = {line.strip() for line in base}
    for line in theirs:
        stripped = line.strip()
        if not stripped or stripped in base_set or stripped in present:
            continue
        insert_at = len(result)
        while insert_at > 0 and not result[insert_at - 1].strip():
            insert_at -= 1
        result.insert(insert_at, line)
        present.add(stripped)
    return result


def split_diff3_conflicts(text: str) -> list[tuple[str, object]]:
    """Split a git merge-file --diff3 output into text and conflict segments."""
    lines = text.splitlines(keepends=True)
    segments: list[tuple[str, object]] = []
    plain: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("<<<<<<< "):
            if plain:
                segments.append(("text", "".join(plain)))
                plain = []
            ours: list[str] = []
            base: list[str] = []
            theirs: list[str] = []
            section = "ours"
            index += 1
            while index < len(lines) and not lines[index].startswith(">>>>>>> "):
                current = lines[index]
                if current.startswith("||||||| "):
                    section = "base"
                elif current.startswith("=======") and section in ("ours", "base"):
                    section = "theirs"
                elif section == "ours":
                    ours.append(current)
                elif section == "base":
                    base.append(current)
                else:
                    theirs.append(current)
                index += 1
            if index >= len(lines):
                raise ValueError("unterminated conflict block in merge output")
            segments.append(("conflict", (ours, base, theirs)))
            index += 1
            continue
        plain.append(line)
        index += 1
    if plain:
        segments.append(("text", "".join(plain)))
    return segments


_JAVA_TOKEN = re.compile(r"[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|[^\s]")


def _java_tokens(line: str) -> list[tuple[str, int, int]]:
    return [(match.group(), match.start(), match.end()) for match in _JAVA_TOKEN.finditer(line)]


def _transfer_type_line(base_line: str, theirs_line: str, ours_line: str) -> str | None:
    """Port type-only insertions from base->theirs onto the 26.4 line.

    Eaglercraft 26.2 added explicit type arguments and casts that make javac's
    inference work.  When 26.4 changed the same line, this re-applies those
    insertions at the matching tokens instead of dropping them.
    """
    base_tokens = _java_tokens(base_line)
    theirs_tokens = _java_tokens(theirs_line)
    matcher = difflib.SequenceMatcher(
        None, [item[0] for item in base_tokens], [item[0] for item in theirs_tokens], autojunk=False)
    insertions: list[tuple[int, str]] = []
    for tag, i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag != "insert":
            return None
        insertions.append((i1, theirs_line[theirs_tokens[j1][1]:theirs_tokens[j2 - 1][2]]))
    if not insertions:
        return ours_line
    result = ours_line
    for i1, inserted in insertions:
        previous = base_tokens[i1 - 1][0] if i1 > 0 else None
        type_like = (
            inserted.startswith("<") or (inserted.startswith("(") and inserted.endswith(")"))
            or previous == "<"
        )
        if not type_like:
            return None
        ours_tokens = _java_tokens(result)
        ours_names = [item[0] for item in ours_tokens]
        position: int | None = None
        max_context = min(4, i1, len(base_tokens) - i1)
        for context in range(max_context, 0, -1):
            anchor = ([item[0] for item in base_tokens[i1 - context:i1]]
                      + [item[0] for item in base_tokens[i1:i1 + context]])
            matches = [
                start + context for start in range(0, len(ours_names) - len(anchor) + 1)
                if ours_names[start:start + len(anchor)] == anchor
            ]
            if len(matches) == 1:
                position = matches[0]
                break
            if len(matches) > 1:
                target = i1 * len(ours_names) / max(1, len(base_tokens))
                position = min(matches, key=lambda item: abs(item - target))
                break
        if position is None:
            # Maps.<String, String>newHashMap() became new HashMap() in 26.4.
            if (
                inserted.startswith("<") and inserted.endswith(">") and i1 >= 2
                and base_tokens[i1 - 2][0] == "Maps" and base_tokens[i1 - 1][0] == "."
                and [item[0] for item in base_tokens[i1:i1 + 3]] == ["newHashMap", "(", ")"]
                and "new HashMap()" in result
            ):
                arguments = inserted[1:-1]
                result = result.replace("new HashMap()", f"new HashMap<{arguments}>()", 1)
                continue
            return None
        offset = ours_tokens[position][1] if position < len(ours_tokens) else len(result)
        result = result[:offset] + inserted + result[offset:]
    return result


def _resolve_type_noise_hunk(ours: list[str], base: list[str], theirs: list[str]) -> str:
    base_lines = [line.rstrip("\n") for line in base]
    theirs_lines = [line.rstrip("\n") for line in theirs]
    ours_lines = [line.rstrip("\n") for line in ours]
    matcher = difflib.SequenceMatcher(
        None, [" ".join(line.split()) for line in base_lines],
        [" ".join(line.split()) for line in theirs_lines], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag != "replace" or (i2 - i1) != (j2 - j1):
            continue
        for base_index, theirs_index in zip(range(i1, i2), range(j1, j2)):
            base_line = base_lines[base_index]
            theirs_line = theirs_lines[theirs_index]
            base_norm = " ".join(base_line.split())
            if base_norm == " ".join(theirs_line.split()):
                continue
            exact = [index for index, line in enumerate(ours_lines) if " ".join(line.split()) == base_norm]
            if exact:
                ours_lines[exact[0]] = theirs_line
                continue
            base_tokens = [item[0] for item in _java_tokens(base_line)]
            scored = []
            for index, line in enumerate(ours_lines):
                ours_tokens = [item[0] for item in _java_tokens(line)]
                ratio = difflib.SequenceMatcher(None, base_tokens, ours_tokens, autojunk=False).ratio()
                scored.append((ratio, index))
            scored.sort(reverse=True)
            if not scored or scored[0][0] < 0.72:
                continue
            if len(scored) > 1 and scored[1][0] == scored[0][0]:
                continue
            index = scored[0][1]
            transferred = _transfer_type_line(base_line, theirs_line, ours_lines[index])
            if transferred is not None:
                ours_lines[index] = transferred
    result = "\n".join(ours_lines)
    if ours and ours[-1].endswith("\n"):
        result += "\n"
    return result


def auto_resolve_conflicts(text: str) -> tuple[str, int, int]:
    """Resolve conflicts whose Eaglercraft side is type-only or import-only.

    Returns (resolved_text, resolved_hunks, remaining_hunks).
    """
    output: list[str] = []
    resolved = 0
    remaining = 0
    for kind, payload in split_diff3_conflicts(text):
        if kind == "text":
            output.append(payload)
            continue
        ours, base, theirs = payload
        if normalize_type_noise_block(base) == normalize_type_noise_block(theirs):
            output.append(_resolve_type_noise_hunk(ours, base, theirs))
            resolved += 1
        elif (
            _is_import_block(ours) and _is_import_block(base) and _is_import_block(theirs)
            and any(line.strip().startswith("import ") for line in ours + theirs)
        ):
            output.extend(_merge_import_blocks(ours, base, theirs))
            resolved += 1
        else:
            output.append("<<<<<<< 26.4.1\n")
            output.extend(ours)
            output.append("=======\n")
            output.extend(theirs)
            output.append(">>>>>>> eaglercraft-26.2\n")
            remaining += 1
    return "".join(output), resolved, remaining


_VEC_DELTA_METHOD = '''   public @Nullable VecDelta tryEncode(final PositionPath position) {
      if (position instanceof PositionPath.Linear linear) {
         return this.tryEncode(linear.endPosition());
      } else if (position instanceof PositionPath.Stepped stepped) {
         return VecDelta.Stepped.tryEncode(this, stepped.steps(), stepped.startImmediately());
      } else {
         throw new MatchException(null, null);
      }
   }

'''

_GL_COMMAND_UNIFORMS = '''                  if (dirtyUniform instanceof Uniform.Ubo ubo) {
                     int blockBinding = ubo.blockBinding();
                     GpuBufferSlice var28 = (GpuBufferSlice)renderPass.uniforms.get(i);
                     GL33C.glBindBufferRange(35345, blockBinding, ((GlBuffer)var28.buffer()).handle(), var28.offset(), var28.length());
                  } else if (dirtyUniform instanceof Uniform.Utb utb) {
                     int samplerIndex = utb.samplerIndex();
                     GpuFormat format = utb.format();
                     int texture = utb.texture();
                     this.stateManager._activeTexture(33984 + samplerIndex);
                     GL33C.glBindTexture(35882, texture);
                     GpuBufferSlice var32 = (GpuBufferSlice)renderPass.uniforms.get(i);
                     GL33C.glTexBuffer(35882, GlConst.toGlInternalId(format), ((GlBuffer)var32.buffer()).handle());
                  } else if (dirtyUniform instanceof Uniform.Sampler sampler) {
                     int var33 = sampler.samplerIndex();
                     TextureViewAndSampler viewAndSampler = (TextureViewAndSampler)renderPass.uniforms.get(i);
                     if (viewAndSampler != null) {
                        GlTextureView textureView = (GlTextureView)viewAndSampler.view();
                        this.stateManager._activeTexture(33984 + var33);
                        GlTexture texture = textureView.texture();
                        int target;
                        if ((texture.usage() & 16) != 0) {
                           target = 34067;
                           GL33C.glBindTexture(34067, texture.id);
                        } else {
                           target = 3553;
                           this.stateManager._bindTexture(texture.id);
                        }

                        GL33C.glBindSampler(var33, ((GlSampler)viewAndSampler.sampler()).getId());
                        GL33C.glTexParameteri(target, 33084, textureView.baseMipLevel());
                        GL33C.glTexParameteri(target, 33085, textureView.baseMipLevel() + textureView.mipLevels() - 1);
                     }
                  } else if (dirtyUniform instanceof Uniform.InputAttachment inputAttachment) {
                     int var39 = inputAttachment.samplerIndex();
                     GlTextureView textureViewx = (GlTextureView)renderPass.uniforms.get(i);
                     if (textureViewx != null) {
                        this.stateManager._activeTexture(33984 + var39);
                        GlTexture texture = textureViewx.texture();
                        this.stateManager._bindTexture(texture.id);
                        GL33C.glBindSampler(var39, 0);
                        GL33C.glTexParameteri(3553, 33084, textureViewx.baseMipLevel());
                        GL33C.glTexParameteri(3553, 33085, textureViewx.baseMipLevel() + textureViewx.mipLevels() - 1);
                     }
                  } else {
                     throw new IllegalArgumentException();
                  }
               }
            }
         }
      }'''


def apply_decompiler_fixes(merged_root: Path) -> list[str]:
    """Fix two Vineflower 1.12.0 outputs that javac rejects (Java 25 switches).

    Vineflower leaves `SwitchBootstraps.typeSwitch<"typeSwitch", ...>(...)`
    pseudo-syntax in two 26.4.1 methods.  Both are rewritten to equivalent
    instance-of / if-else chains before the 26.4 bundle is exported.
    """
    fixed: list[str] = []
    vec_rel = "net/minecraft/network/protocol/game/VecDeltaCodec.java"
    vec_path = merged_root / vec_rel
    if vec_path.exists():
        text = vec_path.read_text(encoding="utf-8")
        start_marker = "   public @Nullable VecDelta tryEncode(final PositionPath position) {"
        end_marker = "   public @Nullable VecDelta tryEncode(final Vec3 pos) {"
        if "SwitchBootstraps.typeSwitch" in text and start_marker in text and end_marker in text:
            start = text.index(start_marker)
            end = text.index(end_marker)
            text = text.replace("import java.lang.runtime.SwitchBootstraps;\n", "")
            start = text.index(start_marker)
            end = text.index(end_marker)
            vec_path.write_text(text[:start] + _VEC_DELTA_METHOD + text[end:], encoding="utf-8")
            fixed.append(vec_rel)

    encoder_rel = "com/mojang/renderpearl/backend/opengl/GlCommandEncoder.java"
    encoder_path = merged_root / encoder_rel
    if encoder_path.exists():
        text = encoder_path.read_text(encoding="utf-8")
        start_marker = "                  Uniform var5 = dirtyUniform;\n"
        end_marker = "\n\n      if (renderPass.scissorStateDirty) {"
        if "SwitchBootstraps.typeSwitch" in text and start_marker in text and end_marker in text:
            text = text.replace("import java.lang.runtime.SwitchBootstraps;\n", "")
            start = text.index(start_marker)
            end = text.index(end_marker)
            encoder_path.write_text(text[:start] + _GL_COMMAND_UNIFORMS + text[end:], encoding="utf-8")
            fixed.append(encoder_rel)
    if fixed:
        log(f"fixed {len(fixed)} Vineflower Java 25 switch outputs: {', '.join(fixed)}")
    return fixed


def has_conflict_markers(text: str) -> bool:
    """Return True when text has a real git conflict marker line."""
    for line in text.splitlines():
        if line.startswith(("<<<<<<<", "|||||||", ">>>>>>>")):
            return True
        if line.rstrip("\r") == "=======":
            return True
    return False


def scan_class_references(root: Path, class_names: list[str]) -> dict[str, list[str]]:
    """Find files that mention each class name in one pass over the Java tree."""
    patterns = {name: re.compile(rf"\b{re.escape(name)}\b") for name in class_names}
    found: dict[str, list[str]] = {name: [] for name in class_names}
    for current, _dirs, files in os.walk(root):
        current_path = Path(current)
        for file_name in files:
            if not file_name.endswith(".java"):
                continue
            source_path = current_path / file_name
            text = source_path.read_text(encoding="utf-8", errors="replace")
            relative = source_path.relative_to(root).as_posix()
            for name, pattern in patterns.items():
                if pattern.search(text):
                    found[name].append(relative)
    return {name: sorted(paths) for name, paths in found.items()}


def apply_resolutions(merged_root: Path, archive_path: Path, deleted_modified: list[str] | None = None) -> dict:
    """Overlay the curated 26.4 sources that resolve conflicts and javac errors.

    The archive must contain manifest.json with the exact file list, category,
    and SHA-256 of each entry. Any mismatch stops the port.
    """
    if not archive_path.exists():
        raise SystemExit(f"ERROR: resolution archive not found: {archive_path}")
    archive_sha = sha256_file(archive_path)
    deleted = set(deleted_modified or [])
    applied: list[str] = []
    with zipfile.ZipFile(archive_path) as archive:
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
        if len(names) != len(set(names)):
            raise SystemExit("ERROR: duplicate entries in resolution archive")
        if "manifest.json" not in names:
            raise SystemExit("ERROR: resolution archive has no manifest.json")
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise SystemExit("ERROR: invalid resolution manifest: missing files list")
        manifest_paths: list[str] = []
        entries_by_path: dict[str, dict] = {}
        files_by_category: dict[str, int] = {}
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                raise SystemExit("ERROR: invalid resolution manifest entry")
            path = entry["path"]
            manifest_paths.append(path)
            entries_by_path[path] = entry
            category = str(entry.get("category", "unknown"))
            files_by_category[category] = files_by_category.get(category, 0) + 1
        if len(manifest_paths) != len(set(manifest_paths)):
            raise SystemExit("ERROR: duplicate paths in resolution manifest")
        java_entries = sorted(name for name in names if name != "manifest.json")
        if sorted(manifest_paths) != java_entries:
            missing = sorted(set(manifest_paths) - set(java_entries))[:5]
            extra = sorted(set(java_entries) - set(manifest_paths))[:5]
            raise SystemExit(
                f"ERROR: resolution archive does not match manifest (missing={missing}, extra={extra})")
        for name in java_entries:
            parts = PurePosixPath(name).parts
            if (not name.endswith(".java") or name.startswith("/") or ".." in parts
                    or "\\" in name or re.match(r"^[A-Za-z]:", name)):
                raise SystemExit(f"ERROR: unsafe or non-Java entry in resolution archive: {name}")
            if name in deleted:
                raise SystemExit(f"ERROR: resolution archive re-adds an Eaglercraft-deleted file: {name}")
            data = archive.read(name)
            if hashlib.sha256(data).hexdigest() != entries_by_path[name].get("sha256"):
                raise SystemExit(f"ERROR: resolution file SHA-256 mismatch: {name}")
            text = data.decode("utf-8")
            if has_conflict_markers(text):
                raise SystemExit(f"ERROR: resolution file still has conflict markers: {name}")
            target = merged_root.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            applied.append(name)
    remaining: list[str] = []
    for current, _dirs, files in os.walk(merged_root):
        current_path = Path(current)
        for file_name in files:
            if not file_name.endswith(".java"):
                continue
            source_path = current_path / file_name
            text = source_path.read_text(encoding="utf-8", errors="replace")
            if has_conflict_markers(text):
                remaining.append(source_path.relative_to(merged_root).as_posix())
    if remaining:
        raise SystemExit(
            f"ERROR: {len(remaining)} Java files still contain conflict markers after overlay: "
            + ", ".join(remaining[:10]))
    log(f"applied {len(applied)} curated resolution files; 0 conflict markers remain")
    return {
        "archive": archive_path.name,
        "sha256": archive_sha,
        "files_applied": len(applied),
        "applied_files": applied,
        "files_by_category": files_by_category,
        "remaining_conflict_marker_files": remaining,
    }


def three_way_merge(base_26_2: Path, final_26_2: Path, base_26_4: Path,
                    merged_26_4: Path, bundle: Path) -> dict:
    if merged_26_4.exists():
        shutil.rmtree(merged_26_4)
    shutil.copytree(base_26_4, merged_26_4)
    with zipfile.ZipFile(bundle) as archive:
        operations = json.loads(archive.read("operations.json"))["operations"]

    basename_index: dict[str, list[str]] = defaultdict(list)
    for current, _dirs, files in os.walk(base_26_4):
        current_path = Path(current)
        for name in files:
            if name.endswith(".java"):
                relative_path = current_path.joinpath(name).relative_to(base_26_4).as_posix()
                basename_index[name].append(relative_path)
    for candidates in basename_index.values():
        candidates.sort()

    clean = 0
    identical_base = 0
    conflicts: list[dict] = []
    deleted_modified: list[str] = []
    dropped: list[dict] = []
    renamed: list[dict] = []
    auto_resolved: list[dict] = []
    auto_resolved_hunks = 0
    add_over_existing: list[str] = []

    for operation in operations:
        relative = operation["path"]
        kind = operation["op"]
        target_relative = relative
        target = merged_26_4 / Path(*relative.split("/"))
        base_file = base_26_2 / Path(*relative.split("/"))
        final_file = final_26_2 / Path(*relative.split("/"))

        if kind == "delete":
            if target.exists():
                if base_file.exists() and sha256_file(target) == sha256_file(base_file):
                    target.unlink()
                    clean += 1
                else:
                    # Eaglercraft removed the file (for example telemetry); keep
                    # the deletion even if 26.4.1 still has the file.
                    target.unlink()
                    deleted_modified.append(relative)
            continue

        final_bytes = final_file.read_bytes()
        if kind == "modify":
            renamed_entry = None
            if not target.exists():
                # Mojang moved classes in 26.4 (for example blaze3d -> renderpearl).
                # Match a moved file by its unique basename before dropping it.
                candidates = basename_index.get(Path(relative).name, [])
                if len(candidates) == 1:
                    target_relative = candidates[0]
                    target = merged_26_4 / Path(*target_relative.split("/"))
                    renamed_entry = {"from": relative, "to": target_relative, "result": "merged"}
                    renamed.append(renamed_entry)
                else:
                    dropped.append({
                        "path": relative,
                        "reason": "file-absent-in-26.4",
                        "same_name_candidates": len(candidates),
                    })
                    continue
            if base_file.exists() and target.read_bytes() == base_file.read_bytes():
                target.write_bytes(final_bytes)
                identical_base += 1
                if renamed_entry is not None:
                    renamed_entry["result"] = "identical-base"
                continue
            if not base_file.exists():
                target.write_bytes(final_bytes)
                conflicts.append({"path": target_relative, "type": "missing-26.2-base", "hunks": 1})
                continue
            completed = subprocess.run(
                ["git", "merge-file", "-p", "--diff3",
                 "-L", "26.4.1", "-L", "26.2-base", "-L", "eaglercraft-26.2",
                 str(target), str(base_file), str(final_file)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            if completed.returncode < 0 or completed.returncode > 127:
                raise SystemExit(f"ERROR: git merge-file failed on {relative}: {completed.stderr.decode()}")
            if completed.returncode == 0:
                target.write_bytes(completed.stdout)
                clean += 1
                if renamed_entry is not None:
                    renamed_entry["result"] = "clean"
                continue
            if not completed.stdout:
                raise SystemExit(
                    f"ERROR: git merge-file reported {completed.returncode} conflicts on {relative} but wrote no output")
            resolved_text, resolved_count, remaining_count = auto_resolve_conflicts(
                completed.stdout.decode("utf-8"))
            target.write_text(resolved_text, encoding="utf-8")
            auto_resolved_hunks += resolved_count
            if resolved_count:
                auto_resolved.append({
                    "path": target_relative,
                    "resolved_hunks": resolved_count,
                    "remaining_hunks": remaining_count,
                })
            if remaining_count == 0:
                clean += 1
                if renamed_entry is not None:
                    renamed_entry["result"] = "clean-after-auto-resolve"
            else:
                entry = {
                    "path": target_relative,
                    "type": "content",
                    "hunks": remaining_count,
                    "resolved_hunks": resolved_count,
                }
                if renamed_entry is not None:
                    entry["renamed_from"] = relative
                    renamed_entry["result"] = "conflict"
                conflicts.append(entry)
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

    if dropped:
        patterns = []
        for item in dropped:
            item["referenced_by"] = []
            class_name = Path(item["path"]).stem
            patterns.append((re.compile(rf"\b{re.escape(class_name)}\b"), item))
        for current, _dirs, files in os.walk(merged_26_4):
            current_path = Path(current)
            for name in files:
                if not name.endswith(".java"):
                    continue
                source_path = current_path / name
                try:
                    text = source_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                rel_path = source_path.relative_to(merged_26_4).as_posix()
                for pattern, item in patterns:
                    if pattern.search(text):
                        item["referenced_by"].append(rel_path)
        for item in dropped:
            item["referenced_by"] = sorted(set(item["referenced_by"]))

    result = {
        "clean": clean,
        "identical_base": identical_base,
        "conflict_count": len(conflicts),
        "conflict_hunks": sum(item["hunks"] for item in conflicts if item["type"] == "content"),
        "conflicts": conflicts,
        "deleted_modified": deleted_modified,
        "add_over_existing": add_over_existing,
        "auto_resolved_hunks": auto_resolved_hunks,
        "auto_resolved": auto_resolved,
        "renamed": renamed,
        "dropped": dropped,
    }
    log(f"merge complete: clean={clean} identical_base={identical_base} "
        f"conflicts={len(conflicts)} (content hunks={result['conflict_hunks']}) "
        f"deleted_modified={len(deleted_modified)} "
        f"auto_resolved_hunks={auto_resolved_hunks} renamed={len(renamed)} dropped={len(dropped)}")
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
    parser.add_argument("--resolutions", type=Path, required=True,
                        help="curated 26.4 Java overlay archive (tools/26.4-resolutions.zip)")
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
    baseline_fixes = apply_decompiler_fixes(merged)
    resolutions = apply_resolutions(merged, args.resolutions, merge_result.get("deleted_modified", []))
    for relative in merge_result.get("deleted_modified", []):
        if merged.joinpath(*relative.split("/")).exists():
            raise SystemExit(f"ERROR: Eaglercraft-deleted file present after overlay: {relative}")
    conflicted_paths = {
        item["path"] for item in merge_result["conflicts"]
        if item["type"] in ("content", "add-over-existing", "missing-26.2-base")
    }
    applied_set = set(resolutions["applied_files"])
    resolutions["conflicted_files_resolved"] = len(applied_set & conflicted_paths)
    resolutions["other_files_fixed"] = len(applied_set - conflicted_paths)
    log(f"curated resolutions: {resolutions['conflicted_files_resolved']} merge-conflict files, "
        f"{resolutions['other_files_fixed']} other javac fixes "
        f"(categories: {resolutions['files_by_category']})")
    dropped_names = [Path(item["path"]).stem for item in merge_result["dropped"]]
    post_overlay_refs = scan_class_references(merged, dropped_names)
    for item in merge_result["dropped"]:
        item["referenced_by_after_resolutions"] = post_overlay_refs[Path(item["path"]).stem]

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
        "status": "ported-with-resolutions",
        "baseline_fixes": baseline_fixes,
        "resolutions": resolutions,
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
        log(f"NOTE: {merge_result['conflict_count']} raw merge conflicts were resolved by the curated overlay "
            f"({resolutions['conflicted_files_resolved']} conflict files, "
            f"{resolutions['other_files_fixed']} other javac fixes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
