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

Output: `surge_headless.wasm` (~5.6 MB) + `surge_headless.js` (MODULARIZE,
`createSurgeHeadless`). Fixed 64 MB heap (`ALLOW_MEMORY_GROWTH=0`), so memory
views stay valid inside an AudioWorklet.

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

## Tooling

- `scripts/build_preset_manifest.py` – Phase 2 `preset-manifest.json` (category,
  osc/fx types, embedded wavetables, shuffle eligibility). `--include-3rdparty --compact`
  for the full library.
- `scripts/verify-dsp-parity.py` – renders 20 patches via native `surgepy` and via
  Wasm (`scripts/render-wasm-batch.mjs`), compares RMS (≤ 2 dB), spectral cosine
  (≥ 0.96), and Wasm timing (≤ 0.5 ms / 128 frames).
- `.github/workflows/wasm-ci.yml` – build, smoke test, manifest, artifacts.
