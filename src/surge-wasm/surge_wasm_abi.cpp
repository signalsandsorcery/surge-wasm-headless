/*
 * Surge XT Headless WebAssembly C ABI Wrapper
 * Derived from Surge XT (https://github.com/surge-synthesizer/surge)
 *
 * Copyright 2018-2024, Surge Synth Team contributors
 * Copyright 2026, Signals & Sorcery contributors
 *
 * Released under the GNU General Public License v3 or later (GPL-3.0-or-later).
 * See LICENSE in the repository root or https://www.gnu.org/licenses/gpl-3.0.en.html.
 *
 * Independent headless WebAssembly port not affiliated with or endorsed by
 * Surge Synth Team.
 */

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <cerrno>
#include <exception>
#include <memory>
#include <string>

#include "SurgeSynthesizer.h"
#include "HeadlessPluginLayerProxy.h"

#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#define WASM_EXPORT EMSCRIPTEN_KEEPALIVE

// libc++'s std::random_device reads getentropy(), which Emscripten's runtime refuses (ENOTSUP)
// inside an AudioWorklet. Surge only uses random_device to seed DSP noise, so this build supplies
// getentropy itself: crypto.getRandomValues when the scope has it, Math.random otherwise. Not for
// anything security-sensitive.
// clang-format off
EM_JS(void, surge_wasm_fill_random, (unsigned char *buf, int len), {
    const view = HEAPU8.subarray(buf, buf + len);
    const c = globalThis.crypto;
    if (c && typeof c.getRandomValues === "function") {
        try { c.getRandomValues(view); return; } catch (e) {}
    }
    for (let i = 0; i < len; i++) view[i] = (Math.random() * 256) | 0;
});
// clang-format on

extern "C" int getentropy(void *buffer, size_t length)
{
    if (length > 256)
    {
        errno = EIO;
        return -1;
    }
    surge_wasm_fill_random(static_cast<unsigned char *>(buffer), static_cast<int>(length));
    return 0;
}
#else
#define WASM_EXPORT
#endif

namespace
{

constexpr const char *kSurgeDataRoot = "/surge-data";
constexpr const char *kSurgeUserRoot = "/surge-user";

struct WasmSynthInstance
{
    HeadlessPluginLayerProxy proxy;
    std::unique_ptr<SurgeSynthesizer> synth;
};

void ensureBaseDirectories()
{
    std::error_code ec;
    std::filesystem::create_directories(kSurgeDataRoot, ec);
    std::filesystem::create_directories(std::filesystem::path(kSurgeDataRoot) / "wavetables", ec);
    std::filesystem::create_directories(std::filesystem::path(kSurgeDataRoot) / "patches_factory",
                                        ec);
    std::filesystem::create_directories(kSurgeUserRoot, ec);
}

bool isSafeRelativePath(const char *rel_path)
{
    if (!rel_path || rel_path[0] == '\0')
    {
        return false;
    }
    if (rel_path[0] == '/' || rel_path[0] == '\\')
    {
        return false;
    }
    std::string p(rel_path);
    if (p.find("..") != std::string::npos)
    {
        return false;
    }
    return true;
}

// C++ exceptions must not cross the C ABI: each entry point that can throw records the message here
// and reports failure instead.
std::string lastError;

template <typename F, typename R> R guarded(R onFailure, F &&f)
{
    try
    {
        lastError.clear();
        return f();
    }
    catch (const std::exception &e)
    {
        lastError = e.what();
    }
    catch (...)
    {
        lastError = "unknown C++ exception";
    }
    return onFailure;
}

} // namespace

