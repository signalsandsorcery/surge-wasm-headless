#!/usr/bin/env node
/**
 * Headless Surge XT WebAssembly Smoke Test & Quantum Benchmark
 *
 * Verifies:
 *  - Synth instantiation and block size (32 samples)
 *  - Staging external .wt wavetable assets into MEMFS (/surge-data)
 *  - Loading factory .fxp patches (60-byte CcnK/FPCh stripping -> sub3 loadRaw)
 *  - Real-time MIDI Note On / CC / Note Off rendering
 *  - Zero NaN / Inf samples and non-zero stereo RMS
 *  - Average render time per 128-sample Web Audio quantum vs 2.67 ms @ 48 kHz budget
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "..");

const WASM_JS = process.env.SURGE_WASM_JS ||
  path.join(ROOT, "build-wasm", "src", "surge-wasm", "surge_headless.js");

const require = createRequire(import.meta.url);
const createSurgeHeadless = require(WASM_JS);

const SAMPLE_RATE = 48000;
const QUANTUM_FRAMES = 128;
const BUDGET_MS = (QUANTUM_FRAMES / SAMPLE_RATE) * 1000; // 2.6667 ms

const TEST_PATCHES = [
  "resources/data/patches_factory/Basses/Bass 1.fxp",
  "resources/data/patches_factory/Basses/FM Bass 1.fxp",
  "resources/data/patches_factory/Leads/Acidofil.fxp",
  "resources/data/patches_factory/Pads/Assymetry.fxp",
  "resources/data/patches_factory/Keys/Artificial 1.fxp",
  "resources/data/patches_factory/Plucks/ACME.fxp",
  "resources/data/patches_factory/Polysynths/1804.fxp",
  "resources/data/patches_factory/Tutorials/Formula Modulator/07 The Prelude.fxp",
  "resources/data/patches_factory/Tutorials/Formula Modulator/11 Example - Reich - Piano Phase.fxp",
];

function allocCString(Module, str) {
  const len = Module.lengthBytesUTF8(str) + 1;
  const ptr = Module._malloc(len);
  Module.stringToUTF8(str, ptr, len);
  return ptr;
}

function stageAsset(Module, relPath, absPath) {
  const bytes = fs.readFileSync(absPath);
  const pathPtr = allocCString(Module, relPath);
  const bufPtr = Module._malloc(bytes.length);
  Module.HEAPU8.set(bytes, bufPtr);
  const ok = Module._wasm_synth_stage_asset(pathPtr, bufPtr, bytes.length);
  Module._free(bufPtr);
  Module._free(pathPtr);
  return Boolean(ok);
}

function loadPresetFile(Module, synth, absPath) {
  const bytes = fs.readFileSync(absPath);
  const bufPtr = Module._malloc(bytes.length);
  Module.HEAPU8.set(bytes, bufPtr);
  const ok = Module._wasm_synth_load_preset(synth, bufPtr, bytes.length);
  Module._free(bufPtr);
  return Boolean(ok);
}

function renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize, numQuanta = 375) {
  // 375 quanta * 128 frames = 48,000 frames = 1.0 second @ 48 kHz
  const subBlocksPerQuantum = QUANTUM_FRAMES / blockSize;
  let sumSqL = 0;
  let sumSqR = 0;
  let peak = 0;
  let badSamples = 0;
  let totalFrames = 0;

  // Trigger a C-major triad (C4, E4, G4)
  Module._wasm_synth_midi_event(synth, 0x90, 60, 100);
  Module._wasm_synth_midi_event(synth, 0x90, 64, 96);
  Module._wasm_synth_midi_event(synth, 0x90, 67, 92);

  const t0 = performance.now();
  for (let q = 0; q < numQuanta; q++) {
    if (q === 120) {
      // Mod wheel sweep mid-note
      Module._wasm_synth_midi_event(synth, 0xb0, 1, 80);
    }
    if (q === 260) {
      // Note off
      Module._wasm_synth_midi_event(synth, 0x80, 60, 0);
      Module._wasm_synth_midi_event(synth, 0x80, 64, 0);
      Module._wasm_synth_midi_event(synth, 0x80, 67, 0);
    }

    for (let s = 0; s < subBlocksPerQuantum; s++) {
      Module._wasm_synth_process_32(synth, outLPtr, outRPtr);
      const lIdx = outLPtr >> 2;
      const rIdx = outRPtr >> 2;
      for (let i = 0; i < blockSize; i++) {
        const l = Module.HEAPF32[lIdx + i];
        const r = Module.HEAPF32[rIdx + i];
        if (!Number.isFinite(l) || !Number.isFinite(r)) {
          badSamples++;
        } else {
          sumSqL += l * l;
          sumSqR += r * r;
          const a = Math.max(Math.abs(l), Math.abs(r));
          if (a > peak) peak = a;
        }
        totalFrames++;
      }
    }
  }
  const elapsedMs = performance.now() - t0;

  const rmsL = Math.sqrt(sumSqL / totalFrames);
  const rmsR = Math.sqrt(sumSqR / totalFrames);
  const msPerQuantum = elapsedMs / numQuanta;

  return { rmsL, rmsR, peak, badSamples, msPerQuantum, elapsedMs };
}

async function main() {
  console.log(`Loading Wasm module: ${WASM_JS}`);
  const Module = await createSurgeHeadless();

  const blockSize = Module._wasm_synth_get_block_size();
  if (blockSize !== 32) {
    throw new Error(`Expected BLOCK_SIZE=32, got ${blockSize}`);
  }
  console.log(`Verified BLOCK_SIZE=${blockSize} (4 ticks per 128-frame Web Audio quantum)`);

  // Stage a factory wavetable to verify MEMFS staging API
  const wtRel = "wavetables/Basic/Sine To Sawtooth.wt";
  const wtAbs = path.join(ROOT, "resources", "data", wtRel);
  if (!stageAsset(Module, wtRel, wtAbs)) {
    throw new Error(`Failed to stage wavetable asset: ${wtRel}`);
  }
  console.log(`Staged asset into MEMFS: /surge-data/${wtRel}`);

  const synth = Module._wasm_synth_create(SAMPLE_RATE);
  if (!synth) {
    throw new Error("wasm_synth_create returned null");
  }
  Module._wasm_synth_refresh_assets(synth);
  Module._wasm_synth_set_polyphony(synth, 16);

  const outLPtr = Module._malloc(blockSize * 4);
  const outRPtr = Module._malloc(blockSize * 4);

  let failures = 0;

  // 1. Test default Init patch
  {
    const res = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize);
    const ok = res.badSamples === 0 && (res.rmsL > 1e-4 || res.rmsR > 1e-4);
    console.log(
      `[Init Patch] ok=${ok} rmsL=${res.rmsL.toFixed(4)} rmsR=${res.rmsR.toFixed(4)} ` +
      `peak=${res.peak.toFixed(4)} bad=${res.badSamples} ` +
      `avg=${res.msPerQuantum.toFixed(3)}ms/128f (budget ${BUDGET_MS.toFixed(2)}ms)`
    );
    if (!ok) failures++;
  }

  // 2. Test diverse factory .fxp patches
  for (const relPatch of TEST_PATCHES) {
    const absPatch = path.join(ROOT, relPatch);
    const loaded = loadPresetFile(Module, synth, absPatch);
    if (!loaded) {
      console.error(`[FAIL] Could not load preset: ${relPatch}`);
      failures++;
      continue;
    }
    Module._wasm_synth_set_polyphony(synth, 16);
    const res = renderAndMeasure(Module, synth, outLPtr, outRPtr, blockSize);
    const ok = res.badSamples === 0 && (res.rmsL > 1e-4 || res.rmsR > 1e-4);
    console.log(
      `[${path.basename(relPatch)}] ok=${ok} rmsL=${res.rmsL.toFixed(4)} rmsR=${res.rmsR.toFixed(4)} ` +
      `peak=${res.peak.toFixed(4)} bad=${res.badSamples} ` +
      `avg=${res.msPerQuantum.toFixed(3)}ms/128f (budget ${BUDGET_MS.toFixed(2)}ms)`
    );
    if (!ok) failures++;
  }

  Module._free(outLPtr);
  Module._free(outRPtr);
  Module._wasm_synth_destroy(synth);

  if (failures > 0) {
    console.error(`\nSmoke test FAILED with ${failures} error(s).`);
    process.exit(1);
  }
  console.log("\nAll smoke tests PASSED.");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
