// Surge XT Headless WebAssembly engine: AudioWorklet registration (GPL-3.0-or-later)
// Added by Signals & Sorcery on 2026-12-23. Not affiliated with or endorsed by the Surge Synth Team.
//
// Load this with audioWorklet.addModule() before the host's processor module. It puts the Emscripten factory
// in the worklet scope's instrument registry under "surge-xt", so a host finds it by id at runtime and its
// own code never imports or names this module. Corresponding Source: wasm_synth_source_info().
import createSurgeHeadless from "./surge_headless.mjs";

// AudioWorkletGlobalScope has no `performance` and may lack `crypto`; the Emscripten runtime aborts without
// them. These stand-ins are only for timing and DSP noise seeds, never for anything security-sensitive.
if (typeof globalThis.performance === "undefined" || typeof globalThis.performance?.now !== "function") {
  const start = Date.now();
  Object.defineProperty(globalThis, "performance", {
    value: { now: () => Date.now() - start, timeOrigin: start },
    configurable: true,
    writable: true,
  });
}
if (typeof globalThis.crypto?.getRandomValues !== "function") {
  Object.defineProperty(globalThis, "crypto", {
    value: {
      getRandomValues(view) {
        const bytes = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
        for (let i = 0; i < bytes.length; i++) bytes[i] = (Math.random() * 256) | 0;
        return view;
      },
    },
    configurable: true,
    writable: true,
  });
}

const registry = (globalThis.webInstruments ??= {});
registry["surge-xt"] = {
  abi: 0x46574901, // WEB_INSTRUMENT_ABI_V1
  kind: "emscripten",
  license: "GPL-3.0-or-later",
  create: createSurgeHeadless,
};
