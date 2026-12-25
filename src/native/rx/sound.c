/* =============================================================================
 * SYNWAVE - src/native/rx/sound.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * Writes the samples (signed 16 bit little endian) as WAV or raw, keeps the level, and can hold to real time.
 */
#define _POSIX_C_SOURCE 200809L
#include "rx.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#endif

struct level { int peak; uint64_t squares, count; };
struct sound {
    const char *wav, *pcm;
    FILE *say, *wave, *raw;
    unsigned rate, channels;
    uint64_t samples;                        /* per channel */
    double meter, in_window, start;
    int realtime, failed;
    struct level total[2], window[2];
};

static double now(void)
{
#ifdef _WIN32
    return (double)GetTickCount64() / 1000;
#else
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
#endif
}

static void wait_seconds(double seconds)
{
#ifdef _WIN32
    Sleep((DWORD)(seconds * 1000));
#else
    struct timespec t = { (time_t)seconds, (long)((seconds - floor(seconds)) * 1e9) };
    nanosleep(&t, NULL);
#endif
}

struct sound *sound_new(const char *wav, const char *pcm, double meter_seconds, int realtime, FILE *say)
{
    struct sound *s = calloc(1, sizeof *s);
    if (s) { s->wav = wav; s->pcm = pcm; s->meter = meter_seconds; s->realtime = realtime; s->say = say; }
    return s;
}

static void little(uint8_t *at, uint32_t value, int size)
{
    for (int i = 0; i < size; i++) at[i] = (uint8_t)(value >> 8 * i);
}

/* A WAV header; `bytes` of samples, or the largest size when they are not known yet (a pipe). */
static void header(FILE *out, unsigned rate, unsigned channels, uint32_t bytes)
{
    uint8_t h[44] = "RIFF....WAVEfmt ";
    little(h + 4, bytes == 0xFFFFFFFFu ? bytes : bytes + 36, 4);
    little(h + 16, 16, 4);
    little(h + 20, 1, 2);
    little(h + 22, channels, 2);
    little(h + 24, rate, 4);
    little(h + 28, rate * channels * 2, 4);
    little(h + 32, channels * 2, 2);
    little(h + 34, 16, 2);
    memcpy(h + 36, "data", 4);
    little(h + 40, bytes, 4);
    fwrite(h, 1, sizeof h, out);
}

static FILE *target(struct sound *s, const char *name)
{
    if (!strcmp(name, "-")) return stdout;
    FILE *file = fopen(name, "wb");
    if (!file) { issue(ERROR, "write-failed", 1); s->failed = 1; }
    return file;
}

static void start(struct sound *s, unsigned rate, unsigned channels)
{
    s->rate = rate;
    s->channels = channels;
    s->start = now();
    if (s->wav && (s->wave = target(s, s->wav))) header(s->wave, rate, channels, 0xFFFFFFFFu);
    if (s->pcm && (s->raw = target(s, s->pcm)))
        fprintf(s->say, "raw samples: signed 16 bit little endian, %u Hz, %u channels\n", rate, channels);
}

static double decibels(double value) { return value > 0 ? 20 * log10(value / 32768) : -120.0; }

static void show(struct sound *s)
{
    fprintf(s->say, "level %8.1f s ", sound_seconds(s));
    for (unsigned ch = 0; ch < s->channels; ch++) {
        struct level *l = &s->window[ch];
        fprintf(s->say, " %s %6.1f dBFS rms %6.1f peak", s->channels == 1 ? "M" : ch ? "R" : "L",
                decibels(l->count ? sqrt((double)l->squares / (double)l->count) : 0), decibels(l->peak));
        memset(l, 0, sizeof *l);
    }
    fputc('\n', s->say);
    fflush(s->say);
    s->in_window = 0;
}

