/* =============================================================================
 * SYNWAVE - src/native/rx/dabplus.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * The DAB+ audio super frame (ETSI TS 102 563): Reed-Solomon RS(120, 110), Fire code, header and access units. The AAC
 * sound is decoded by libfaad2 (FAAD2, GPL-2.0-or-later) when the system has it: nothing of it is part of this
 * repository, it is loaded at run time and SYNWAVE_FAAD can name its file. AAC may need a patent licence where you use it.
 */
#include "rx.h"

#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#define OPEN(name) ((void *)LoadLibraryA(name))
#define SYMBOL(library, name) ((void *)GetProcAddress((HMODULE)(library), name))
#else
#include <dlfcn.h>
#define OPEN(name) dlopen(name, RTLD_NOW)
#define SYMBOL(library, name) dlsym(library, name)
#endif

#define WORD_ 120
#define DATA_ 110
#define PARITY_ 10
#define MAX_ROWS 24                                  /* 192 kbit/s */

/* ---- libfaad2 ------------------------------------------------------------- */
struct configuration {
    unsigned char defObjectType;
    unsigned long defSampleRate;
    unsigned char outputFormat, downMatrix, useOldADTSFormat, dontUpSampleImplicitSBR;
};
/* Only the first fields are read; the room after them holds what each version of the library adds. */
struct frame_info {
    unsigned long bytesconsumed, samples;
    unsigned char channels, error;
    unsigned long samplerate;
    unsigned char rest[512];
};

static struct {
    void *(*open)(void);
    void (*close)(void *);
    struct configuration *(*current)(void *);
    unsigned char (*set)(void *, struct configuration *);
    signed char (*init)(void *, unsigned char *, unsigned long, unsigned long *, unsigned char *);
    void *(*decode)(void *, struct frame_info *, unsigned char *, unsigned long);
    int state;                                       /* 0 not tried, 1 loaded, -1 not there */
} faad;

static int faad_load(void)
{
    if (faad.state) return faad.state > 0;
    faad.state = -1;
    const char *named = getenv("SYNWAVE_FAAD");
    static const char *const NAMES[] = { "libfaad.so.2", "libfaad-2.dll", "libfaad2.dll", "faad.dll", "libfaad.2.dylib" };
    void *library = NULL;
    if (named && *named) library = OPEN(named);
    else
        for (unsigned i = 0; !library && i < sizeof NAMES / sizeof *NAMES; i++) library = OPEN(NAMES[i]);
    if (!library) return 0;
    *(void **)&faad.open = SYMBOL(library, "NeAACDecOpen");
    *(void **)&faad.close = SYMBOL(library, "NeAACDecClose");
    *(void **)&faad.current = SYMBOL(library, "NeAACDecGetCurrentConfiguration");
    *(void **)&faad.set = SYMBOL(library, "NeAACDecSetConfiguration");
    *(void **)&faad.init = SYMBOL(library, "NeAACDecInit2");
    *(void **)&faad.decode = SYMBOL(library, "NeAACDecDecode");
    if (faad.open && faad.close && faad.current && faad.set && faad.init && faad.decode) faad.state = 1;
    return faad.state > 0;
}

/* The AudioSpecificConfig of a DAB+ programme: AAC LC with frames of 960 samples, SBR said explicitly. */
static size_t audio_config(unsigned dac_rate, int sbr, int stereo, uint8_t *out)
{
    unsigned core = sbr ? dac_rate / 2 : dac_rate;
    uint64_t value = 0;
    unsigned bits = 0;
#define PUT(number, width) (value = value << (width) | (number), bits += (width))
#define INDEX(rate) ((rate) == 48000 ? 3u : (rate) == 32000 ? 5u : (rate) == 24000 ? 6u : 8u)
    PUT(sbr ? 5u : 2u, 5);
    PUT(INDEX(core), 4);
    PUT(stereo ? 2u : 1u, 4);
    if (sbr) { PUT(INDEX(dac_rate), 4); PUT(2u, 5); }
    PUT(1u, 1);                                      /* frames of 960 samples */
    PUT(0u, 2);
    size_t size = (bits + 7) / 8;
    value <<= size * 8 - bits;
    for (size_t i = 0; i < size; i++) out[i] = (uint8_t)(value >> 8 * (size - 1 - i));
    return size;
}

