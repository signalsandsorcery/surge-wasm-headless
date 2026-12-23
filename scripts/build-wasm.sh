#!/usr/bin/env bash
# Reproducible Emscripten build script for headless Surge XT WebAssembly.
# Derived from Surge XT (GPL-3.0-or-later).

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${BUILD_DIR:-${ROOT_DIR}/build-wasm}"

if ! command -v emcmake >/dev/null 2>&1; then
  if [ -f "/home/antigravity/emsdk/emsdk_env.sh" ]; then
    # shellcheck source=/dev/null
    source "/home/antigravity/emsdk/emsdk_env.sh" >/dev/null
  else
    echo "Error: emcmake not found on PATH. Source your emsdk_env.sh first." >&2
    exit 1
  fi
fi

emcmake cmake -S "${ROOT_DIR}" -B "${BUILD_DIR}" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DENABLE_LTO=OFF \
  -DSURGE_SKIP_WERROR=ON \
  -DSURGE_SKIP_JUCE_FOR_RACK=TRUE \
  -DSURGE_SKIP_LUA=TRUE \
  -DSURGE_SKIP_ODDSOUND_MTS=TRUE \
  -DZSTD_MULTITHREAD_SUPPORT=OFF \
  -DSURGE_BUILD_CLAP=OFF \
  -DSURGE_BUILD_XT=OFF \
  -DSURGE_BUILD_FX=OFF \
  -DSURGE_BUILD_TESTRUNNER=OFF \
  -DSURGE_BUILD_WASM=ON \
  -DSURGE_WASM_SOURCE_COMMIT="$(git -C "${ROOT_DIR}" rev-parse HEAD 2>/dev/null || echo unknown)"

cmake --build "${BUILD_DIR}" --target surge_headless -j"$(nproc)"


