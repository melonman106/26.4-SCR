#!/usr/bin/env python3
"""Verify that the 26.4 SRC has every item, block and mob of Minecraft 26.4.1.

The script runs three checks:

1. Registry check.  It compares every ``public static final`` field (name and
   JVM descriptor) of ``Items``, ``Blocks`` and ``EntityTypes`` in the compiled
   project (``game/build/classes/java/main``) with the same fields in the
   official Minecraft 26.4.1 client JAR.  Any item, block or entity type that
   the official client has and the project does not is reported as missing.

2. Resource check.  Every item definition, block state and entity loot table
   of the 26.4.1 client JAR must be in the project resources, every model the
   item definitions and block states reference must exist, and every item,
   block and mob must have a name in ``en_us.json``.  With ``--base-jar`` (the
   26.2 client JAR) the content added since 26.2, which includes 26.3 and the
   26.4 "Deep Freeze" drop, is listed and its names are checked too.

3. Deep Freeze check.  The 26.4 blocks and items, the Frostbite entity
   textures and the sound events of the new blocks, Frostbite and Ice Ball
   with their OGG files must be present.

The exit code is 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REGISTRIES = (
    ("items", "net.minecraft.world.item.Items"),
    ("blocks", "net.minecraft.world.level.block.Blocks"),
    ("mobs (entity types)", "net.minecraft.world.entity.EntityTypes"),
)

ITEMS_PREFIX = "assets/minecraft/items/"
STATES_PREFIX = "assets/minecraft/blockstates/"
LOOT_PREFIX = "data/minecraft/loot_table/entities/"

# Minecraft 26.4 "Deep Freeze" (released 2026-12-08) content.
DEEP_FREEZE_BLOCKS = (
    "brittle_ice",
    "calcite_pillar",
    "calcite_slab",
    "calcite_stairs",
    "calcite_wall",
    "chiseled_packed_ice",
    "chiseled_soulshale",
    "ice_crystal",
    "icicle",
    "packed_ice_bricks",
    "packed_ice_brick_slab",
    "packed_ice_brick_stairs",
    "packed_ice_brick_wall",
    "polished_calcite",
    "polished_calcite_slab",
    "polished_calcite_stairs",
    "polished_calcite_wall",
    "polished_calcite_bricks",
    "polished_calcite_brick_slab",
    "polished_calcite_brick_stairs",
    "polished_calcite_brick_wall",
    "snow_bricks",
    "snow_brick_slab",
    "snow_brick_stairs",
    "snow_brick_wall",
)
DEEP_FREEZE_ITEMS = (
    "frostbite_spawn_egg",
    "ice_ball",
    "music_disc_flurry",
)
DEEP_FREEZE_MOB = "frostbite"
MOB_TEXTURES = (
    "assets/minecraft/textures/entity/zombie/frostbite.png",
    "assets/minecraft/textures/entity/zombie/frostbite_baby.png",
    "assets/minecraft/textures/entity/zombie/frostbite_outer_layer.png",
)
REQUIRED_SOUND_EVENTS = (
    "block.brittle_ice.break",
    "block.ice_crystal.break",
    "entity.frostbite.ambient",
    "entity.frostbite.hurt",
    "entity.frostbite.death",
    "entity.frostbite.throw",
    "entity.ice_ball.throw",
)
WALL_BANNER_EXCEPTIONS = tuple(
    f"{color}_wall_banner"
    for color in (
        "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink",
        "gray", "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black",
    )
)

FIELD_RE = re.compile(r"^\s*public static final\s+.+?\s+([A-Z][A-Z0-9_]+);\s*$")
DESCRIPTOR_RE = re.compile(r"^\s*descriptor:\s*(\S+)\s*$")


def find_javap(explicit: str | None) -> str:
    if explicit:
        return explicit
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home) / "bin" / ("javap.exe" if os.name == "nt" else "javap")
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("javap")
    if not found:
        raise SystemExit("ERROR: javap not found; run with a JDK on PATH or set JAVA_HOME")
    return found


def registry_fields(javap: str, target: Path, class_name: str, compiled: bool = False) -> dict[str, str]:
    """Return {field name: JVM descriptor} for the public static final fields."""
    if compiled:
        command = [javap, "-p", "-s", str(target)]
    else:
        command = [javap, "-p", "-s", "-cp", str(target), class_name]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"javap failed for {class_name}: {result.stderr.strip() or result.stdout.strip()}"
        )
    fields: dict[str, str] = {}
    pending: str | None = None
    for line in result.stdout.splitlines():
        match = FIELD_RE.match(line)
        if match:
            pending = match.group(1)
            continue
        match = DESCRIPTOR_RE.match(line)
        if match and pending is not None:
            fields.setdefault(pending, match.group(1))
        pending = None
    if not fields:
        raise RuntimeError(f"no public static final fields found in {target}")
    return fields


def collect_models(node: object, found: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "model" and isinstance(value, str):
                found.add(value)
            else:
                collect_models(value, found)
    elif isinstance(node, list):
        for value in node:
            collect_models(value, found)


def model_resource(model_id: str) -> str:
    namespace, _, path = model_id.partition(":")
    if not path:
        namespace, path = "minecraft", namespace
    return f"assets/{namespace}/models/{path}.json"


def jar_json_files(names: set[str], prefix: str) -> list[str]:
    return sorted(name for name in names if name.startswith(prefix) and name.endswith(".json"))


def resource_id(rel_path: str) -> str:
    return rel_path.rsplit("/", 1)[1][: -len(".json")]


def check_resource_tree(
    resources: Path, item_defs: list[str], block_states: list[str], loot_tables: list[str], stats: dict[str, int], problems: list[str]
) -> None:
    """Check the project resources for the given 26.4.1 JAR resource lists."""
    checked_models: set[str] = set()
    for rel in [*item_defs, *block_states]:
        path = resources / rel
        if not path.is_file():
            kind = "block state" if rel in block_states else "item definition"
            problems.append(f"{kind} missing: {rel}")
            continue
        stats["files"] += 1
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            problems.append(f"resource unreadable: {rel} ({error})")
            continue
        models: set[str] = set()
        collect_models(data, models)
        for model in sorted(models):
            model_rel = model_resource(model)
            stats["model_refs"] += 1
            checked_models.add(model_rel)
            if not (resources / model_rel).is_file():
                problems.append(f"model missing: {model_rel} (from {rel})")
    stats["model_files"] = len(checked_models)

    for rel in loot_tables:
        stats["loot_tables"] += 1
        if not (resources / rel).is_file():
            problems.append(f"entity loot table missing: {rel}")


def check_names(
    resources: Path,
    item_ids: list[str],
    block_ids: list[str],
    entity_fields: list[str],
    stats: dict[str, int],
    problems: list[str],
    label: str,
) -> None:
    lang_path = resources / "assets" / "minecraft" / "lang" / "en_us.json"
    try:
        lang = json.loads(lang_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        problems.append(f"language file unreadable: {lang_path} ({error})")
        return
    for item_id in item_ids:
        stats["names"] += 1
        if f"item.minecraft.{item_id}" not in lang and f"block.minecraft.{item_id}" not in lang:
            problems.append(f"{label} name missing in en_us.json: item.minecraft.{item_id} or block.minecraft.{item_id}")
    for block_id in block_ids:
        if block_id in WALL_BANNER_EXCEPTIONS or block_id in ("item_frame", "glow_item_frame"):
            continue
        stats["names"] += 1
        if f"block.minecraft.{block_id}" not in lang:
            problems.append(f"{label} name missing in en_us.json: block.minecraft.{block_id}")
    for field in entity_fields:
        stats["names"] += 1
        if f"entity.minecraft.{field.lower()}" not in lang:
            problems.append(f"{label} name missing in en_us.json: entity.minecraft.{field.lower()}")


def check_deep_freeze(
    resources: Path,
    jar_items: set[str],
    jar_states: set[str],
    jar_entity_fields: dict[str, str],
    stats: dict[str, int],
    problems: list[str],
) -> None:
    for block in DEEP_FREEZE_BLOCKS:
        if f"assets/minecraft/blockstates/{block}.json" not in jar_states:
            problems.append(f"Deep Freeze block is not a 26.4.1 block state: {block}")
        if f"assets/minecraft/items/{block}.json" not in jar_items:
            problems.append(f"Deep Freeze block has no 26.4.1 item definition: {block}")
    for item in DEEP_FREEZE_ITEMS:
        if f"assets/minecraft/items/{item}.json" not in jar_items:
            problems.append(f"Deep Freeze item is not a 26.4.1 item definition: {item}")
    if DEEP_FREEZE_MOB.upper() not in jar_entity_fields:
        problems.append(f"Deep Freeze mob is not a 26.4.1 entity type: {DEEP_FREEZE_MOB}")

    for texture in MOB_TEXTURES:
        stats["other"] += 1
        if not (resources / texture).is_file():
            problems.append(f"mob texture missing: {texture}")

    sounds_path = resources / "assets" / "minecraft" / "sounds.json"
    try:
        sounds = json.loads(sounds_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        problems.append(f"sounds.json unreadable: {sounds_path} ({error})")
        return
    sounds_root = resources / "assets" / "minecraft" / "sounds"
    for event in REQUIRED_SOUND_EVENTS:
        stats["other"] += 1
        entry = sounds.get(event)
        if not isinstance(entry, dict):
            problems.append(f"sound event missing in sounds.json: {event}")
            continue
        for sound in entry.get("sounds", []):
            name = sound.get("name") if isinstance(sound, dict) else sound
            if not isinstance(name, str):
                continue
            stats["sounds"] += 1
            if not (sounds_root / f"{name}.ogg").is_file():
                problems.append(f"sound file missing: assets/minecraft/sounds/{name}.ogg (event {event})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jar", type=Path, required=True, help="official Minecraft 26.4.1 client JAR")
    parser.add_argument("--base-jar", type=Path, default=None, help="official Minecraft 26.2 client JAR (lists 26.3/26.4 additions)")
    parser.add_argument("--project", type=Path, required=True, help="26.4 SRC project directory (compiled)")
    parser.add_argument("--javap", default=None, help="path to javap (default: $JAVA_HOME/bin/javap or PATH)")
    args = parser.parse_args()

    javap = find_javap(args.javap)
    classes_root = args.project / "game" / "build" / "classes" / "java" / "main"
    resources = args.project / "game" / "src" / "main" / "resources"
    problems: list[str] = []

    if not args.jar.is_file():
        raise SystemExit(f"ERROR: client JAR not found: {args.jar}")
    if args.base_jar is not None and not args.base_jar.is_file():
        raise SystemExit(f"ERROR: base client JAR not found: {args.base_jar}")
    if not classes_root.is_dir():
        raise SystemExit(f"ERROR: compiled classes not found: {classes_root} (run :game:compileJava first)")

    try:
        jar = zipfile.ZipFile(args.jar)
        jar_names = set(jar.namelist())
    except (OSError, zipfile.BadZipFile) as error:
        raise SystemExit(f"ERROR: cannot read client JAR {args.jar}: {error}")

    item_defs = jar_json_files(jar_names, ITEMS_PREFIX)
    block_states = jar_json_files(jar_names, STATES_PREFIX)
    loot_tables = jar_json_files(jar_names, LOOT_PREFIX)
    jar_item_ids = [resource_id(rel) for rel in item_defs]
    jar_block_ids = [resource_id(rel) for rel in block_states]
    if not item_defs or not block_states or not loot_tables:
        raise SystemExit(f"ERROR: {args.jar} does not look like a Minecraft client JAR")

    print(f"client JAR : {args.jar}")
    if args.base_jar is not None:
        print(f"base JAR   : {args.base_jar}")
    print(f"project    : {args.project}")
    print()

    # 1. Registry check.
    print("Registry check (official Minecraft 26.4.1 client JAR vs compiled project)")
    jar_entity_fields: dict[str, str] = {}
    for label, class_name in REGISTRIES:
        jar_fields = registry_fields(javap, args.jar, class_name)
        if class_name == "net.minecraft.world.entity.EntityTypes":
            jar_entity_fields = jar_fields
        class_file = classes_root / (class_name.replace(".", "/") + ".class")
        if not class_file.is_file():
            problems.append(f"compiled registry class missing: {class_file}")
            print(f"  {label:<20} FAILED (compiled class missing)")
            continue
        project_fields = registry_fields(javap, class_file, class_name, compiled=True)
        missing = sorted(set(jar_fields) - set(project_fields))
        extra = sorted(set(project_fields) - set(jar_fields))
        mismatched = sorted(
            name for name in jar_fields if name in project_fields and jar_fields[name] != project_fields[name]
        )
        print(
            f"  {label:<20} {len(jar_fields):>5} in 26.4.1 JAR, {len(project_fields):>5} in project, "
            f"{len(missing)} missing, {len(mismatched)} type mismatches, {len(extra)} extra"
        )
        for name in missing:
            problems.append(f"{label} missing: {name} ({jar_fields[name]})")
        for name in mismatched:
            problems.append(
                f"{label} type mismatch: {name} is {project_fields[name]}, 26.4.1 has {jar_fields[name]}"
            )
        for name in extra:
            print(f"    note: extra field not in 26.4.1: {name}")

    # 2. Resource check.
    print()
    print("Resource check (26.4.1 client JAR resources vs project resources)")
    stats = {"files": 0, "model_refs": 0, "model_files": 0, "loot_tables": 0, "names": 0, "other": 0, "sounds": 0}
    check_resource_tree(resources, item_defs, block_states, loot_tables, stats, problems)
    check_names(resources, jar_item_ids, jar_block_ids, sorted(jar_entity_fields), stats, problems, "26.4.1")
    print(
        f"  {len(item_defs)} item definitions, {len(block_states)} block states, {len(loot_tables)} entity loot tables, "
        f"{len(jar_entity_fields)} entity names: {stats['files']} files, {stats['model_refs']} model references "
        f"in {stats['model_files']} model files, {stats['names']} names checked"
    )

    if args.base_jar is not None:
        try:
            base = zipfile.ZipFile(args.base_jar)
            base_names = set(base.namelist())
            base_entity_fields = registry_fields(javap, args.base_jar, "net.minecraft.world.entity.EntityTypes")
        except (OSError, RuntimeError, zipfile.BadZipFile) as error:
            raise SystemExit(f"ERROR: cannot read base client JAR {args.base_jar}: {error}")
        new_item_ids = sorted(set(jar_item_ids) - {resource_id(rel) for rel in jar_json_files(base_names, ITEMS_PREFIX)})
        new_block_ids = sorted(set(jar_block_ids) - {resource_id(rel) for rel in jar_json_files(base_names, STATES_PREFIX)})
        new_loot = len(loot_tables) - len(jar_json_files(base_names, LOOT_PREFIX))
        new_entities = sorted(set(jar_entity_fields) - set(base_entity_fields))
        new_names = {"names": 0}
        check_names(resources, new_item_ids, new_block_ids, new_entities, new_names, problems, "added since 26.2")
        print(
            f"  added since 26.2: {len(new_block_ids)} block states, {len(new_item_ids)} item definitions, "
            f"{new_loot} entity loot tables, {len(new_entities)} entity types ({', '.join(e.lower() for e in new_entities)}); "
            f"{new_names['names']} names checked"
        )

    # 3. Deep Freeze check.
    print()
    print("26.4 Deep Freeze check")
    deep_freeze_stats = {"other": 0, "sounds": 0}
    check_deep_freeze(resources, set(item_defs), set(block_states), jar_entity_fields, deep_freeze_stats, problems)
    print(
        f"  {len(DEEP_FREEZE_BLOCKS)} blocks, {len(DEEP_FREEZE_BLOCKS) + len(DEEP_FREEZE_ITEMS)} items, 1 mob: "
        f"{deep_freeze_stats['other']} textures/sound events, {deep_freeze_stats['sounds']} sound files checked"
    )
    print()

    if problems:
        print(f"FAILED: {len(problems)} problem(s)")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("OK: all items, blocks and mobs of Minecraft 26.4.1 are present in the project.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
