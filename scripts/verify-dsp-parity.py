#!/usr/bin/env python3
"""
Automated "Earless" DSP Parity Suite: Native Linux surgepy vs Headless Wasm (Phase 5.2)

Renders 20 diverse Surge XT .fxp patches (Classic, Sine, Wavetable, Window, FM2, FM3,
S&H Noise, Modern, String, Twist, Alias, heavy FX, Airwindows, SpringReverb) for 2.0 s
at 48 kHz using identical 32-sample-aligned MIDI chord + CC sweep schedules in:
  1. Native Linux surgepy (reference oracle)
  2. Headless surge_headless.wasm running in Node.js V8 (SIMD128)

Asserts:
  - Zero NaN / Inf samples
  - Non-zero RMS loudness
  - RMS loudness parity against native surgepy
  - Log-spectral envelope cosine similarity against native surgepy
  - Execution time per 128-sample Web Audio quantum (avg < 0.5 ms, max < 2.67 ms budget)

Derived from Surge XT (GPL-3.0-or-later).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "resources" / "data"

SAMPLE_RATE = 48000
BLOCK_SIZE = 32
TOTAL_BLOCKS = 3000  # 96,000 frames = 2.0 seconds = 750 Web Audio 128-frame quanta
REALTIME_BUDGET_MS = (128 / SAMPLE_RATE) * 1000.0  # 2.6667 ms

# 20 diverse patches spanning every Surge oscillator family and major FX chains
PARITY_PATCHES = [
    {"id": "01_classic_bass", "fxpPath": "patches_factory/Basses/Attacky.fxp"},
    {"id": "02_wavetable_bass", "fxpPath": "patches_factory/Basses/Bass 1.fxp"},
    {"id": "03_window_bass", "fxpPath": "patches_factory/Basses/Bass 3.fxp"},
    {"id": "04_fm3_bass", "fxpPath": "patches_factory/Basses/Distorted FM.fxp"},
    {"id": "05_fm2_keys", "fxpPath": "patches_factory/Keys/Experiment.fxp"},
    {"id": "06_shnoise_brass", "fxpPath": "patches_factory/Brass/Crisp Noise Brass.fxp"},
    {"id": "07_sine_organ_fx", "fxpPath": "patches_factory/Keys/House Organ.fxp"},
    {"id": "08_lead_classic", "fxpPath": "patches_factory/Leads/Acidofil.fxp"},
    {"id": "09_pad_window", "fxpPath": "patches_factory/Pads/Choir Pad Thing.fxp"},
    {"id": "10_pad_wavetable", "fxpPath": "patches_factory/Pads/Assymetry.fxp"},
    {"id": "11_pluck_wt", "fxpPath": "patches_factory/Plucks/80s Gliss.fxp"},
    {"id": "12_poly_classic", "fxpPath": "patches_factory/Polysynths/Ahh Polly.fxp"},
    {"id": "13_brass_rev", "fxpPath": "patches_factory/Brass/Brassy.fxp"},
    {"id": "14_wind_clarinet", "fxpPath": "patches_factory/Winds/Clarinet.fxp"},
    {"id": "15_chord_stab", "fxpPath": "patches_factory/Chords/Inharmonic Stab.fxp"},
    {"id": "16_heavy_fx", "fxpPath": "patches_factory/Basses/Doomsday.fxp"},
    {"id": "17_modern_bell", "fxpPath": "patches_3rdparty/Aleksey Zhehanov/Bells/Chime Bell.fxp"},
    {"id": "18_string_twist_alias", "fxpPath": "patches_3rdparty/Aleksey Zhehanov/Basses/Electric Bass.fxp"},
    {"id": "19_spring_reverb_tape", "fxpPath": "patches_3rdparty/A.Liv/Keys/November.fxp"},
    {"id": "20_airwindows_drums", "fxpPath": "patches_3rdparty/Aleksey Zhehanov/Drums/Brush Snare.fxp"},
]


def build_midi_schedule() -> list[dict[str, int]]:
    """Deterministic 32-sample-aligned MIDI chord + mod wheel sweep + release."""
    events: list[dict[str, int]] = [
        {"block": 0, "status": 0x90, "data1": 60, "data2": 100},  # C4 Note On
        {"block": 0, "status": 0x90, "data1": 64, "data2": 96},   # E4 Note On
        {"block": 0, "status": 0x90, "data1": 67, "data2": 92},   # G4 Note On
    ]
    # Smooth CC1 (Mod Wheel) sweep across the sustained hold
    for step, val in enumerate([16, 32, 48, 64, 80, 96, 112, 127]):
        events.append({"block": 375 + step * 150, "status": 0xB0, "data1": 1, "data2": val})
    # Release chord at block 2000 (~1.33s), leaving ~0.67s tail
    events.extend([
        {"block": 2000, "status": 0x80, "data1": 60, "data2": 0},
        {"block": 2000, "status": 0x80, "data1": 64, "data2": 0},
        {"block": 2000, "status": 0x80, "data1": 67, "data2": 0},
    ])
    return events


def write_float32_wav(path: Path, stereo: np.ndarray, sample_rate: int) -> None:
    """Write shape (2, N) float32 array as IEEE float stereo WAV."""
    interleaved = np.ascontiguousarray(stereo.T, dtype="<f4").tobytes()
    data_bytes = len(interleaved)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_bytes,
        b"WAVE",
        b"fmt ",
        16,
        3,  # IEEE float
        2,
        sample_rate,
        sample_rate * 8,
        8,
        32,
        b"data",
        data_bytes,
    )
    path.write_bytes(header + interleaved)


def compute_band_spectrum(stereo: np.ndarray, sample_rate: int, n_bands: int = 24) -> np.ndarray:
    """Compute log-spaced spectral energy profile (dB) across 24 bands from 40 Hz to 18 kHz."""
    mono = 0.5 * (stereo[0] + stereo[1])
    window = np.hanning(len(mono))
    mag = np.abs(np.fft.rfft(mono * window))
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / sample_rate)

    edges = np.geomspace(40.0, 18000.0, n_bands + 1)
    bands = np.zeros(n_bands, dtype=np.float64)
    for i in range(n_bands):
        mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if np.any(mask):
            power = float(np.mean(mag[mask] ** 2))
        else:
            power = 0.0
        bands[i] = 10.0 * math.log10(power + 1e-12)
    return bands


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    # Shift to positive energy floor above -120 dB so silent bands don't distort cosine angle
    a_pos = np.maximum(a + 120.0, 0.0)
    b_pos = np.maximum(b + 120.0, 0.0)
    denom = float(np.linalg.norm(a_pos) * np.linalg.norm(b_pos))
    if denom < 1e-12:
        return 1.0
    return float(np.dot(a_pos, b_pos) / denom)


def render_surgepy(surgepy_mod, fxp_abs: Path, events: list[dict[str, int]]) -> np.ndarray:
    synth = surgepy_mod.createSurge(SAMPLE_RATE)
    synth.loadPatch(str(fxp_abs))

    events_by_block: dict[int, list[dict[str, int]]] = {}
    for ev in events:
        events_by_block.setdefault(ev["block"], []).append(ev)

    out = np.zeros((2, TOTAL_BLOCKS * BLOCK_SIZE), dtype=np.float32)
    for b in range(TOTAL_BLOCKS):
        for ev in events_by_block.get(b, ()):
            status = ev["status"]
            msg = status & 0xF0
            ch = status & 0x0F
            d1, d2 = ev["data1"], ev["data2"]
            if msg == 0x90 and d2 > 0:
                synth.playNote(ch, d1, d2, 0)
            elif msg == 0x80 or (msg == 0x90 and d2 == 0):
                synth.releaseNote(ch, d1, d2)
            elif msg == 0xB0:
                synth.channelController(ch, d1, d2)
        synth.process()
        blk = synth.getOutput()
        start = b * BLOCK_SIZE
        out[0, start : start + BLOCK_SIZE] = blk[0]
        out[1, start : start + BLOCK_SIZE] = blk[1]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify surge_headless.wasm DSP parity against native surgepy.")
    parser.add_argument(
        "--surgepy-dir",
        type=Path,
        default=ROOT / "build-native" / "src" / "surge-python",
        help="Directory containing compiled surgepy*.so",
    )
    parser.add_argument(
        "--save-wavs",
        type=Path,
        default=None,
        help="Optional directory to save reference and Wasm WAV renders",
    )
    parser.add_argument(
        "--max-avg-ms",
        type=float,
        default=0.5,
        help="Maximum allowed average ms per 128-frame quantum across the 20 patches (default: 0.5 ms)",
    )
    args = parser.parse_args()

    sys.path.insert(0, str(args.surgepy_dir.resolve()))
    import surgepy  # type: ignore

    events = build_midi_schedule()

    tmp_ctx = tempfile.TemporaryDirectory(prefix="surge-parity-") if args.save_wavs is None else None
    work_dir = Path(tmp_ctx.name) if tmp_ctx is not None else args.save_wavs.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Render all 20 patches in Node.js Wasm batch
        job_path = work_dir / "job.json"
        job_path.write_text(
            json.dumps(
                {
                    "sampleRate": SAMPLE_RATE,
                    "totalBlocks": TOTAL_BLOCKS,
                    "events": events,
                    "patches": PARITY_PATCHES,
                    "outputDir": str(work_dir),
                    "saveWavs": args.save_wavs is not None,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        subprocess.run(
            ["node", str(ROOT / "scripts" / "render-wasm-batch.mjs"), str(job_path)],
            check=True,
        )
        wasm_meta = json.loads((work_dir / "wasm-results.json").read_text(encoding="utf-8"))

        # 2. Render reference oracle in native Linux surgepy and compare
        print(
            f"{'Patch':<24} {'Ref RMS':>8} {'Wasm RMS':>8} {'dB Diff':>8} "
            f"{'SpecCos':>8} {'ms/128f':>8} {'Status':>8}"
        )
        print("-" * 80)

        failures: list[str] = []
        quantum_times: list[float] = []

        for idx, patch in enumerate(PARITY_PATCHES):
            fxp_abs = DATA_DIR / patch["fxpPath"]
            ref_audio = render_surgepy(surgepy, fxp_abs, events)
            if args.save_wavs is not None:
                write_float32_wav(work_dir / f"ref_{idx}_{patch['id']}.wav", ref_audio, SAMPLE_RATE)

            wres = wasm_meta["results"][idx]
            raw = np.fromfile(wres["rawPath"], dtype="<f4")
            wasm_audio = np.vstack([raw[0::2], raw[1::2]])

            ref_rms = float(np.sqrt(np.mean(ref_audio.astype(np.float64) ** 2)))
            wasm_rms = float(np.sqrt(np.mean(wasm_audio.astype(np.float64) ** 2)))
            db_diff = abs(20.0 * math.log10((wasm_rms + 1e-12) / (ref_rms + 1e-12)))

            ref_spec = compute_band_spectrum(ref_audio, SAMPLE_RATE)
            wasm_spec = compute_band_spectrum(wasm_audio, SAMPLE_RATE)
            spec_cos = cosine_similarity(ref_spec, wasm_spec)

            ms_q = float(wres["avgMsPer128f"])
            quantum_times.append(ms_q)

            patch_errors = []
            if wres["nonFinite"] > 0:
                patch_errors.append(f"nonFinite={wres['nonFinite']}")
            if wasm_rms < 1e-4:
                patch_errors.append(f"silent(rms={wasm_rms:.2e})")
            if db_diff > 2.0:
                patch_errors.append(f"rmsDiff={db_diff:.2f}dB")
            if spec_cos < 0.96:
                patch_errors.append(f"specCos={spec_cos:.4f}")
            if ms_q >= REALTIME_BUDGET_MS:
                patch_errors.append(f"overBudget({ms_q:.3f}ms)")

            status = "PASS" if not patch_errors else "FAIL"
            if patch_errors:
                failures.append(f"{patch['id']}: {', '.join(patch_errors)}")

            print(
                f"{patch['id']:<24} {ref_rms:8.4f} {wasm_rms:8.4f} {db_diff:7.2f}dB "
                f"{spec_cos:8.5f} {ms_q:7.3f}ms {status:>8}"
            )

        mean_ms = float(np.mean(quantum_times))
        max_ms = float(np.max(quantum_times))
        print("-" * 80)
        print(
            f"Summary: {len(PARITY_PATCHES) - len(failures)}/{len(PARITY_PATCHES)} passed | "
            f"Mean={mean_ms:.3f} ms/128f (target < {args.max_avg_ms:.2f} ms) | "
            f"Max={max_ms:.3f} ms/128f (budget {REALTIME_BUDGET_MS:.2f} ms)"
        )

        if mean_ms > args.max_avg_ms:
            failures.append(f"Mean quantum time {mean_ms:.3f} ms exceeded target {args.max_avg_ms:.2f} ms")

        if failures:
            print("\nParity failures:", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            return 1

        print("\nALL 20 DSP PARITY & BENCHMARK CHECKS PASSED.")
        return 0
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
