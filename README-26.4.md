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
5. Adds resources from the 26.4.1 JAR and the 26.4 EPK asset tree, then applies
   `tools/26.4-web-overlay.zip` (`tools/apply_26_4_web_overlay.py`). The overlay
   carries the ported WebGL2/TeaVM backend, SDL keyboard/mouse input bridge,
   game bridge files, adapted 26.4 terrain shader files (`terrain.vsh` and
   `chunksection.glsl`) and standalone linker changes. `game/build.gradle.kts`
   library versions are updated from the official 26.4.1 launcher version JSON
   on `piston-meta.mojang.com` (pinned by SHA-1). The small `version.json`
   inside `client.jar` has no library list.
6. Runs `:game:compileJava` with `-PeaglerJavaRelease=25` (26.4
   `authlib`/`datafixerupper` ship Java 25 class files; the skeleton defaults to
   release 24 for TeaVM). This step gates the job.
7. Runs `tools/verify_26_4_content.py` on the compiled project and the two
   client JARs. It compares every `public static final` field (name and JVM
   descriptor) of `Items`, `Blocks` and `EntityTypes` in the compiled project
   with the official 26.4.1 client JAR, so a missing item, block or mob fails
   the job. It also checks that every item definition, block state and entity
   loot table of the 26.4.1 JAR is in the project resources with the models it
   references, that every item, block and mob has an `en_us.json` name, that
   the content added since 26.2 is named, and that the 26.4 Deep Freeze
   Frostbite textures and the new block, Frostbite and Ice Ball sound events
   with their OGG files exist. The log is saved as `content-check.log` and
   shown in the job summary, also when the check fails.
8. If the checks pass, the workflow builds the standalone HTML client. The
   client and server link with TeaVM fast-analysis mode
   (`EAGLER_FAST_ANALYSIS=1`, `EAGLER_SERVER_FAST_ANALYSIS=1`) and the HTML
   builder writes the log to `html-build.log`.

Artifacts: `eaglercraft-26.4-src` (the SRC project, port report, 26.4 bundle,
26.4 EPK files), `eaglercraft-26.4-compile-log` (the Gradle compile log and
`content-check.log`),
`eaglercraft-26.4-html-log` (the standalone HTML build log when that step
runs) and, when produced, `eaglercraft-26.4-standalone`. The run summary lists
up to 120 raw conflicted files (all resolved by the overlay; full data in
`port-report.json`), moved and dropped files, and a table of compile errors
when the compile fails.

## Current result

- The SRC contains every item, block and mob of the official 26.4.1 client.
  `tools/verify_26_4_content.py` found all 1281 `Items`, 936 `Blocks` and 163
  `EntityTypes` fields identical to the 26.4.1 client JAR (0 missing, 0 type
  mismatches, 0 extra). It also found all 1686 item definitions, 1313 block
  states, 110 entity loot tables and their 5146 model references (4027 model
  files) and 3144 names in the project resources. The content added since
  26.2, which includes 26.3 and 26.4, is 115 block states, 149 item
  definitions, 1 entity loot table and 5 entity types (cushion, frostbite,
  ice_ball, poplar_boat, poplar_chest_boat); its 269 names are present. This
  includes the 26.4 Deep Freeze content: 25 new blocks (Icicle, Ice Crystal,
  Brittle Ice, Snow Bricks, Packed Ice Bricks, the calcite set, Chiseled
  Soulshale), 28 new items (with Ice Ball, Frostbite Spawn Egg and the Flurry
  music disc), the Frostbite mob and the Ice Ball entity, with the Frostbite
  textures and 22 new sound files. A local creative world accepted `/give`
  for Icicle, Ice Crystal, Brittle Ice, Snow Bricks, Packed Ice Bricks,
  Calcite Pillar and the Flurry disc; `/summon minecraft:frostbite` reported
  `Summoned new Frostbite` and an entity selector found the Frostbite;
  `/setblock` placed Ice Crystal and Brittle Ice. The workflow now runs this
  check after every compile.
- The port step and the gating `:game:compileJava` step pass for the pinned
  26.2 and 26.4.1 inputs.
