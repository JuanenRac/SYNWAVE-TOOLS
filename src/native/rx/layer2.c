/* =============================================================================
 * SYNWAVE - src/native/rx/layer2.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * MPEG audio Layer II as DAB uses it (ETSI EN 300 401 clause 7), 48 and 24 kHz. The same reading as the decoder written
 * in Python (synwave_tools/mp2.py); the synthesis filter here is a 32 point fast cosine transform and a window that the
 * compiler turns into the vector instructions of the processor.
 */
#include "rx.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

static const uint16_t RATES_48K[] = { 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384 };
static const uint16_t RATES_24K[] = { 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160 };

/* Numbers of levels for each value of the bit allocation of a subband. */
static const uint16_t A0[] = { 3, 7, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383, 32767, 65535 };
static const uint16_t A1[] = { 3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 65535 };
static const uint16_t A2[] = { 3, 5, 7, 9, 15, 31, 65535 };
static const uint16_t A3[] = { 3, 5, 65535 };
static const uint16_t C0[] = { 3, 5, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383, 32767 };
static const uint16_t C1[] = { 3, 5, 9, 15, 31, 63, 127 };
static const uint16_t L0[] = { 3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383 };
static const uint16_t L1[] = { 3, 5, 9, 15, 31, 63, 127 };
static const uint16_t L2[] = { 3, 5, 9 };

struct row { uint8_t count, width, choices; const uint16_t *levels; };
static const struct row TABLE_HIGH[] = { { 3, 4, 15, A0 }, { 8, 4, 15, A1 }, { 12, 3, 7, A2 }, { 4, 2, 3, A3 }, { 0, 0, 0, 0 } };
static const struct row TABLE_LOW[] = { { 2, 4, 15, C0 }, { 6, 3, 7, C1 }, { 0, 0, 0, 0 } };
static const struct row TABLE_HALF[] = { { 4, 4, 15, L0 }, { 7, 3, 7, L1 }, { 19, 2, 3, L2 }, { 0, 0, 0, 0 } };

/* The synthesis window of the standard in 65536ths, its first half and the centre. The second half mirrors it. */
static const int32_t WINDOW_HALF[257] = {
    0,-1,-1,-1,-1,-1,-1,-2,-2,-2,-2,-3,-3,-4,-4,-5,-5,-6,-7,-7,-8,-9,-10,-11,-13,-14,-16,-17,-19,-21,-24,-26,
    -29,-31,-35,-38,-41,-45,-49,-53,-58,-63,-68,-73,-79,-85,-91,-97,-104,-111,-117,-125,-132,-139,-147,-154,
    -161,-169,-176,-183,-190,-196,-202,-208,
    213,218,222,225,227,228,228,227,224,221,215,208,200,189,177,163,146,127,106,83,57,29,-2,-36,-72,-111,-153,-197,
    -244,-294,-347,-401,-459,-519,-581,-645,-711,-779,-848,-919,-991,-1064,-1137,-1210,-1283,-1356,-1428,-1498,
    -1567,-1634,-1698,-1759,-1817,-1870,-1919,-1962,-2001,-2032,-2057,-2075,-2085,-2087,-2080,-2063,
    2037,2000,1952,1893,1822,1739,1644,1535,1414,1280,1131,970,794,605,402,185,-45,-288,-545,-814,-1095,-1388,
    -1692,-2006,-2330,-2663,-3004,-3351,-3705,-4063,-4425,-4788,-5153,-5517,-5879,-6237,-6589,-6935,-7271,-7597,
    -7910,-8209,-8491,-8755,-8998,-9219,-9416,-9585,-9727,-9838,-9916,-9959,-9966,-9935,-9863,-9750,-9592,-9389,
    -9139,-8840,-8492,-8092,-7640,-7134,
    6574,5959,5288,4561,3776,2935,2037,1082,70,-998,-2122,-3300,-4533,-5818,-7154,-8540,-9975,-11455,-12980,-14548,
    -16155,-17799,-19478,-21189,-22929,-24694,-26482,-28289,-30112,-31947,-33791,-35640,-37489,-39336,-41176,-43006,
    -44821,-46617,-48390,-50137,-51853,-53534,-55178,-56778,-58333,-59838,-61289,-62684,-64019,-65290,-66494,-67629,
    -68692,-69679,-70590,-71420,-72169,-72835,-73415,-73908,-74313,-74630,-74856,-74992,
    75038
};

