#!/usr/bin/env bash
# Selective submodule initializer for headless WebAssembly builds of Surge XT.
# Fetches only dependencies required by surge::surge-common, skipping JUCE,
# CLAP/VST plugin wrappers, LuaJIT, Melatonin Inspector, pybind11, and surge-rs.
#
# Derived from Surge XT (GPL-3.0-or-later).

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

WASM_SUBMODULES=(
  "libs/simde"
  "libs/fmt"
  "libs/pffft"
  "libs/eurorack/eurorack"
  "libs/oddsound-mts/MTS-ESP"
  "libs/tuning-library"
  "libs/PEGTL"
  "libs/zstd"
  "libs/r8brain-free-src"
  "libs/sst/sst-cmake"
  "libs/sst/sst-cpputils"
  "libs/sst/sst-basic-blocks"
  "libs/sst/sst-plugininfra"
  "libs/sst/sst-filters"
  "libs/sst/sst-waveshapers"
  "libs/sst/sst-effects"
)

echo "Initializing ${#WASM_SUBMODULES[@]} headless surge-common submodules..."
git submodule update --init --depth 1 "${WASM_SUBMODULES[@]}"

# Initialize required nested submodules inside sst-plugininfra
if [ -f "libs/sst/sst-plugininfra/.gitmodules" ]; then
  echo "Initializing nested submodules in libs/sst/sst-plugininfra..."
  git -C libs/sst/sst-plugininfra submodule update --init --depth 1 \
    libs/filesystem/ghc-filesystem \
    libs/miniz
fi

# Optional: fetch pybind11 when building the native Linux surgepy DSP parity oracle
if [[ "${1:-}" == "--with-pybind11" ]]; then
  echo "Initializing optional libs/pybind11 submodule for native surgepy parity oracle..."
  git submodule update --init --depth 1 libs/pybind11
fi

echo "Selective submodule initialization complete."
