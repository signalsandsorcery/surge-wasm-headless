#!/usr/bin/env node
/**
 * Batch Headless Wasm Renderer for DSP Parity Verification
 *
 * Reads a JSON job spec (patch list + 32-sample-aligned MIDI schedule) and renders
 * stereo float32 PCM buffers via surge_headless.wasm, measuring per-128-frame
 * Web Audio quantum timing and checking for NaN/Inf/denormal samples.
 *
 * Derived from Surge XT (GPL-3.0-or-later).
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

function writeFloat32Wav(filePath, left, right, sampleRate) {
  const numFrames = left.length;
  const numChannels = 2;
  const bytesPerSample = 4;
  const dataBytes = numFrames * numChannels * bytesPerSample;
  const buf = Buffer.alloc(44 + dataBytes);

  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(3, 20); // IEEE float
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * numChannels * bytesPerSample, 28);
  buf.writeUInt16LE(numChannels * bytesPerSample, 32);
  buf.writeUInt16LE(32, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(dataBytes, 40);

  let off = 44;
  for (let i = 0; i < numFrames; i++) {
    buf.writeFloatLE(left[i], off);
    buf.writeFloatLE(right[i], off + 4);
    off += 8;
  }
  fs.writeFileSync(filePath, buf);
}

async function main() {
  const jobPath = process.argv[2];
  if (!jobPath) {
    console.error("Usage: node scripts/render-wasm-batch.mjs <job.json>");
    process.exit(1);
  }

  const job = JSON.parse(fs.readFileSync(jobPath, "utf-8"));
  const { sampleRate, totalBlocks, events, patches, outputDir, saveWavs } = job;

  fs.mkdirSync(outputDir, { recursive: true });

  const Module = await createSurgeHeadless();
  const blockSize = Module._wasm_synth_get_block_size();
  const totalFrames = totalBlocks * blockSize;

  // Group events by block index for O(1) lookup
  const eventsByBlock = new Map();
  for (const ev of events) {
    const list = eventsByBlock.get(ev.block) || [];
    list.push(ev);
    eventsByBlock.set(ev.block, list);
  }

  const outLPtr = Module._malloc(blockSize * 4);
  const outRPtr = Module._malloc(blockSize * 4);
  const results = [];

  for (let idx = 0; idx < patches.length; idx++) {
    const patch = patches[idx];
    const absPatch = path.resolve(ROOT, "resources", "data", patch.fxpPath);
    const bytes = fs.readFileSync(absPatch);

    // Fresh synth instance per patch so RNG/FX/voice state starts clean identically to surgepy
    const synth = Module._wasm_synth_create(sampleRate);
    if (!synth) {
      throw new Error(`wasm_synth_create failed for ${patch.fxpPath}`);
    }

    const bufPtr = Module._malloc(bytes.length);
    Module.HEAPU8.set(bytes, bufPtr);
    const ok = Boolean(Module._wasm_synth_load_preset(synth, bufPtr, bytes.length));
    Module._free(bufPtr);

    if (!ok) {
      Module._wasm_synth_destroy(synth);
      throw new Error(`wasm_synth_load_preset failed for ${patch.fxpPath}`);
    }

    const left = new Float32Array(totalFrames);
    const right = new Float32Array(totalFrames);
    let nonFinite = 0;
    let denormals = 0;

    const t0 = performance.now();
    for (let b = 0; b < totalBlocks; b++) {
      const evs = eventsByBlock.get(b);
      if (evs) {
        for (const ev of evs) {
          Module._wasm_synth_midi_event(synth, ev.status, ev.data1, ev.data2);
        }
      }
      Module._wasm_synth_process_32(synth, outLPtr, outRPtr);

      const base = b * blockSize;
      const lIdx = outLPtr >> 2;
      const rIdx = outRPtr >> 2;
      for (let i = 0; i < blockSize; i++) {
        const l = Module.HEAPF32[lIdx + i];
        const r = Module.HEAPF32[rIdx + i];
        left[base + i] = l;
        right[base + i] = r;
        if (!Number.isFinite(l) || !Number.isFinite(r)) {
          nonFinite++;
        } else {
          if ((l !== 0 && Math.abs(l) < 1e-30) || (r !== 0 && Math.abs(r) < 1e-30)) {
            denormals++;
          }
        }
      }
    }
    const elapsedMs = performance.now() - t0;
    Module._wasm_synth_destroy(synth);

    const numQuanta = totalFrames / 128;
    const avgMsPer128f = elapsedMs / numQuanta;

    // Write interleaved float32 raw binary for Python parity analysis
    const rawPath = path.join(outputDir, `wasm_${idx}.f32`);
    const interleaved = new Float32Array(totalFrames * 2);
    for (let i = 0; i < totalFrames; i++) {
      interleaved[i * 2] = left[i];
      interleaved[i * 2 + 1] = right[i];
    }
    fs.writeFileSync(rawPath, Buffer.from(interleaved.buffer));

    if (saveWavs) {
      writeFloat32Wav(path.join(outputDir, `wasm_${idx}_${patch.id}.wav`), left, right, sampleRate);
    }

    results.push({
      index: idx,
      id: patch.id,
      fxpPath: patch.fxpPath,
      rawPath,
      nonFinite,
      denormals,
      elapsedMs,
      avgMsPer128f,
    });
  }

  Module._free(outLPtr);
  Module._free(outRPtr);

  const outJsonPath = path.join(outputDir, "wasm-results.json");
  fs.writeFileSync(outJsonPath, JSON.stringify({ sampleRate, blockSize, totalBlocks, results }, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