static void measure(struct level *l, const int16_t *samples, size_t count, unsigned step)
{
    int peak = 0;
    uint64_t squares = 0;
    for (size_t i = 0; i < count; i += step) {
        int value = samples[i], size = value < 0 ? -value : value;
        if (size > peak) peak = size;
        squares += (uint64_t)((int64_t)value * value);
    }
    if (peak > l->peak) l->peak = peak;
    l->squares += squares;
    l->count += count / step;
}

static void put(struct sound *s, FILE *file, const int16_t *samples, size_t count)
{
    if (!file) return;
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
    for (size_t i = 0; i < count; i++) {
        uint8_t two[2];
        little(two, (uint16_t)samples[i], 2);
        if (fwrite(two, 1, 2, file) != 2) s->failed = 1;
    }
#else
    if (fwrite(samples, 2, count, file) != count) s->failed = 1;
#endif
    if (file == stdout && fflush(file)) s->failed = 1;
}

int sound_write(struct sound *s, const int16_t *samples, size_t count, unsigned rate, unsigned channels)
{
    if (!channels || channels > 2 || !rate) return 0;
    if (!s->rate) start(s, rate, channels);
    if (channels != s->channels) {                    /* the output keeps the form it started with */
        int16_t other[2048];
        size_t done = 0, frames = count / channels;
        while (done < frames) {
            size_t part = frames - done < 1024 ? frames - done : 1024;
            for (size_t i = 0; i < part; i++) {
                if (s->channels == 2) other[2 * i] = other[2 * i + 1] = samples[done + i];
                else other[i] = samples[2 * (done + i)];
            }
            done += part;
            sound_write(s, other, part * s->channels, rate, s->channels);
        }
        return s->failed ? -1 : 0;
    }
    if (rate != s->rate) { issue(ERROR, "sample-rate-changed", 1); return 0; }
    put(s, s->wave, samples, count);
    put(s, s->raw, samples, count);
    s->samples += count / channels;
    for (unsigned ch = 0; ch < channels; ch++) {
        measure(&s->total[ch], samples + ch, count, channels);
        if (s->meter > 0) measure(&s->window[ch], samples + ch, count, channels);
    }
    if (s->meter > 0) {
        s->in_window += (double)(count / channels) / rate;
        if (s->in_window >= s->meter - 1e-9) show(s);
    }
    if (s->realtime) {
        double ahead = (double)s->samples / s->rate - (now() - s->start);
        if (ahead > 0.05) wait_seconds(ahead - 0.02);
    }
    return s->failed ? -1 : 0;
}

int sound_silence(struct sound *s, double seconds)
{
    static const int16_t quiet[2048];
    if (!s->rate) return 0;
    size_t left = (size_t)llround(seconds * s->rate) * s->channels;
    while (left) {
        size_t part = left < 2048 ? left : 2048;
        sound_write(s, quiet, part, s->rate, s->channels);
        left -= part;
    }
    return s->failed ? -1 : 0;
}

double sound_seconds(const struct sound *s) { return s->rate ? (double)s->samples / s->rate : 0; }
unsigned sound_channels(const struct sound *s) { return s->channels; }

void sound_levels(const struct sound *s, double peak[2], double rms[2])
{
    for (unsigned ch = 0; ch < 2; ch++) {
        const struct level *l = &s->total[ch];
        peak[ch] = decibels(l->peak);
        rms[ch] = decibels(l->count ? sqrt((double)l->squares / (double)l->count) : 0);
    }
}

int sound_close(struct sound *s)
{
    int failed = s->failed;
    if (s->wave) {
        if (s->wave != stdout) {
            if (!fseek(s->wave, 0, SEEK_SET))
                header(s->wave, s->rate, s->channels, (uint32_t)(s->samples * s->channels * 2));
            failed |= fclose(s->wave) != 0;
        } else {
            failed |= fflush(stdout) != 0;
        }
    }
    if (s->raw) failed |= s->raw != stdout ? fclose(s->raw) != 0 : fflush(stdout) != 0;
    free(s);
    return failed ? -1 : 0;
}