- The overlay applies 136 files and deletes 20 obsolete WebGPU backend files.
  It includes all local game fixes (offline authlib, hosted input, worldgen,
  decompiler fixes, debug-log cleanup) plus `KeyboardConstants` SDL scancode
  and SDL keycode mappings, the 26.4.1 version strings and the adapted 26.4
  terrain shaders.
- The standalone HTML build produces `release-26.4/eaglercraft-26.4-src.html`
  and the optional music resource pack. GitHub Actions runs uploaded
  `eaglercraft-26.4-standalone` (about 182 MB, including the HTML client and
  music resource pack), `eaglercraft-26.4-html-log` and `eaglercraft-26.4-src`,
  but the HTML step exited with code 1 after writing both files. The lean size
  guard in `wasm-toolchain/build-single-html.js` was still 90,000,000 bytes,
  while the 26.4.1 `assets.epk` (86.5 MB) and `sounds.epk` (25.9 MB) make the
  q11 HTML 189,985,029 bytes. The step uses `continue-on-error`, so the job
  still reported success. The overlay now sets the guard to 200,000,000 bytes,
  about 10 MB of headroom; an HTML with music embedded (about 244 MB) still
  fails it.
- Local verification of the same build: the client boots, creates and joins a
  world, renders terrain and sky with 224 shaders (0 failed), accepts keyboard
  movement and mouse look, shows `W`, `A`, `S`, `D` and `Space` in the
tutorial, and saves the world in IndexedDB. On the cloud test browser (AMD
  Vega 8, ANGLE D3D11) it ran at about 10-14 FPS; real hardware performance
  was not measured.
- The WebGL2 backend now caches redundant GL state (texture parameters, sampler
  unit setup, pipeline state, texture unit bindings) and sets program sampler
  uniforms once. In a same-world A/B check on the cloud test browser, GL calls
  per draw fell from about 12.4 to 5.0, with unchanged rendering. That browser
  stayed GPU-bound at about 5-6 FPS, so no local-hardware FPS gain is claimed.
- Version labels and the server handshake now report 26.4.1: the tab title and
  `projectForkVersion` are `26.4.1 U1` (menu brand `Eaglercraft 26.4.1 U1`),
  the Eaglercraft handshake and LAN host string send `26.4.1`, and the other
  `26.2` labels, logs and default build filenames now say `26.4.1`.
- Keyboard events now carry an SDL keycode in `hostScancode`, so Backspace,
  Delete, arrows, Home/End, Page Up/Down, F-keys and keypad keys work in text
  boxes, chat and menu navigation.
- Singleplayer shutdown no longer deadlocks when quitting from the pause menu:
  the stop request clears the pause flag that parked the worldgen executor, so
  saving completes and the worker stops instead of hitting the 30 s timeout.
- The WebGL2 encoder now skips the uniform loop for clean draws in the same
  render pass, walks only the newly written uniforms, and caches the
  element-array buffer binding. This cuts JS-side work per draw; real Chromebook
  FPS was not measured.
- Local check of this build: the tab title and menu show `26.4.1 U1`,
  Backspace edits the profile name and chat input, a saved world loads, the
  player can die and respawn, and Save and Quit to Title stops the worker in
  about 2.5 s (no 30 s timeout).
- Joining Minecraft 26.4 servers works through a protocol fallback. The client
  asks for 26.4.1 (protocol 779) first. If the server rejects it with an
  `outdated_client`/`Incompatible client` message that names 26.4, or if a 779
  EaglerX login is closed without a message (a 26.4-only proxy), the client
  reconnects once with 26.4 (protocol 778) and remembers that protocol in the
  server entry (`eaglerGameProtocol`, saved only when it is not the native
  one). A disconnect-stage fallback is allowed once per join until the player
  is in the world, so contradictory kick messages cannot loop the client. On
  778 connections the in-game game rules screen applies changes with
  `/gamerule <id> <value>` because 26.4 reads a resource location in
  `ServerboundSetGameRulePacket` where 26.4.1 reads a registry id.