static float window_[16][32];   /* term g of the window, for the 32 samples */
static float scales[64];
static float cosines[63];       /* 1 / (2 cos) of the fast transform: sizes 32, 16, 8, 4, 2 one after another */

static void tables(void)
{
    if (scales[0] != 0) return;
    float flat[512] = { 0 };
    for (int i = 0; i <= 256; i++) {
        flat[i] = (float)WINDOW_HALF[i] / 65536;
        if (i) flat[512 - i] = (float)(i % 64 == 0 ? WINDOW_HALF[i] : -WINDOW_HALF[i]) / 65536;
    }
    memcpy(window_, flat, sizeof flat);
    for (int i = 0; i < 63; i++) scales[i] = (float)pow(2.0, 1 - i / 3.0);
    const double pi = 3.14159265358979323846;
    int at = 0;
    for (int n = 32; n >= 2; n /= 2)
        for (int i = 0; i < n / 2; i++) cosines[at++] = (float)(0.5 / cos((2 * i + 1) * pi / (2 * n)));
}

/* DCT-II of n points (Lee), not scaled: out[m] = sum x[k] cos((2k + 1) m pi / 2n). */
#define DCT(name, n, half, offset, smaller) \
    static inline void name(float *x) \
    { \
        float even[half], odd[half]; \
        for (int i = 0; i < half; i++) { \
            even[i] = x[i] + x[n - 1 - i]; \
            odd[i] = (x[i] - x[n - 1 - i]) * cosines[offset + i]; \
        } \
        smaller(even); \
        smaller(odd); \
        for (int i = 0; i < half - 1; i++) { x[2 * i] = even[i]; x[2 * i + 1] = odd[i] + odd[i + 1]; } \
        x[n - 2] = even[half - 1]; \
        x[n - 1] = odd[half - 1]; \
    }

static inline void dct1(float *x) { (void)x; }
DCT(dct2, 2, 1, 30, dct1)
DCT(dct4, 4, 2, 28, dct2)
DCT(dct8, 8, 4, 24, dct4)
DCT(dct16, 16, 8, 16, dct8)
DCT(dct32, 32, 16, 0, dct16)

struct synthesis {
    float v[16][64];            /* the matrixed values of the last 16 sets */
    unsigned at;
};

/* 32 subband samples in, 32 samples of -1 to 1 out, `step` apart. */
static void synthesise(struct synthesis *s, const float *subbands, int16_t *out, unsigned step)
{
    float x[32], sum[32];
    memcpy(x, subbands, sizeof x);
    dct32(x);
    s->at = (s->at + 1) & 15;
    float *v = s->v[s->at];
    /* v[i] = sum of subband k times cos((16 + i)(2k + 1) pi / 64), from the transform by symmetry */
    for (int i = 0; i < 16; i++) v[i] = x[16 + i];
    v[16] = 0;
    for (int i = 17; i < 48; i++) v[i] = -x[48 - i];
    v[48] = -x[0];
    for (int i = 49; i < 64; i++) v[i] = -x[i - 48];
    for (int j = 0; j < 32; j++) sum[j] = v[j] * window_[0][j];
    for (int g = 1; g < 16; g++) {
        const float *past = s->v[(s->at - (unsigned)g) & 15] + 32 * (g & 1);
        for (int j = 0; j < 32; j++) sum[j] += past[j] * window_[g][j];
    }
    for (int j = 0; j < 32; j++) {
        float value = sum[j] * 32768;
        value = value > 32767 ? 32767 : value < -32768 ? -32768 : value;
        out[j * step] = (int16_t)lrintf(value);
    }
}

