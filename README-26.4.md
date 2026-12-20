# Eaglercraft 26.4 SRC workflow

`.github/workflows/build-26.4-src.yml` makes a Minecraft 26.4.1 Eaglercraft
source project (SRC) from these inputs:

| Input | Source |
| --- | --- |
| Minecraft 26.4.1 client JAR | `piston-data.mojang.com` object `c51ee711...` (SHA-1 pinned) |
| Minecraft 26.2 client JAR | `piston-data.mojang.com` object `2dc72797...` (needed to rebuild the 26.2 patched baseline) |
| 26.4 offline client HTML | MediaFire `qa35hgcyic0n0rs` (the 26.4 EPK source) |
| 26.2 u2 patcher and inputs | this repository plus the pinned `Eaglercraft-26.2-u2-Setup.jar` kit |

## What the workflow does

1. Downloads the inputs and verifies their hashes.
2. `tools/extract_26_4_epk.py` decodes the EPW inside the 26.4 offline HTML and
   decompresses `assets.epk` and `lang.tmp.epk`.
3. `tools/port_26_4.py` decompiles the 26.2 and 26.4.1 JARs with Vineflower,
   rebuilds the accepted 26.2 patched source from the 26.2 source-patch bundle,
   and three-way merges those patches onto the 26.4.1 source (`git merge-file`).
   The merge script:
   - matches modified 26.2 files that Mojang moved in 26.4 (for example
     `com/mojang/blaze3d/opengl/GlBuffer.java` to
     `com/mojang/renderpearl/backend/opengl/GlBuffer.java`) by unique basename;
   - drops 26.2 modifications whose class no longer exists in 26.4.1 instead
     of writing an old file back into the source tree, and lists every merged
     file that still references a dropped class;
   - auto-resolves conflict hunks where the Eaglercraft side only adds explicit
     generic type arguments, casts, or imports. Type additions are applied to
     the 26.4 code where the same tokens exist (for example
     `new MinMaxBounds.Bounds<T>(...)` or `new HashMap<String, String>()`);
     imports are merged with the 26.4 imports;
   - keeps real conflicts as standard markers inside the merged Java files;
   - rewrites two decompiled methods (`VecDeltaCodec.tryEncode(PositionPath)` and
     the uniform-binding loop in `GlCommandEncoder`) where Vineflower 1.12.0
     leaves `SwitchBootstraps.typeSwitch` pseudo-syntax that javac rejects.
   It then exports a new 26.4 source-patch bundle and updates the patcher's
   pinned constants in `Main.java` and `PatchEngine.java`:
   client JAR size/SHA-1/SHA-256, `version.json` patterns, decompiled baseline
   manifest digest and file count, and the bundle SHA-256.
4. Rebuilds the patcher CLI and runs `create-dev` against the 26.4.1 JAR and the
   new 26.4 bundle. The output is the 26.4 SRC in `project-26.4/`.
5. Adds resources from the 26.4.1 JAR and the 26.4 EPK asset tree, and updates
   `game/build.gradle.kts` library versions from the official 26.4.1 launcher
   version JSON on `piston-meta.mojang.com` (pinned by SHA-1). The small
   `version.json` inside `client.jar` has no library list.
6. Runs `:game:compileJava` with `-PeaglerJavaRelease=25` as a diagnostic (26.4
   `authlib`/`datafixerupper` ship Java 25 class files; the skeleton defaults to
   release 24 for TeaVM). If it passes, it attempts a standalone HTML build with
   the skeleton's own builder.

Artifacts: `eaglercraft-26.4-src` (the SRC project, port report, 26.4 bundle,
26.4 EPK files), `eaglercraft-26.4-compile-log` (the Gradle compile log) and,
when produced, `eaglercraft-26.4-standalone`. The run summary lists up to 120
conflicted files (the full list is in `port-report.json`), moved and dropped
files, and a table of compile errors.

## Current result (run on commit `c4c72d9`)

- The job finishes green. The port step reports 348 clean merges, 178 files
  identical to the 26.2 base, **136 conflicted files (278 conflict hunks)**,
  90 auto-resolved type/import hunks, 8 moved files matched, 12 absent-in-26.4
  files dropped (7 of them still referenced in the merged tree), and 2
  baseline decompiler fixes.
- `create-dev` makes `project-26.4/`, resources are seeded, and the artifact is
  uploaded.
- `:game:compileJava` resolves all 26.4.1 libraries, then `javac` fails on the
  remaining conflict markers: 3,499 error lines in 134 files (down from 6,555
  error lines in 171 files before auto-resolution and the decompiler fixes).
  The run annotation shows the total error count and the first error per file;
  the summary shows the conflict file list and a compile error table; the full
  log is the `eaglercraft-26.4-compile-log` artifact.

## Limits

- The 26.2 patcher only accepts the exact 26.2 client JAR and bundle. The
  workflow removes that pin gate by computing the 26.4.1 values, but the game
  changes between 26.2 and 26.4.1 are not zero: `port-report.json` lists every
  file whose merge conflicted. Those files keep standard conflict markers and
  must be fixed by hand. Dropped 26.2 classes that are still referenced (for
  example `DynamicTexture`, `Crypt`, `GLX`, `GlslPreprocessor`,
  `MultiplayerOptionsScreen`, and `ImprovedNoise`) need equivalent 26.4 code.
- The HTML step also passes `-PeaglerJavaRelease=25` (through
  `ORG_GRADLE_PROJECT_eaglerJavaRelease`), so Gradle can resolve the 26.4
  libraries there too. It is not yet checked whether the skeleton's TeaVM 0.13.1
  accepts Java 25 class files (class file version 69); the 26.2 skeleton was
  verified at release 24.
- The 26.2 resource overlay is not used for 26.4 (it is pinned to the 26.2
  JAR). Resources come from the 26.4.1 client JAR plus the extracted 26.4 EPK.
- The compile and HTML steps are diagnostic. A failed compile is expected if
  conflicts remain or if the 26.2 platform code needs API updates for 26.4.1.