- EaglerX v3+ login and completion `SERVER_ERROR`/`SERVER_DENY_LOGIN` packets
  carry a `u16` string length. The client used a `u8` length for v4/v5, so a
  JSON kick message started with a control byte and the required version could
  not be read. The handshake now decodes the real message, for example
  `{"translate":"multiplayer.disconnect.outdated_client","with":[{"text":"1.7.2-26.4"}]}`.
- Registry load error reporting no longer fails on TeaVM: `RegistryDataLoader`
  and `TextureAtlas` used `printf`/`String.format` with `%n`, which TeaVM's
  formatter rejects (`UnknownFormatConversionException`). They now use `\n`, so
  the real registry error is logged.
- Local browser check of the fallback: on `wss://mc.nsvluna.com` and
  `wss://fkas.online` the client sent 779, received
  `outdated_client ... 1.7.2-26.4`, logged `retrying with protocol 778`, and
  opened a second WebSocket with CLIENT_VERSION protocol 778. The nsvluna 778
  login then reached registry sync; that limbo server's
  `minecraft:block_transformer` data sends a Vec3i `offset` as an NBT string
  (`TAG_String` `\u0000\u0001\u0000`) instead of an int array and the client
  rejects the entry. `wss://mc.archyverse.org` still joined directly with 779
  (no retry).

## Limits

- No server named "ECT" was found in the public Eaglercraft server lists, so no
  ECT entry was added. Servers that accept the 26.4.1 Eaglercraft handshake can
  be added under Multiplayer.
- The 26.4 fallback was verified up to EaglerX login and (on nsvluna) to
  registry sync. No public Paper 26.4 world server was available to complete a
  full 778 join, and `/gamerule` on a 778 connection was not run in-game on an
  operator account.

- The 26.2 patcher only accepts the exact 26.2 client JAR and bundle. The
  workflow removes that pin gate by computing the 26.4.1 values, but the game
  changes between 26.2 and 26.4.1 are not zero: `port-report.json` lists every
  file whose raw merge conflicted. The curated overlay resolves them for the
  pinned 26.2 and 26.4.1 inputs. If an input changes, the overlay and its 209
  files must be reviewed and updated; the port fails if conflict markers remain.
  Dropped 26.2 classes (for example `DynamicTexture`, `Crypt`, `GLX`,
  `GlslPreprocessor`, `MultiplayerOptionsScreen`, and `ImprovedNoise`) were
  adapted or removed in the overlay so they no longer block javac.
- The standalone HTML step stays diagnostic (`continue-on-error`). Check its
  outcome and `eaglercraft-26.4-html-log` if the HTML artifact is missing. It
  uses fast-analysis linking for the client and server to fit the runner's
  memory limit. Fast-analysis links stay on TeaVM SIMPLE optimization: FULL
  optimization with fast analysis produced Wasm that failed validation, so
  that experiment was reverted.
- The overlay favors a compiling tree over preserving every Eaglercraft hunk.
  Its manifest marks 21 files as `vanilla-26.4.1-revert`: Eaglercraft changes
  there did not fit the 26.4.1 refactor and pure 26.4.1 code was used (for
  example `RenderTarget`, `GlBuffer`, `NoiseChunk`, `NoiseBasedChunkGenerator`,
  `PlacedFeature`, `PostChain`, and `TextureManager`). It also restores
  `PlayerSocialManager`/`FriendsService` setup in `Minecraft.java` because
  26.4.1 UI classes still call `getPlayerSocialManager()`.
- The HTML step also passes `-PeaglerJavaRelease=25` (through
  `ORG_GRADLE_PROJECT_eaglerJavaRelease`), so Gradle can resolve the 26.4
  libraries there too. It is not yet known whether the skeleton's TeaVM 0.13.1
  accepts Java 25 class files (class file version 69); the 26.2 skeleton was
  verified at release 24.
- The 26.2 resource overlay is not used for 26.4 (it is pinned to the 26.2
  JAR). Resources come from the 26.4.1 client JAR plus the extracted 26.4 EPK.
- The compile step is required. The HTML step is diagnostic
  (`continue-on-error`), so review its outcome even when the job succeeds.
  Runtime browser checks were done on the local build, not on the CI artifact.
