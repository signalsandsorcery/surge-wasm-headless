/*
 * Minimal <execinfo.h> compatibility shim for Emscripten wasm32 builds.
 * Keeps upstream sst-plugininfra submodule unmodified.
 *
 * Copyright 2026, Signals & Sorcery contributors
 * Released under GPL-3.0-or-later.
 */
#ifndef SURGE_WASM_COMPAT_EXECINFO_H
#define SURGE_WASM_COMPAT_EXECINFO_H

#ifdef __EMSCRIPTEN__
static inline int backtrace(void **buffer, int size)
{
    (void)buffer;
    (void)size;
    return 0;
}

static inline char **backtrace_symbols(void *const *buffer, int size)
{
    (void)buffer;
    (void)size;
    return (char **)0;
}
#endif

#endif // SURGE_WASM_COMPAT_EXECINFO_H