/* ---- Reed-Solomon --------------------------------------------------------- */
static uint8_t exp_[510], log_[256];
static uint8_t times_[PARITY_][256];                 /* multiplication by alpha^j, the roots of the generator */

static void field(void)
{
    if (exp_[0]) return;
    unsigned value = 1;
    for (int i = 0; i < 255; i++) {
        exp_[i] = exp_[i + 255] = (uint8_t)value;
        log_[value] = (uint8_t)i;
        value <<= 1;
        if (value & 0x100) value ^= 0x11D;           /* x^8 + x^4 + x^3 + x^2 + 1 */
    }
    for (int j = 0; j < PARITY_; j++)
        for (int v = 1; v < 256; v++) times_[j][v] = exp_[log_[v] + j];
}

static uint8_t mul_(uint8_t a, uint8_t b) { return a && b ? exp_[log_[a] + log_[b]] : 0; }

/* The syndromes of the code word at block[row], block[row + rows], ...; true when one of them is not zero. */
static int syndromes(const uint8_t *word, unsigned rows, uint8_t s[PARITY_])
{
    int any = 0;
    for (int j = 0; j < PARITY_; j++) {
        uint8_t total = 0;
        for (unsigned i = 0; i < WORD_; i++) total = times_[j][total] ^ word[i * rows];
        s[j] = total;
        any |= total;
    }
    return any;
}

static uint8_t value_at(const uint8_t *poly, int size, uint8_t x)    /* constant term first */
{
    uint8_t total = 0;
    while (size--) total = mul_(total, x) ^ poly[size];
    return total;
}

/* Corrects one code word in place: the number of bytes changed, or -1 (word untouched) when too many are wrong. */
static int correct(uint8_t *word, unsigned rows)
{
    uint8_t s[PARITY_];
    if (!syndromes(word, rows, s)) return 0;
    uint8_t locator[2 * PARITY_ + 2] = { 1 }, previous[2 * PARITY_ + 2] = { 1 }, updated[2 * PARITY_ + 2], last = 1;
    int size = 1, previous_size = 1, length = 0, shift = 1;
    for (int n = 0; n < PARITY_; n++) {              /* Berlekamp-Massey */
        uint8_t difference = s[n];
        for (int i = 1; i <= length && i < size; i++) difference ^= mul_(locator[i], s[n - i]);
        if (!difference) { shift++; continue; }
        uint8_t factor = mul_(difference, exp_[255 - log_[last]]);
        int new_size = previous_size + shift > size ? previous_size + shift : size;
        if (new_size > 2 * PARITY_ + 1) return -1;
        memset(updated, 0, sizeof updated);
        memcpy(updated, locator, (size_t)size);
        for (int i = 0; i < previous_size; i++) updated[i + shift] ^= mul_(factor, previous[i]);
        if (2 * length <= n) {
            memcpy(previous, locator, sizeof previous);
            previous_size = size;
            last = difference;
            length = n + 1 - length;
            shift = 1;
        } else {
            shift++;
        }
        memcpy(locator, updated, sizeof locator);
        size = new_size;
    }
    if (length > PARITY_ / 2) return -1;
    int degrees[WORD_], found = 0;
    for (int d = 0; d < WORD_; d++)
        if (!value_at(locator, size, exp_[(255 - d) % 255])) degrees[found++] = d;
    if (found != length) return -1;
    uint8_t evaluator[PARITY_] = { 0 }, derivative[2 * PARITY_ + 2] = { 0 }, fixed[WORD_];
    for (int i = 0; i < PARITY_; i++)
        for (int j = 0; j <= i && j < size; j++) evaluator[i] ^= mul_(locator[j], s[i - j]);
    for (int i = 1; i < size; i++) derivative[i - 1] = i % 2 ? locator[i] : 0;
    for (int i = 0; i < WORD_; i++) fixed[i] = word[(unsigned)i * rows];
    for (int i = 0; i < found; i++) {
        int degree = degrees[i];
        uint8_t inverse = exp_[(255 - degree) % 255];
        uint8_t slope = value_at(derivative, size - 1, inverse);
        if (!slope) return -1;
        fixed[WORD_ - 1 - degree] ^= mul_(mul_(exp_[degree], value_at(evaluator, PARITY_, inverse)),
                                          exp_[255 - log_[slope]]);
    }
    if (syndromes(fixed, 1, s)) return -1;
    for (int i = 0; i < WORD_; i++) word[(unsigned)i * rows] = fixed[i];
    return length;
}

