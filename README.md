# Eaglercraft 26.4 SRC

This repository builds an Eaglercraft 26.4.1 source project (SRC) and a
standalone browser client from pinned build inputs stored in `inputs/`: the
official Minecraft 26.4.1 and 26.2 client JARs, the 26.2 u2 Setup kit, the
26.4.1 library version JSON, EaglerBinaryTools and the 26.4 EPK assets. The
build runs in GitHub Actions (`.github/workflows/build-26.4-src.yml`) and does
not download these inputs. (Java and npm build dependencies still come from
their usual package repositories.)

The game source is not stored in this repository. The workflow makes it on each
run: it ports the 26.2 Eaglercraft source patches to 26.4.1, creates the source
project with the patcher, applies the 26.4 web overlay, compiles the Java code,
checks the 26.4.1 content, and builds one standalone HTML file.

## Repository layout

| Path | Contents |
| --- | --- |
| `.github/workflows/build-26.4-src.yml` | CI workflow that builds the 26.4 SRC and the standalone HTML |
| `inputs/` | Pinned build inputs: client JARs, version JSON, Setup kit, EPK assets and EaglerBinaryTools |
| `tools/port_26_4.py` | Ports the 26.2 source patches to 26.4.1 and updates the patcher input pins |
| `tools/26.4-resolutions.zip` | Resolved Java files for the 26.4.1 merge |
| `tools/26.4-web-overlay.zip` | Web/TeaVM overlay: WebGL2 backend, game bridge files, join, credits and render optimisations, terrain shaders, linker changes |
| `tools/apply_26_4_web_overlay.py` | Applies the overlay to a generated source project |
| `tools/extract_26_4_epk.py` | Manual helper that extracts `assets.epk` and `lang.tmp.epk` from the 26.4 offline HTML (not used by CI) |
| `tools/verify_26_4_content.py` | Checks every 26.4.1 item, block, mob and related resource against the official client JAR |
| `tools/update_gradle_deps.py` | Copies library versions from the official 26.4.1 version JSON into `game/build.gradle.kts` |
| `patcher/` | Source-reconstruction patcher CLI, source-patch exporter, project skeleton files and release inputs |
| `wasm-toolchain/` | Standalone HTML packaging helpers |
| `GUIDE.md` | Guide for the generated game project: build outputs, memory limits, local hosting |

## Stored build inputs

All Minecraft and Eaglercraft inputs needed to rebuild the SRC project and the
standalone client are kept in `inputs/`. Every file has a pinned hash in the
workflow.

| Path | Contents |
| --- | --- |
| `inputs/client-26.4.jar` | Official Minecraft 26.4.1 client JAR |
| `inputs/client-26.2.jar` | Official Minecraft 26.2 client JAR used for the source port |
| `inputs/26.4.1.json` | Official 26.4.1 version JSON for library versions |
| `inputs/Eaglercraft-26.2-u2-Setup.jar` | Eaglercraft 26.2 u2 Setup kit: patch bundle, project skeleton, Vineflower, `sounds.epk` and `music.epk` |
| `inputs/EaglerBinaryTools.jar` | EPK decompiler used by the workflow |
| `inputs/26.4-epk/assets.epk.gz` | Gzip copy of the 26.4 `assets.epk` |
| `inputs/26.4-epk/lang.tmp.epk` | 26.4 language EPK |

The raw `assets.epk` is 120 MB, above the GitHub 100 MB file limit, so it is
stored as `assets.epk.gz` (about 83 MB). The workflow unpacks it and checks the
SHA-256 hash of the raw file. The 125 MB offline HTML is not stored because the
workflow only needs the EPK files from it.

## Build with GitHub Actions

Push to `main` (changes under `tools/`, `patcher/`, `inputs/` or the workflow
file), or run the workflow by hand from the Actions tab.

The workflow uses Java 17 for source extraction, Java 25 for compilation and
Node 24 for packaging. It writes these artifacts:

- `eaglercraft-26.4-standalone`: `eaglercraft-26.4-src.html` and
  `eaglercraft-26.4-music-resource-pack.zip`.
- `eaglercraft-26.4-src`: the generated source project and the port report.
- `eaglercraft-26.4-compile-log`: compile and content-check logs.
- `eaglercraft-26.4-html-log`: standalone HTML build log.

The standalone HTML build step is diagnostic (`continue-on-error`). Check its
outcome and log if the HTML artifact is missing.

## What the workflow does

1. Copies the pinned client JARs, version JSON, Setup kit and EPK inputs from
   `inputs/`, unpacks the Setup kit and the gzipped EPK, and checks every hash.
2. Extracts the 26.4 EPK asset archives into an asset tree.
3. Ports the 26.2 source patches to 26.4.1 with Vineflower 1.12.0 and the
   resolution overlay, then exports a 26.4 source-patch bundle.
4. Runs `create-dev` to make the 26.4 SRC project.
5. Seeds 26.4.1 resources, applies `tools/26.4-web-overlay.zip`, and updates
   the game library versions.
6. Compiles the game Java code (gating step).
7. Verifies all 26.4.1 items, blocks, mobs and related resources.
8. Builds the standalone HTML client.

## Local build of a generated project

After you have a generated source project (from `create-dev` or the patcher
GUI), use Java 25 and Node 24 in the project folder. The HTML build needs at
least 10 GiB of build memory plus memory for the system, and it expects the
26.2 Setup kit sound inputs where the workflow puts them: `sounds.epk` in
`target_teavm/build/web` and `target_teavm_wasm_gc/build/web`, and `music.epk`
in `target_teavm/build/web`. Set `ORG_GRADLE_PROJECT_eaglerJavaRelease=25`, or
the generated project defaults to Java 24 and the build fails. The workflow uses
TeaVM precise dependency analysis: the client build uses FULL optimization and
the server worker uses ADVANCED optimization. These commands match the workflow
(the kit path is relative to the project folder):

```sh
export ORG_GRADLE_PROJECT_eaglerJavaRelease=25
export EAGLER_BUILD_CAP_MIB=13312 EAGLER_LINK_CAP_MIB=13312 EAGLER_LINK_HEAP_MIB=11264
export EAGLER_SERVER_LINK_CAP_MIB=13312 EAGLER_SERVER_LINK_HEAP_MIB=11264 EAGLER_BUILD_XMX_MIB=11264
mkdir -p target_teavm/build/web target_teavm_wasm_gc/build/web
cp ../kit/inputs/sounds.epk target_teavm/build/web/sounds.epk
cp ../kit/inputs/music.epk target_teavm/build/web/music.epk
cp ../kit/inputs/sounds.epk target_teavm_wasm_gc/build/web/sounds.epk
npm ci --ignore-scripts --no-audit --no-fund
node wasm-toolchain/build-single-html.js --output eaglercraft-26.4-src.html
```

This runs the same builder as the CI workflow and writes one standalone HTML
file. Add `--music-pack-output eaglercraft-26.4-music-resource-pack.zip` to
also write the optional music resource pack. Run
`node wasm-toolchain/build-single-html.js --help` for all options. The build
leaves the multi-file website in `target_teavm_wasm_gc/build/web`.

See `GUIDE.md` for the patcher outputs, memory limits and local hosting.

## Credits

- Eaglercraft 26.4 port and build: melonman106, using o_xer's patcher.
- Based on EaglercraftX 1.8 by lax1dude and contributors.

## Licences

Minecraft and its resources are copyright Mojang Studios. This repository also
contains third-party components; keep their own licence and notice files with
them and check the relevant terms before sharing source or builds.