struct header { unsigned rate, bitrate, mode, bound, protect; };

static unsigned frame_size(const struct header *h) { return (h->rate == 48000 ? 3 : 6) * h->bitrate; }
static unsigned channels_of(const struct header *h) { return h->mode == 3 ? 1 : 2; }

/* The header at `data` (4 bytes) if it is one DAB can use. */
static int read_header(const uint8_t *data, struct header *h)
{
    if (data[0] != 0xFF || (data[1] & 0xF6) != 0xF4 || (data[2] & 0x0C) != 0x04 || (data[2] & 0x02)) return 0;
    unsigned index = data[2] >> 4;
    if (index < 1 || index > 14) return 0;
    int full = data[1] & 0x08;
    h->rate = full ? 48000 : 24000;
    h->bitrate = (full ? RATES_48K : RATES_24K)[index - 1];
    h->mode = data[3] >> 6;
    h->bound = h->mode == 1 ? 4 + 4 * ((data[3] >> 4) & 3) : 32;
    h->protect = !(data[1] & 1);
    return 1;
}

struct bits { const uint8_t *data; unsigned length, at; int short_; };

static inline unsigned take(struct bits *b, unsigned count)    /* count from 0 to 16 */
{
    if (b->at + count > b->length) { b->short_ = 1; return 0; }
    unsigned first = b->at >> 3;
    uint32_t window = (uint32_t)b->data[first] << 16;           /* the frame buffer has two bytes of room after it */
    window |= (uint32_t)b->data[first + 1] << 8 | b->data[first + 2];
    unsigned value = window >> (24 - (b->at & 7) - count) & ((1u << count) - 1);
    b->at += count;
    return value;
}

static unsigned take_long(struct bits *b, unsigned count)      /* up to 32 bits */
{
    if (count <= 16) return take(b, count);
    unsigned high = take(b, count - 16);
    return high << 16 | take(b, 16);
}

/* The CRC of ISO/IEC 11172-3: header bytes 3 and 4, then `count` bits from byte 6. */
static uint16_t frame_crc(const uint8_t *data, unsigned count)
{
    uint16_t crc = 0xFFFF;
    for (unsigned i = 0; i < 16 + count; i++) {
        unsigned place = i < 16 ? 16 + i : 48 + i - 16;
        unsigned top = (crc >> 15) ^ (data[place / 8] >> (7 - place % 8) & 1);
        crc = (uint16_t)(crc << 1);
        if (top) crc ^= 0x8005;
    }
    return crc;
}