static uint16_t fire_code(const uint8_t *data, size_t size)  /* (x^11 + 1)(x^5 + x^3 + x^2 + x + 1) */
{
    uint16_t value = 0;
    while (size--) {
        value ^= (uint16_t)(*data++ << 8);
        for (int bit = 0; bit < 8; bit++) value = (uint16_t)(value & 0x8000 ? (value << 1) ^ 0x782F : value << 1);
    }
    return value;
}

/* ---- the reader ----------------------------------------------------------- */
struct dabplus {
    unsigned logical, rows;
    int locked, no_library, parameters;
    struct sound *sound;
    struct pad *pad;
    void *handle;
    int decoder_settings;
    unsigned long superframes, skipped, losses, length;
    size_t held;
    uint8_t buffer[5 * 3 * 192], block[5 * 3 * 192];
};

struct dabplus *dabplus_new(unsigned bitrate_kbps, struct sound *sound, struct pad *pad)
{
    if (bitrate_kbps % 8 || bitrate_kbps < 8 || bitrate_kbps > 8 * MAX_ROWS) return NULL;
    field();
    struct dabplus *d = calloc(1, sizeof *d);
    if (!d) return NULL;
    d->logical = 3 * bitrate_kbps;
    d->rows = bitrate_kbps / 8;
    d->sound = sound;
    d->pad = pad;
    d->parameters = -1;
    return d;
}

void dabplus_free(struct dabplus *d)
{
    if (d && d->handle) faad.close(d->handle);
    free(d);
}

static void decode_unit(struct dabplus *d, uint8_t *unit, size_t size, double seconds, unsigned dac_rate, int sbr, int stereo)
{
    if (!faad_load()) { d->no_library = 1; return; }
    int settings = (int)(dac_rate / 1000) << 2 | sbr << 1 | stereo;
    if (!d->handle || d->decoder_settings != settings) {
        if (d->handle) faad.close(d->handle);
        d->handle = faad.open();
        if (!d->handle) { issue(ERROR, "aac-decode", 1); return; }
        struct configuration *c = faad.current(d->handle);
        c->outputFormat = 1;                          /* 16 bit */
        faad.set(d->handle, c);
        uint8_t asc[8];
        unsigned long rate = 0;
        unsigned char channels = 0;
        if (faad.init(d->handle, asc, audio_config(dac_rate, sbr, stereo, asc), &rate, &channels) < 0) {
            faad.close(d->handle);
            d->handle = NULL;
            d->no_library = 1;                        /* this library does not take frames of 960 samples */
            return;
        }
        d->decoder_settings = settings;
    }
    uint8_t data[5 * 3 * 192 + 64];                   /* the library may look a little past the end */
    memcpy(data, unit, size);
    memset(data + size, 0, 64);
    struct frame_info info;
    memset(&info, 0, sizeof info);
    void *samples = faad.decode(d->handle, &info, data, (unsigned long)size);
    if (info.error) {
        issue(ERROR, "aac-decode", 1);
        sound_silence(d->sound, seconds);
        return;
    }
    if (samples && info.samples && info.channels)
        sound_write(d->sound, samples, (size_t)info.samples, (unsigned)info.samplerate, info.channels);
}

