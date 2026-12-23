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

if(EMSCRIPTEN)
  set_target_properties(surge_headless PROPERTIES
    OUTPUT_NAME "surge_headless"
    SUFFIX ".js"
  )

  target_link_options(surge_headless PRIVATE
    -O3
    -msimd128
    -fwasm-exceptions
    -sINITIAL_MEMORY=67108864
    -sALLOW_MEMORY_GROWTH=0
    -sSTACK_SIZE=2097152
    -sMODULARIZE=1
    -sEXPORT_NAME=createSurgeHeadless
    -sENVIRONMENT=web,webview,worker,node
    -sNO_EXIT_RUNTIME=1
    -sFILESYSTEM=1
    -sEXPORTED_FUNCTIONS=['_malloc','_free','_wasm_synth_get_block_size','_wasm_synth_create','_wasm_synth_destroy','_wasm_synth_stage_asset','_wasm_synth_refresh_assets','_wasm_synth_set_polyphony','_wasm_synth_load_preset','_wasm_synth_midi_event','_wasm_synth_process_32']
    -sEXPORTED_RUNTIME_METHODS=['HEAPF32','HEAPU8','stringToUTF8','lengthBytesUTF8']
  )
endif()