/* The 36 sets of 32 subband samples of each channel. 0, or -1 when the frame cannot be read. */
static int subband_samples(const uint8_t *frame, const struct header *h, float out[2][36][32])
{
    const struct row *table = h->rate == 24000 ? TABLE_HALF
                              : h->bitrate / channels_of(h) >= 56 ? TABLE_HIGH : TABLE_LOW;
    unsigned channels = channels_of(h), limit = 0, width[32], choices[32];
    const uint16_t *levels_of[32];
    for (const struct row *r = table; r->count; r++)
        for (unsigned i = 0; i < r->count; i++, limit++) {
            width[limit] = r->width;
            choices[limit] = r->choices;
            levels_of[limit] = r->levels;
        }
    unsigned bound = h->bound < limit ? h->bound : limit;
    struct bits b = { frame, 8 * frame_size(h), h->protect ? 48u : 32u, 0 };
    unsigned start = b.at, levels[2][32] = { { 0 } }, selection[2][32] = { { 0 } };
    for (unsigned sb = 0; sb < limit; sb++) {
        for (unsigned ch = 0; ch < (sb < bound ? channels : 1); ch++) {
            unsigned index = take(&b, width[sb]);
            if (index > choices[sb]) return -1;
            levels[ch][sb] = index ? levels_of[sb][index - 1] : 0;
        }
        if (sb >= bound && channels == 2) levels[1][sb] = levels[0][sb];
    }
    for (unsigned sb = 0; sb < limit; sb++)
        for (unsigned ch = 0; ch < channels; ch++)
            if (levels[ch][sb]) selection[ch][sb] = take(&b, 2);
    if (b.short_ || (h->protect && frame_crc(frame, b.at - start) != (frame[4] << 8 | frame[5]))) return -1;
    float scale[2][32][3];
    for (unsigned sb = 0; sb < limit; sb++)
        for (unsigned ch = 0; ch < channels; ch++) {
            if (!levels[ch][sb]) continue;
            static const unsigned SENT[4] = { 3, 2, 1, 2 };
            unsigned kind = selection[ch][sb], sent[3] = { 0, 0, 0 };
            for (unsigned i = 0; i < SENT[kind]; i++)
                if ((sent[i] = take(&b, 6)) == 63) return -1;
            unsigned part[3] = { sent[0], sent[1], sent[2] };
            if (kind == 1) { part[1] = sent[0]; part[2] = sent[1]; }
            else if (kind == 2) { part[1] = part[2] = sent[0]; }
            else if (kind == 3) { part[1] = part[2] = sent[1]; }
            for (int i = 0; i < 3; i++) scale[ch][sb][i] = scales[part[i]];
        }
    memset(out, 0, sizeof(float) * 2 * 36 * 32);
    for (unsigned granule = 0; granule < 12; granule++) {
        unsigned part = granule / 4, set = 3 * granule;
        for (unsigned sb = 0; sb < limit; sb++)
            for (unsigned ch = 0; ch < (sb < bound ? channels : 1); ch++) {
                unsigned steps = levels[ch][sb];
                if (!steps) continue;
                int value[3];
                if (steps == 3 || steps == 5 || steps == 9) {   /* three samples in one code */
                    unsigned code = take(&b, steps == 3 ? 5 : steps == 5 ? 7 : 10);
                    value[0] = (int)(code % steps);
                    value[1] = (int)(code / steps % steps);
                    value[2] = (int)(code / steps / steps % steps);
                } else {
                    unsigned one = 32 - (unsigned)__builtin_clz(steps);
                    if (one <= 10) {
                        unsigned code = take_long(&b, 3 * one);
                        value[0] = (int)(code >> 2 * one);
                        value[1] = (int)(code >> one & steps);
                        value[2] = (int)(code & steps);
                    } else {
                        for (int i = 0; i < 3; i++) value[i] = (int)take(&b, one);
                    }
                }
                float inverse = 1.0f / (float)steps;
                unsigned first = sb < bound ? ch : 0, last = sb < bound ? ch + 1 : channels;
                for (unsigned target = first; target < last; target++) {
                    float factor = scale[target][sb][part] * inverse;
                    for (int i = 0; i < 3; i++)
                        out[target][set + (unsigned)i][sb] = (float)(2 * value[i] + 1 - (int)steps) * factor;
                }
            }
    }
    return b.short_ ? -1 : 0;
}

#define BUFFER (2 * 6 * 384 + 4 * 1024)

struct layer2 {
    unsigned bitrate, channels, rate;
    int locked;
    struct sound *sound;
    struct pad *pad;
    struct synthesis filter[2];
    unsigned long frames, skipped, losses;
    size_t held;
    uint8_t buffer[BUFFER];
    float samples[2][36][32];
    int16_t pcm[2 * 1152];
};

struct layer2 *layer2_new(unsigned bitrate_kbps, struct sound *sound, struct pad *pad)
{
    tables();
    struct layer2 *d = calloc(1, sizeof *d);
    if (d) { d->bitrate = bitrate_kbps; d->sound = sound; d->pad = pad; }
    return d;
}

void layer2_free(struct layer2 *d) { free(d); }