/* The header of a corrected super frame and its access units; 0 when the Fire code or the positions are wrong. */
static int superframe(struct dabplus *d)
{
    const uint8_t *block = d->block;
    if (fire_code(block + 2, 9) != (block[0] << 8 | block[1])) return 0;
    unsigned flags = block[2];
    int dac48 = flags & 0x40 ? 1 : 0, sbr = flags & 0x20 ? 1 : 0, stereo = flags & 0x10 ? 1 : 0, ps = flags & 0x08 ? 1 : 0;
    unsigned surround = flags & 0x07, dac_rate = dac48 ? 48000 : 32000;
    int count = sbr ? (dac48 ? 3 : 2) : (dac48 ? 6 : 4);
    unsigned first = count == 2 ? 5 : count == 3 ? 6 : count == 4 ? 8 : 11;
    unsigned starts[7];
    starts[0] = first;
    for (int i = 1; i < count; i++) {                 /* 12 bits each, one after another from byte 3 */
        unsigned at = 24 + 12 * (unsigned)(i - 1);
        unsigned window = (unsigned)block[at / 8] << 16 | (unsigned)block[at / 8 + 1] << 8 | block[at / 8 + 2];
        starts[i] = window >> (12 - at % 8) & 0xFFF;
    }
    starts[count] = d->rows * DATA_;
    for (int i = 0; i < count; i++)
        if (starts[i + 1] > d->rows * DATA_ || starts[i + 1] < starts[i] + 3) return 0;
    d->locked = 1;
    d->superframes++;
    if (flags & 0x80 || (ps && (!sbr || stereo)) || (surround > 2 && surround != 7)) issue(ERROR, "audio-parameters", 1);
    int parameters = (int)flags & 0x7F;
    if (d->parameters >= 0 && d->parameters != parameters) issue(WARNING, "audio-parameters-changed", 1);
    d->parameters = parameters;
    double seconds = 0.12 / count;
    for (int i = 0; i < count; i++) {
        uint8_t *unit = d->block + starts[i];
        size_t size = starts[i + 1] - starts[i] - 2;
        if (crc16(unit, size) != (unit[size] << 8 | unit[size + 1])) {
            issue(ERROR, "access-unit-crc", 1);
            pad_gap(d->pad);
            sound_silence(d->sound, seconds);
            continue;
        }
        decode_unit(d, unit, size, seconds, dac_rate, sbr, stereo);
        /* the PAD: a data_stream_element that is the first element of the unit */
        if (size >= 2 && unit[0] >> 5 == 4) {
            size_t length = unit[1], at = 2;
            if (length == 255 && size >= 3) { length += unit[2]; at = 3; }
            if (length >= 2 && at + length <= size) pad_feed(d->pad, unit + at, length);
        }
    }
    return 1;
}

void dabplus_feed(struct dabplus *d, const uint8_t *data, size_t size)
{
    size_t whole = 5u * d->logical;
    d->length += size;
    while (size) {
        size_t part = whole - d->held < size ? whole - d->held : size;
        memcpy(d->buffer + d->held, data, part);
        d->held += part;
        data += part;
        size -= part;
        while (d->held == whole) {
            memcpy(d->block, d->buffer, whole);
            unsigned long corrected = 0, failed = 0;
            for (unsigned row = 0; row < d->rows; row++) {
                int changed = correct(d->block + row, d->rows);
                if (changed < 0) failed++;
                else corrected += (unsigned long)changed;
            }
            if (superframe(d)) {
                if (corrected) issue(WARNING, "reed-solomon-corrected", corrected);
                if (failed) issue(ERROR, "reed-solomon-failed", failed);
                d->held = 0;
                break;
            }
            if (d->locked) {
                d->locked = 0;
                d->losses++;
                issue(ERROR, "superframe-lost", 1);
                pad_gap(d->pad);
            }
            d->skipped++;
            if (d->superframes) sound_silence(d->sound, 0.024);
            memmove(d->buffer, d->buffer + d->logical, whole - d->logical);
            d->held = whole - d->logical;
        }
    }
}

void dabplus_finish(struct dabplus *d)
{
    if (!d->superframes) issue(ERROR, "no-superframe", 1);
    else if (d->skipped && !d->losses) issue(INFO, "late-synchronisation", d->skipped);
    if (d->length % d->logical) issue(WARNING, "partial-frame", 1);
    if (d->no_library) issue(WARNING, "no-aac-decoder", 1);
}
