#!/usr/bin/env python3
"""
Surge XT Headless Wasm Preset Manifest & Dependency Pipeline (Phase 2)

Scans Surge XT .fxp presets, strips the 60-byte VST2 FXP chunk header (CcnK/FPCh),
parses the inner sub3 binary header + XML patch definition, resolves wavetable (.wt)
references, and emits preset-manifest.json for lazy CDN/Worker hydration and
Signals & Sorcery role-based preset selection (createTrack / shufflePreset).

Derived from Surge XT (GPL-3.0-or-later).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

# Strip illegal XML 1.0 control-char numeric entities produced by legacy TinyXML patches
BAD_XML_CHAR_REF = re.compile(
    rb"&#(?:x0*[0-8bcefBCEF]|x1[0-9a-fA-F]|[0-8]|1[124-9]|2[0-9]|3[01]);"
)

OSC_TYPE_NAMES: dict[int, str] = {
    0: "Classic",
    1: "Sine",
    2: "Wavetable",
    3: "S&H Noise",
    4: "Audio Input",
    5: "FM3",
    6: "FM2",
    7: "Window",
    8: "Modern",
    9: "String",
    10: "Twist",
    11: "Alias",
}

FX_TYPE_NAMES: dict[int, str] = {
    0: "Off",
    1: "Delay",
    2: "Reverb 1",
    3: "Phaser",
    4: "Rotary Speaker",
    5: "Distortion",
    6: "EQ",
    7: "Frequency Shifter",
    8: "Conditioner",
    9: "Chorus",
    10: "Vocoder",
    11: "Reverb 2",
    12: "Flanger",
    13: "Ring Modulator",
    14: "Airwindows",
    15: "Neuron",
    16: "Graphic EQ",
    17: "Resonator",
    18: "CHOW",
    19: "Exciter",
    20: "Ensemble",
    21: "Combulator",
    22: "Nimbus",
    23: "Tape",
    24: "Treemonster",
    25: "Waveshaper",
    26: "Mid-Side Tool",
    27: "Spring Reverb",
    28: "Bonsai",
    29: "Audio Input",
    30: "Floaty Delay",
    31: "Convolution",
}

FOLDER_TO_ROLE: dict[str, str] = {
    "basses": "bass",
    "brass": "brass",
    "chords": "chord",
    "fx": "fx",
    "keys": "keys",
    "leads": "lead",
    "mpe": "mpe",
    "pads": "pad",
    "percussion": "percussion",
    "plucks": "pluck",
    "polysynths": "poly",
    "sequences": "sequence",
    "splits": "split",
    "templates": "template",
    "tutorials": "tutorial",
    "vocoder": "vocoder",
    "winds": "wind",
}

NON_SHUFFLE_ROLES = {"template", "tutorial", "vocoder"}


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "unnamed"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_wavetable_index(data_dir: Path) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
    """Index all .wt / .wav wavetable assets under data_dir/wavetables* by lowercase stem."""
    by_stem: dict[str, list[str]] = {}
    asset_meta: dict[str, dict[str, Any]] = {}

    for wt_root_name in ("wavetables", "wavetables_3rdparty"):
        wt_root = data_dir / wt_root_name
        if not wt_root.is_dir():
            continue
        for p in sorted(wt_root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (".wt", ".wav"):
                continue
            rel = p.relative_to(data_dir).as_posix()
            stem_key = p.stem.lower()
            by_stem.setdefault(stem_key, []).append(rel)
            raw = p.read_bytes()
            asset_meta[rel] = {
                "path": rel,
                "sizeBytes": len(raw),
                "sha256": sha256_bytes(raw),
            }

    return by_stem, asset_meta


def parse_fxp_preset(
    fxp_path: Path,
    data_dir: Path,
    source_tag: str,
    wt_index: dict[str, list[str]],
) -> dict[str, Any]:
    raw = fxp_path.read_bytes()
    rel_fxp = fxp_path.relative_to(data_dir).as_posix()

    # Clean-room 60-byte VST2 FXP header check ("CcnK" at 0, "FPCh" at 8)
    if len(raw) > 64 and raw[0:4] == b"CcnK" and raw[8:12] == b"FPCh":
        sub3 = raw[60:]
        has_fxp_header = True
    else:
        sub3 = raw
        has_fxp_header = False

    if len(sub3) < 32 or sub3[0:4] != b"sub3":
        raise ValueError(f"Unsupported patch container in {rel_fxp}: magic={sub3[0:4]!r}")

    xml_sz, *wt_sizes = struct.unpack_from("<7I", sub3, 4)
    xml_raw = sub3[32 : 32 + xml_sz].rstrip(b"\x00")
    xml_clean = BAD_XML_CHAR_REF.sub(b"", xml_raw)
    root = ET.fromstring(xml_clean)

    meta = root.find("meta")
    meta_attrib = meta.attrib if meta is not None else {}
    patch_name = (meta_attrib.get("name") or fxp_path.stem).strip()
    meta_category = (meta_attrib.get("category") or "").strip()
    author = (meta_attrib.get("author") or "").strip()
    comment = (meta_attrib.get("comment") or "").strip()

    # Folder directly under patches_factory/ or patches_3rdparty/<bank>/
    rel_parts = fxp_path.relative_to(data_dir).parts
    folder = rel_parts[1] if len(rel_parts) >= 3 else ""
    role = FOLDER_TO_ROLE.get(folder.lower(), "other")
    if role == "other" and meta_category:
        # Fallback heuristic from embedded XML category
        cat_l = meta_category.lower()
        for key, mapped in FOLDER_TO_ROLE.items():
            if key.rstrip("s") in cat_l:
                role = mapped
                break

    # Extract wavetable display names from <extraoscdata>
    wt_display_names: dict[tuple[int, int], str] = {}
    extra_osc = root.find("extraoscdata")
    if extra_osc is not None:
        for child in extra_osc:
            sc_str = child.attrib.get("scene")
            osc_str = child.attrib.get("osc")
            wt_name = child.attrib.get("wavetable_display_name", "").strip()
            if sc_str is not None and osc_str is not None and wt_name:
                wt_display_names[(int(sc_str), int(osc_str))] = wt_name

    # Inspect oscillators and FX slots
    params = root.find("parameters")
    osc_types: list[str] = []
    fx_types: list[str] = []
    uses_audio_input = False
    embedded_wt_count = 0
    referenced_wavetables: list[str] = []
    required_assets: list[str] = []

    if params is not None:
        for sc_idx, sc_char in enumerate(("a", "b")):
            for osc_idx in range(3):
                el = params.find(f"{sc_char}_osc{osc_idx + 1}_type")
                if el is None:
                    continue
                val = int(el.attrib.get("value", "0"))
                name = OSC_TYPE_NAMES.get(val, f"Unknown({val})")
                if name not in osc_types:
                    osc_types.append(name)
                if val == 4:
                    uses_audio_input = True

                # Wavetable (2) or Window (7)
                if val in (2, 7):
                    slot_idx = sc_idx * 3 + osc_idx
                    has_embedded = slot_idx < len(wt_sizes) and wt_sizes[slot_idx] > 0
                    if has_embedded:
                        embedded_wt_count += 1

                    wt_disp = wt_display_names.get((sc_idx, osc_idx), "")
                    resolved_wt = None
                    if wt_disp:
                        candidates = wt_index.get(wt_disp.lower(), [])
                        if candidates:
                            resolved_wt = candidates[0]
                            if resolved_wt not in referenced_wavetables:
                                referenced_wavetables.append(resolved_wt)

                    # Only require external fetch when not embedded inside sub3
                    if not has_embedded and resolved_wt and resolved_wt not in required_assets:
                        required_assets.append(resolved_wt)

        for fx_i in range(1, 17):
            el = params.find(f"fx{fx_i}_type")
            if el is None:
                continue
            val = int(el.attrib.get("value", "0"))
            if val == 0:
                continue
            name = FX_TYPE_NAMES.get(val, f"Unknown({val})")
            if name not in fx_types:
                fx_types.append(name)
            if val == 29:
                uses_audio_input = True

    # Detect non-empty Formula Modulator scripts (disabled when SURGE_SKIP_LUA=TRUE)
    uses_formula = False
    formulae_el = root.find("formulae")
    if formulae_el is not None:
        for f_el in formulae_el.findall("formula"):
            f_b64 = f_el.attrib.get("formula", "").strip()
            if not f_b64:
                continue
            try:
                decoded = base64.b64decode(f_b64).decode("utf-8", errors="ignore").strip()
            except Exception:
                decoded = f_b64
            if decoded:
                uses_formula = True
                break

    # Stable deterministic preset ID
    id_parts = [source_tag] + [slugify(p) for p in rel_parts[1:-1]] + [slugify(fxp_path.stem)]
    preset_id = "/".join(p for p in id_parts if p)

    shuffle_eligible = (
        role not in NON_SHUFFLE_ROLES
        and not uses_audio_input
        and not uses_formula
    )

    return {
        "id": preset_id,
        "name": patch_name,
        "source": source_tag,
        "folder": folder,
        "category": meta_category or folder,
        "role": role,
        "author": author,
        "comment": comment,
        "fxpPath": rel_fxp,
        "sizeBytes": len(raw),
        "sha256": sha256_bytes(raw),
        "hasFxpHeader": has_fxp_header,
        "oscTypes": osc_types,
        "fxTypes": fx_types,
        "embeddedWavetables": embedded_wt_count,
        "referencedWavetables": referenced_wavetables,
        "requiredAssets": required_assets,
        "usesFormulaModulator": uses_formula,
        "usesAudioInput": uses_audio_input,
        "shuffleEligible": shuffle_eligible,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build preset-manifest.json for Surge XT headless WebAssembly."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "resources" / "data",
        help="Path to Surge resources/data directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "build-wasm" / "preset-manifest.json",
        help="Output path for preset-manifest.json",
    )
    parser.add_argument(
        "--include-3rdparty",
        action="store_true",
        help="Also scan patches_3rdparty/**/*.fxp",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Write minified JSON without indentation",
    )
    args = parser.parse_args()

    data_dir = args.data_dir.resolve()
    if not (data_dir / "patches_factory").is_dir():
        print(f"Error: {data_dir / 'patches_factory'} does not exist", file=sys.stderr)
        return 1

    wt_index, wt_asset_meta = build_wavetable_index(data_dir)

    scan_roots: list[tuple[str, Path]] = [("factory", data_dir / "patches_factory")]
    if args.include_3rdparty and (data_dir / "patches_3rdparty").is_dir():
        scan_roots.append(("3rdparty", data_dir / "patches_3rdparty"))

    presets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    role_counts: dict[str, int] = {}
    required_asset_paths: set[str] = set()

    for source_tag, root_path in scan_roots:
        for fxp_path in sorted(root_path.rglob("*.fxp")):
            try:
                entry = parse_fxp_preset(fxp_path, data_dir, source_tag, wt_index)
                presets.append(entry)
                role_counts[entry["role"]] = role_counts.get(entry["role"], 0) + 1
                required_asset_paths.update(entry["requiredAssets"])
            except Exception as exc:
                errors.append(
                    {
                        "path": fxp_path.relative_to(data_dir).as_posix(),
                        "error": str(exc),
                    }
                )

    # Ensure unique IDs (disambiguate rare collisions deterministically)
    seen_ids: dict[str, int] = {}
    for entry in presets:
        base_id = entry["id"]
        count = seen_ids.get(base_id, 0)
        seen_ids[base_id] = count + 1
        if count > 0:
            entry["id"] = f"{base_id}-{count + 1}"

    # Default boot wavetable recommended for MEMFS /surge-data/wavetables/
    default_wt_rel = "wavetables/Basic/Sine.wt"
    boot_assets = []
    if default_wt_rel in wt_asset_meta:
        boot_assets.append(wt_asset_meta[default_wt_rel])

    manifest = {
        "schemaVersion": 1,
        "engine": "surge-xt-wasm-headless",
        "bootPack": {
            "embeddedInWasm": [
                "configuration.xml",
                "windows.wt",
                "memoryWavetable.wt",
            ],
            "recommendedMemfsAssets": boot_assets,
        },
        "stats": {
            "totalPresets": len(presets),
            "shuffleEligible": sum(1 for p in presets if p["shuffleEligible"]),
            "formulaPresets": sum(1 for p in presets if p["usesFormulaModulator"]),
            "externalAssetCount": len(required_asset_paths),
            "indexedWavetables": len(wt_asset_meta),
            "parseErrors": len(errors),
            "roles": dict(sorted(role_counts.items())),
        },
        "assets": {
            rel: wt_asset_meta[rel]
            for rel in sorted(required_asset_paths)
            if rel in wt_asset_meta
        },
        "presets": presets,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as fh:
        if args.compact:
            json.dump(manifest, fh, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    print(
        f"Wrote {args.output} ({args.output.stat().st_size / 1024:.1f} KB): "
        f"{manifest['stats']['totalPresets']} presets, "
        f"{manifest['stats']['shuffleEligible']} shuffle-eligible, "
        f"{manifest['stats']['formulaPresets']} formula, "
        f"{manifest['stats']['externalAssetCount']} external .wt deps, "
        f"{manifest['stats']['parseErrors']} errors"
    )
    if errors:
        for err in errors[:10]:
            print(f"  ERROR: {err['path']}: {err['error']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