static void one_frame(struct layer2 *d, const uint8_t *data, const struct header *h)
{
    uint8_t frame[6 * 384 + 2];
    unsigned size = frame_size(h);
    memcpy(frame, data, size);
    frame[size] = frame[size + 1] = 0;
    if (!d->channels) { d->channels = channels_of(h); d->rate = h->rate; }
    else if (channels_of(h) != d->channels) issue(ERROR, "channels-changed", 1);
    d->frames++;
    if (!h->protect) issue(WARNING, "no-crc", 1);
    if (subband_samples(frame, h, d->samples)) {
        issue(ERROR, "frame-damaged", 1);
        pad_gap(d->pad);
        memset(d->samples, 0, sizeof d->samples);
    } else {
        unsigned scale_crc = h->rate == 24000 || h->bitrate / channels_of(h) >= 56 ? 4 : 2;
        /* the audio data up to the X-PAD, then the F-PAD */
        uint8_t field[6 * 384];
        size_t body = size - 2 - scale_crc - 6;
        memcpy(field, frame + 6, body);
        memcpy(field + body, frame + size - 2, 2);
        pad_feed(d->pad, field, body + 2);
    }
    for (unsigned ch = 0; ch < d->channels; ch++) {
        unsigned source = ch < channels_of(h) ? ch : channels_of(h) - 1;
        for (unsigned set = 0; set < 36; set++)
            synthesise(&d->filter[ch], d->samples[source][set], d->pcm + set * 32 * d->channels + ch, d->channels);
    }
    sound_write(d->sound, d->pcm, 1152u * d->channels, d->rate, d->channels);
}

static void run(struct layer2 *d, int final)
{
    size_t at = 0;
    while (at + 4 <= d->held) {
        struct header h, next;
        int good = read_header(d->buffer + at, &h);
        if (good && (h.bitrate != d->bitrate || (d->rate && h.rate != d->rate))) good = 0;
        if (good && !final && at + frame_size(&h) + (d->locked ? 0 : 4) > d->held) break;   /* not all here yet */
        if (good && at + frame_size(&h) > d->held) good = 0;
        if (good && !d->locked && at + frame_size(&h) + 4 <= d->held && !read_header(d->buffer + at + frame_size(&h), &next))
            good = 0;                                                /* the next one does not follow */
        if (!good) {
            if (d->locked) {
                d->locked = 0;
                d->losses++;
                issue(ERROR, "frame-lost", 1);
                pad_gap(d->pad);
            }
            d->skipped++;
            at++;
            continue;
        }
        d->locked = 1;
        one_frame(d, d->buffer + at, &h);
        at += frame_size(&h);
    }
    memmove(d->buffer, d->buffer + at, d->held - at);
    d->held -= at;
}

void layer2_feed(struct layer2 *d, const uint8_t *data, size_t size)
{
    while (size) {
        size_t room = BUFFER - d->held, part = size < room ? size : room;
        memcpy(d->buffer + d->held, data, part);
        d->held += part;
        data += part;
        size -= part;
        run(d, 0);
        if (d->held == BUFFER) d->held = 0;   /* cannot happen with a frame of at most 2304 bytes */
    }
}

void layer2_finish(struct layer2 *d)
{
    run(d, 1);
    if (!d->frames) issue(ERROR, "no-frame", 1);
    else if (d->held) issue(WARNING, "partial-frame", 1);
    if (d->skipped && !d->losses && d->frames) issue(INFO, "late-synchronisation", d->skipped);
}

int layer2_looks_like(const uint8_t *data, size_t size, unsigned bitrate_kbps)
{
    struct header h, next;
    for (size_t at = 0; at < 12u * bitrate_kbps && at + 4 <= size; at++)
        if (read_header(data + at, &h) && h.bitrate == bitrate_kbps && at + frame_size(&h) + 4 <= size
            && read_header(data + at + frame_size(&h), &next))
            return 1;
    return 0;
}
