# Surge XT Headless WebAssembly Engine

A headless (no UI) WebAssembly build of the Surge XT `surge-common` DSP engine,
maintained by Signals & Sorcery.

> **License / attribution.** This is a modified fork of
> [Surge XT](https://github.com/surge-synthesizer/surge) and is distributed under
> the **GNU GPL v3 or later**. Modified upstream files are marked with a
> "Modified by Signals & Sorcery" notice. This project is **not affiliated with
> or endorsed by the Surge Synth Team**.

## Build

```bash
./scripts/init-wasm-submodules.sh          # add --with-pybind11 for the parity oracle
source /path/to/emsdk/emsdk_env.sh         # Emscripten >= 3.1 with SIMD128
./scripts/build-wasm.sh                    # -> build-wasm/src/surge-wasm/surge_headless.{js,wasm}
node scripts/smoke-test-wasm.mjs           # renders Init + factory patches, checks NaN/Inf + timing
```

Output: `surge_headless.wasm` (~5.6 MB), `surge_headless.mjs` (ES module, default
export `createSurgeHeadless`) and `surge_headless.worklet.mjs`. Fixed 64 MB heap
(`ALLOW_MEMORY_GROWTH=0`), so memory views stay valid inside an AudioWorklet.

### In an AudioWorklet

Worklets cannot fetch or `import()` dynamically. Load `surge_headless.worklet.mjs`
with `audioWorklet.addModule()` before the host's processor; it registers
`globalThis.webInstruments["surge-xt"]` (`abi`, `kind: "emscripten"`, `license`,
`create`) and installs `performance`/`crypto` stand-ins the worklet scope lacks.
Pass a compiled `WebAssembly.Module` through `processorOptions` and instantiate it
synchronously in the factory's `instantiateWasm` hook. The build also supplies
`getentropy()`, because Emscripten refuses entropy inside worklets and Surge seeds
DSP noise from `std::random_device`. Verified in Chrome: preset load 6–7 ms,
20–45× realtime.

## C ABI

| Export | Description |
|---|---|
| `wasm_synth_get_block_size()` | Internal block size (32). Call `process_32` 4× per 128-frame Web Audio quantum. |
| `wasm_synth_create(float sr)` | Create engine; returns handle. |
| `wasm_synth_destroy(h)` | Free engine. |
| `wasm_synth_stage_asset(rel_path, bytes, len)` | Write a file under the virtual `/surge-data`. |
| `wasm_synth_refresh_assets(h)` | Rescan staged data (wavetables, etc.). |
| `wasm_synth_set_polyphony(h, n)` | Voice limit. |
| `wasm_synth_load_preset(h, bytes, len)` | Load an `.fxp` (CcnK/FPCh header stripped) synchronously. |
| `wasm_synth_midi_event(h, status, d1, d2)` | Raw MIDI 1.0 message. |
| `wasm_synth_process_32(h, outL, outR)` | Render 32 stereo frames into heap float buffers. |
| `wasm_synth_last_error()` | Message of the last C++ exception caught at the ABI (`create`, `load_preset`, `refresh_assets` report failure instead of throwing), or `""`. |
| `wasm_synth_source_info()` | License, repository and commit of this build's Corresponding Source. |

## Tooling

- `scripts/build_preset_manifest.py` – Phase 2 `preset-manifest.json` (category,
  osc/fx types, embedded wavetables, shuffle eligibility). `--include-3rdparty --compact`
  for the full library.
- `scripts/verify-dsp-parity.py` – renders 20 patches via native `surgepy` and via
  Wasm (`scripts/render-wasm-batch.mjs`), compares RMS (≤ 2 dB), spectral cosine
  (≥ 0.96), and Wasm timing (≤ 0.5 ms / 128 frames).
- `.github/workflows/wasm-ci.yml` – build, smoke test, manifest, web bundle, artifacts.

## Web release bundle

`scripts/package-web-release.sh <version>` (after `build-wasm.sh`) writes
`dist-web/surge-web-<version>.tar.gz` and its `.sha256`:

| Path | Contents |
|---|---|
| `plugins/` | `surge_headless.mjs`, `.wasm`, `.worklet.mjs` |
| `patches/` | `preset-manifest.json` plus exactly the factory `.fxp` files and wavetables it names, each checked against its SHA-256 |
| `LICENSE`, `SOURCE.md` | GPL-3.0-or-later; the source commit and how to rebuild it |
| `SHA256SUMS` | every file in the bundle |

The archive is reproducible: the same inputs give the same bytes. Serve `plugins/` and
`patches/` from the app's own origin, with headers that work under COOP/COEP.
`grimoire-web-serve` takes them as `GRIMOIRE_WEB_INSTRUMENTS` and `GRIMOIRE_WEB_PRESETS`.
Only factory presets are included; third-party patches have their own licences.

To publish, push a tag `wasm-v<version>`, for example `git tag wasm-v0.1.0 && git push origin wasm-v0.1.0`.
`.github/workflows/wasm-release.yml` then builds, smoke-tests and packages that tag, and creates a
GitHub release with the bundle. The tag's source archive sits on the same release, so
each binary ships next to its Corresponding Source.
