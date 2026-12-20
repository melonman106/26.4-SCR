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
   - rewrites two decompiled methods (`VecDeltaCodec.tryEncode(PositionPath)` and
     the uniform-binding loop in `GlCommandEncoder`) where Vineflower 1.12.0
     leaves `SwitchBootstraps.typeSwitch` pseudo-syntax that javac rejects;
   - applies `tools/26.4-resolutions.zip` over the merged tree. The archive has
     `manifest.json` with the exact file list, category, and SHA-256 of each of
     its 209 resolved Java files: 134 raw conflict files plus 75 other files
     with 26.4.1 API/Eaglercraft ports and javac generic-inference fixes.
     The port verifies the manifest and stops on a missing, extra, duplicate,
     or mismatched entry, a conflict marker, or an Eaglercraft deletion that
     the overlay re-adds. Eaglercraft file deletions that conflict with a
     modified 26.4.1 file (the two telemetry screens) are honored and listed
     separately in the report.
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
6. Runs `:game:compileJava` with `-PeaglerJavaRelease=25` (26.4
   `authlib`/`datafixerupper` ship Java 25 class files; the skeleton defaults to
   release 24 for TeaVM). This step now gates the job. If it passes, the
   workflow attempts a diagnostic standalone HTML build with the skeleton's own
   builder and records its log as `html-build.log` with a failure annotation.

Artifacts: `eaglercraft-26.4-src` (the SRC project, port report, 26.4 bundle,
26.4 EPK files), `eaglercraft-26.4-compile-log` (the Gradle compile log),
`eaglercraft-26.4-html-log` (the standalone HTML build log when that step
runs) and, when produced, `eaglercraft-26.4-standalone`. The run summary lists
up to 120 raw conflicted files (all resolved by the overlay; full data in
`port-report.json`), moved and dropped files, and a table of compile errors
when the compile fails.

## Current result (run on commit `6d2e83e`)

- The job reports success, and the Java compile is now a required step. The
  port step reports 348 clean merges, 178 files identical to the 26.2 base,
  **134 raw merge-conflict files (278 conflict hunks)**, 90 auto-resolved
  type/import hunks, 8 moved files matched, 12 absent-in-26.4 files dropped,
  2 Eaglercraft deletions kept against 26.4.1 (the telemetry screens), and 2
  baseline decompiler fixes.
- The curated overlay applies 209 files: 113 `conflict-resolution`, 75
  `javac-or-eaglercraft-fix`, and 21 `vanilla-26.4.1-revert` as marked in its
  manifest. The 134 raw conflict files appear as 113 conflict-resolution and
  21 vanilla-revert entries. All entries are validated by category and
  SHA-256, and no conflict markers remain.
- `create-dev` makes `project-26.4/`, resources are seeded, and the artifact is
  uploaded.
- `:game:compileJava` (`-PeaglerJavaRelease=25`) **passes** in CI as a required
  step, so the job succeeds regardless of the diagnostic HTML build.
- The standalone HTML build is attempted because the Java compile passes. It
  fails with exit code 1 (diagnostic step, `continue-on-error`). The build now
  reaches the TeaVM/platform sources and cannot find 26.4-moved classes there
  (for example `GpuBuffer` and `IndexType` in `platform-teavm`
  `WebGL2CommandEncoder.java`). The log is uploaded as
  `eaglercraft-26.4-html-log` (about 8.8 KB). No standalone artifact is
  produced yet.

## Limits

- The 26.2 patcher only accepts the exact 26.2 client JAR and bundle. The
  workflow removes that pin gate by computing the 26.4.1 values, but the game
  changes between 26.2 and 26.4.1 are not zero: `port-report.json` lists every
  file whose raw merge conflicted. The curated overlay resolves them for the
  pinned 26.2 and 26.4.1 inputs. If an input changes, the overlay and its 209
  files must be reviewed and updated; the port fails if conflict markers remain.
  Dropped 26.2 classes (for example `DynamicTexture`, `Crypt`, `GLX`,
  `GlslPreprocessor`, `MultiplayerOptionsScreen`, and `ImprovedNoise`) were
  adapted or removed in the overlay so they no longer block javac.
- The Java compile passes and gates the job, but the standalone HTML build
  still fails with exit code 1 while compiling `platform-teavm` sources
  (`WebGL2CommandEncoder.java` cannot find 26.4-moved classes such as
  `GpuBuffer` and `IndexType`). The workflow records the tail of
  `html-build.log` in a failure annotation and uploads the log as the
  `eaglercraft-26.4-html-log` artifact. The `platform`/`platform-teavm` sources
  must be ported to the 26.4 APIs to get a standalone client.
- The overlay favors a compiling tree over preserving every Eaglercraft hunk.
  Its manifest marks 21 files as `vanilla-26.4.1-revert`: Eaglercraft changes
  there did not fit the 26.4.1 refactor and pure 26.4.1 code was used (for
  example `RenderTarget`, `GlBuffer`, `NoiseChunk`, `NoiseBasedChunkGenerator`,
  `PlacedFeature`, `PostChain`, and `TextureManager`). It also restores
  `PlayerSocialManager`/`FriendsService` setup in `Minecraft.java` because
  26.4.1 UI classes still call `getPlayerSocialManager()`. Runtime behavior of
  the compiled client is not tested.
- The HTML step also passes `-PeaglerJavaRelease=25` (through
  `ORG_GRADLE_PROJECT_eaglerJavaRelease`), so Gradle can resolve the 26.4
  libraries there too. It is not yet known whether the skeleton's TeaVM 0.13.1
  accepts Java 25 class files (class file version 69); the 26.2 skeleton was
  verified at release 24.
- The 26.2 resource overlay is not used for 26.4 (it is pinned to the 26.2
  JAR). Resources come from the 26.4.1 client JAR plus the extracted 26.4 EPK.
- The compile step is required. The HTML step is diagnostic
  (`continue-on-error`), so the job reports success while the HTML build fails;
  check the step outcome and the `Standalone HTML build failed` annotation.
