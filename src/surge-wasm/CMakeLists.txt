# vi:set sw=2 et:
# Surge XT Headless WebAssembly target (GPL-3.0-or-later)
# Added by Signals & Sorcery on 2026-12-23.

project(surge-wasm)

add_executable(surge_headless
  surge_wasm_abi.cpp
)

target_include_directories(surge_headless PRIVATE
  ${CMAKE_SOURCE_DIR}/src/surge-testrunner
)

target_link_libraries(surge_headless PRIVATE
  surge::surge-common
)

# The fork commit this module is built from, reported by wasm_synth_source_info() so a host can link users to
# the exact Corresponding Source (GPLv3 section 6).
set(SURGE_WASM_SOURCE_COMMIT "unknown" CACHE STRING "Commit of surge-wasm-headless this module is built from")
set(SURGE_WASM_SOURCE_URL "https://github.com/signalsandsorcery/surge-wasm-headless" CACHE STRING
  "Public repository holding this module's Corresponding Source")
target_compile_definitions(surge_headless PRIVATE
  SURGE_WASM_SOURCE_COMMIT="${SURGE_WASM_SOURCE_COMMIT}"
  SURGE_WASM_SOURCE_URL="${SURGE_WASM_SOURCE_URL}"
)

if(EMSCRIPTEN)
  set_target_properties(surge_headless PROPERTIES
    OUTPUT_NAME "surge_headless"
    SUFFIX ".mjs"
  )

  target_link_options(surge_headless PRIVATE
    -O3
    -msimd128
    -fwasm-exceptions
    -sINITIAL_MEMORY=67108864
    -sALLOW_MEMORY_GROWTH=0
    -sSTACK_SIZE=2097152
    -sMODULARIZE=1
    -sEXPORT_ES6=1
    -sEXPORT_NAME=createSurgeHeadless
    -sENVIRONMENT=web,webview,worker,worklet,node
    -sNO_EXIT_RUNTIME=1
    -sFILESYSTEM=1
    -sEXPORTED_FUNCTIONS=['_malloc','_free','_wasm_synth_get_block_size','_wasm_synth_create','_wasm_synth_destroy','_wasm_synth_stage_asset','_wasm_synth_refresh_assets','_wasm_synth_set_polyphony','_wasm_synth_load_preset','_wasm_synth_midi_event','_wasm_synth_process_32','_wasm_synth_source_info','_wasm_synth_last_error']
    -sEXPORTED_RUNTIME_METHODS=['HEAPF32','HEAPU8','stringToUTF8','lengthBytesUTF8','UTF8ToString']
  )

  # Registers the factory in an AudioWorkletGlobalScope, so a host worklet finds it by id without naming it.
  configure_file(surge_headless.worklet.mjs ${CMAKE_CURRENT_BINARY_DIR}/surge_headless.worklet.mjs COPYONLY)
endif()