extern "C"
{

    WASM_EXPORT int wasm_synth_get_block_size() { return BLOCK_SIZE; }

    WASM_EXPORT void *wasm_synth_create(float sample_rate)
    {
        if (sample_rate <= 0.f)
        {
            sample_rate = 48000.f;
        }

        return guarded(static_cast<void *>(nullptr), [sample_rate]() -> void * {
            ensureBaseDirectories();

            auto inst = std::make_unique<WasmSynthInstance>();
            inst->synth = std::make_unique<SurgeSynthesizer>(&inst->proxy, kSurgeDataRoot);
            inst->synth->setSamplerate(sample_rate);
            inst->synth->time_data.tempo = 120.0;
            inst->synth->time_data.ppqPos = 0.0;
            inst->synth->time_data.timeSigNumerator = 4;
            inst->synth->time_data.timeSigDenominator = 4;
            inst->synth->processAudioThreadOpsWhenAudioEngineUnavailable(true);

            return static_cast<void *>(inst.release());
        });
    }

    WASM_EXPORT void wasm_synth_destroy(void *handle)
    {
        if (!handle)
        {
            return;
        }
        auto *inst = static_cast<WasmSynthInstance *>(handle);
        delete inst;
    }

    WASM_EXPORT bool wasm_synth_stage_asset(const char *rel_path, const uint8_t *bytes, int len)
    {
        if (!isSafeRelativePath(rel_path) || !bytes || len < 0)
        {
            return false;
        }

        ensureBaseDirectories();

        std::filesystem::path full_path = std::filesystem::path(kSurgeDataRoot) / rel_path;
        std::error_code ec;
        if (full_path.has_parent_path())
        {
            std::filesystem::create_directories(full_path.parent_path(), ec);
            if (ec)
            {
                return false;
            }
        }

        std::ofstream out(full_path, std::ios::binary | std::ios::trunc);
        if (!out.is_open())
        {
            return false;
        }
        if (len > 0)
        {
            out.write(reinterpret_cast<const char *>(bytes), static_cast<std::streamsize>(len));
        }
        return out.good();
    }

    WASM_EXPORT void wasm_synth_refresh_assets(void *handle)
    {
        if (!handle)
        {
            return;
        }
        auto *inst = static_cast<WasmSynthInstance *>(handle);
        guarded(false, [inst]() {
            inst->synth->storage.refresh_wtlist();
            inst->synth->storage.refresh_irlist();
            return true;
        });
    }

    WASM_EXPORT void wasm_synth_set_polyphony(void *handle, int polyphony_limit)
    {
        if (!handle || polyphony_limit < 1)
        {
            return;
        }
        if (polyphony_limit > MAX_VOICES)
        {
            polyphony_limit = MAX_VOICES;
        }
        auto *inst = static_cast<WasmSynthInstance *>(handle);
        inst->synth->storage.getPatch().polylimit.val.i = polyphony_limit;
    }

    WASM_EXPORT bool wasm_synth_load_preset(void *handle, const uint8_t *bytes, int len)
    {
        if (!handle || !bytes || len <= 0)
        {
            return false;
        }

        auto *inst = static_cast<WasmSynthInstance *>(handle);
        SurgeSynthesizer *synth = inst->synth.get();

        const uint8_t *sub3_ptr = bytes;
        int sub3_len = len;

        // Clean-room 60-byte VST2 FXP chunk header check ("CcnK" at 0, "FPCh" at 8)
        if (len > 64 && std::memcmp(bytes, "CcnK", 4) == 0 &&
            std::memcmp(bytes + 8, "FPCh", 4) == 0)
        {
            sub3_ptr = bytes + 60;
            sub3_len = len - 60;
        }

        return guarded(false, [=]() {
            synth->allNotesOff();
            synth->loadRaw(sub3_ptr, sub3_len, true);
            synth->processAudioThreadOpsWhenAudioEngineUnavailable(true);
            return true;
        });
    }

    WASM_EXPORT void wasm_synth_midi_event(void *handle, uint8_t status, uint8_t data1,
                                           uint8_t data2)
    {
        if (!handle)
        {
            return;
        }

        auto *inst = static_cast<WasmSynthInstance *>(handle);
        SurgeSynthesizer *synth = inst->synth.get();

        const uint8_t msg_type = status & 0xF0;
        const char channel = static_cast<char>(status & 0x0F);

        switch (msg_type)
        {
        case 0x80: // Note Off
            synth->releaseNote(channel, static_cast<char>(data1 & 0x7F),
                               static_cast<char>(data2 & 0x7F));
            break;
        case 0x90: // Note On (velocity 0 = Note Off)
            if ((data2 & 0x7F) == 0)
            {
                synth->releaseNote(channel, static_cast<char>(data1 & 0x7F), 0);
            }
            else
            {
                synth->playNote(channel, static_cast<char>(data1 & 0x7F),
                                static_cast<char>(data2 & 0x7F), 0);
            }
            break;
        case 0xA0: // Polyphonic Aftertouch
            synth->polyAftertouch(channel, static_cast<char>(data1 & 0x7F), data2 & 0x7F);
            break;
        case 0xB0: // Control Change
            if ((data1 & 0x7F) == 120)
            {
                synth->allSoundOff();
            }
            else if ((data1 & 0x7F) == 123)
            {
                synth->allNotesOff();
            }
            else
            {
                synth->channelController(channel, data1 & 0x7F, data2 & 0x7F);
            }
            break;
        case 0xC0: // Program Change
            synth->programChange(channel, data1 & 0x7F);
            break;
        case 0xD0: // Channel Aftertouch
            synth->channelAftertouch(channel, data1 & 0x7F);
            break;
        case 0xE0: // Pitch Bend (14-bit signed centered at 8192 -> -8192..+8191)
        {
            const int value14 = ((static_cast<int>(data2 & 0x7F) << 7) | (data1 & 0x7F)) - 8192;
            synth->pitchBend(channel, value14);
            break;
        }
        default:
            break;
        }
    }

    WASM_EXPORT void wasm_synth_process_32(void *handle, float *out_l, float *out_r)
    {
        if (!handle || !out_l || !out_r)
        {
            return;
        }

        auto *inst = static_cast<WasmSynthInstance *>(handle);
        SurgeSynthesizer *synth = inst->synth.get();

        synth->process();
        std::memcpy(out_l, synth->output[0], BLOCK_SIZE * sizeof(float));
        std::memcpy(out_r, synth->output[1], BLOCK_SIZE * sizeof(float));
    }

    // The message of the last C++ exception an entry point caught, or "" if the last guarded call
    // succeeded.
    WASM_EXPORT const char *wasm_synth_last_error() { return lastError.c_str(); }

    // Where this module's Corresponding Source is: license, repository and commit, one line.
    WASM_EXPORT const char *wasm_synth_source_info()
    {
#ifndef SURGE_WASM_SOURCE_COMMIT
#define SURGE_WASM_SOURCE_COMMIT "unknown"
#endif
#ifndef SURGE_WASM_SOURCE_URL
#define SURGE_WASM_SOURCE_URL "https://github.com/signalsandsorcery/surge-wasm-headless"
#endif
        return "surge-wasm-headless (modified Surge XT) GPL-3.0-or-later " SURGE_WASM_SOURCE_URL
               " " SURGE_WASM_SOURCE_COMMIT;
    }

} // extern "C"
