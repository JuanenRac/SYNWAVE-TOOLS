/* =============================================================================
 * SYNWAVE - src/native/rx/main.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * synwave-rx: the sound, dynamic label and slideshow of one programme of an ETI(NI) or EDI stream (no radio), with little
 * processor time and memory. The input is read as it arrives, so a pipe from a demodulator is received live.
 *
 *     synwave-rx stream.eti --list
 *     synwave-rx stream.eti --service "Radio One" --wav out.wav [--out DIR] [--meter]
 *     some-source | synwave-rx - --service 4001 --pcm - | some-player
 *
 * Exit code 0 without errors, 1 with errors (with --strict also with warnings), 2 when there is nothing to do.
 * The analyzers, the reports in full and EDI with lost fragments are in the Python receiver (synwave_tools.receiver).
 */
#include "rx.h"

#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <direct.h>
#include <fcntl.h>
#include <io.h>
#define MKDIR(path) _mkdir(path)
#else
#include <signal.h>
#include <strings.h>
#include <sys/stat.h>
#define MKDIR(path) mkdir(path, 0777)
#endif

#define ETI_BYTES 6144
#define SELECT_FRAMES 500                /* twelve seconds: how long the choice of a service is waited for */
#define LABEL_FRAMES 84                  /* about two seconds: by then every label has been seen */
#define MAX_SILENCE 250                  /* logical frames of silence put in for frames that are missing */
#define MAX_HELD_BYTES (4u << 20)
#define MAX_AF (1u << 16)

struct stream { unsigned scid, size; const uint8_t *data; };
struct frame {
    unsigned count, modulus, streams;
    struct stream stream[64];
    const uint8_t *fic;
    size_t fic_size;
};

static struct {
    const char *input, *service, *out, *wav, *pcm;
    int subchannel, component, first, list, json, strict, realtime;
    double meter;
} options = { .subchannel = -1 };

static struct ensemble ensemble = { .eid = -1 };
static struct sound *sound;
static struct pad *pad;
static FILE *say;

/* The frames held until the programme is chosen: only the count and the streams of each. */
struct held { unsigned count, modulus, streams; size_t size; struct stream *stream; };
static struct held held[SELECT_FRAMES];
static unsigned held_frames, seen_frames;
static size_t held_bytes;

static struct {
    int done, sub_channel, has_count, has_sid;
    unsigned size, count, modulus;
    uint32_t sid;
    struct layer2 *layer2;
    struct dabplus *dabplus;
    char label[64];
} chosen;

static int fail(const char *what, const char *detail)
{
    fprintf(stderr, "RECEIVER=ERROR %s%s\n", what, detail);
    return 2;
}

/* ---- services ------------------------------------------------------------- */
static void sid_text(uint32_t sid, char *out) { sprintf(out, sid <= 0xFFFF ? "%04X" : "%08X", (unsigned)sid); }

/* The audio component number `index` of a service, the primary ones first. */
static const struct component *audio(const struct service *s, int index)
{
    int seen = 0;
    for (int primary = 1; primary >= 0; primary--)
        for (int i = 0; i < s->components; i++)
            if (s->part[i].primary == primary && (s->part[i].type == 0 || s->part[i].type == 63) && seen++ == index)
                return &s->part[i];
    return NULL;
}

static int same_name(const char *a, const char *b)
{
#ifdef _WIN32
    return !_stricmp(a, b);
#else
    return !strcasecmp(a, b);
#endif
}

static const struct service *find(void)
{
    const struct service *only = NULL;
    int with_audio = 0;
    if (options.service) {
        for (int i = 0; i < ensemble.services; i++) {
            const struct service *s = &ensemble.service[i];
            if ((same_name(s->label, options.service) || same_name(s->short_label, options.service))
                && audio(s, options.component))
                return s;
        }
        char *end;
        unsigned long number = strtoul(options.service, &end, 16);
        if (*options.service && !*end)
            for (int i = 0; i < ensemble.services; i++)
                if (ensemble.service[i].sid == number && audio(&ensemble.service[i], options.component))
                    return &ensemble.service[i];
        return NULL;
    }
    for (int i = 0; i < ensemble.services; i++)
        if (audio(&ensemble.service[i], options.component)) {
            if (!only) only = &ensemble.service[i];
            with_audio++;
        }
    return with_audio == 1 || options.first ? only : NULL;
}

/* A label inside a JSON string: it has no control characters (charset_text). */
static void quoted(FILE *out, const char *text)
{
    for (; *text; text++) {
        if (*text == '"' || *text == '\\') fputc('\\', out);
        fputc(*text, out);
    }
}

static void list(FILE *out, int json)
{
    if (json) {
        fprintf(out, "{\"eid\": %d, \"label\": \"", ensemble.eid);
        quoted(out, ensemble.label);
        fputs("\", \"services\": [", out);
    } else fprintf(out, "ensemble %04X %s\n", ensemble.eid < 0 ? 0 : ensemble.eid, *ensemble.label ? ensemble.label : "(no label)");
    for (int i = 0; i < ensemble.services; i++) {
        const struct service *s = &ensemble.service[i];
        char sid[12];
        sid_text(s->sid, sid);
        if (json) {
            fprintf(out, "%s{\"sid\": %u, \"label\": \"", i ? ", " : "", (unsigned)s->sid);
            quoted(out, s->label);
            fputs("\", \"components\": [", out);
        } else {
            fprintf(out, "  %s  %-16s ", sid, *s->label ? s->label : "(no label)");
        }
        for (int n = 0; audio(s, n); n++) {
            const struct component *c = audio(s, n);
            if (json)
                fprintf(out, "%s{\"sub_channel\": %u, \"codec\": \"%s\"}", n ? ", " : "", c->sub_channel,
                        c->type ? "dab+" : "dab");
            else
                fprintf(out, "%s sub-channel %u, %s", n ? ";" : "", c->sub_channel, c->type ? "DAB+" : "DAB");
        }
        fputs(json ? "]}" : "\n", out);
    }
    if (json) fputs("]}\n", out);
}

/* ---- the programme -------------------------------------------------------- */
static void feed(const uint8_t *data, size_t size)
{
    if (chosen.layer2) layer2_feed(chosen.layer2, data, size);
    else dabplus_feed(chosen.dabplus, data, size);
}

static void play(unsigned count, unsigned modulus, const struct stream *stream, unsigned streams)
{
    if (chosen.has_count) {
        unsigned missing = (count + modulus - chosen.count - 1) % modulus;
        if (missing && missing <= MAX_SILENCE) {     /* frames that did not arrive: the sound keeps its time */
            issue(WARNING, "frames-missing", missing);
            if (chosen.layer2) {
                pad_gap(pad);
                sound_silence(sound, 0.024 * missing);
            } else {
                static const uint8_t zeros[3 * 192];
                for (unsigned i = 0; i < missing; i++) feed(zeros, chosen.size);
            }
        }
    }
    chosen.has_count = 1;
    chosen.count = count;
    chosen.modulus = modulus;
    for (unsigned i = 0; i < streams; i++)
        if (stream[i].scid == (unsigned)chosen.sub_channel) {
            if (stream[i].size == chosen.size) feed(stream[i].data, stream[i].size);
            else issue(ERROR, "sub-channel-changed", 1);
            break;
        }
}

/* Returns -1 when still waiting, 0 when chosen, 2 when there is no such programme. */
static int choose(int final)
{
    int complete = final || held_frames >= LABEL_FRAMES;
    const struct service *service = NULL;
    const struct component *component = NULL;
    int sub_channel = options.subchannel, type = -1;
    if (sub_channel >= 0) {
        for (int i = 0; i < ensemble.services && !component; i++)
            for (int n = 0; audio(&ensemble.service[i], n); n++)
                if (audio(&ensemble.service[i], n)->sub_channel == sub_channel) {
                    service = &ensemble.service[i];
                    component = audio(service, n);
                    break;
                }
        if (!component && !complete) return -1;
    } else {
        if (options.service || complete) service = find();
        if (!service) {
            if (!final) return -1;
            list(stderr, 0);
            return fail(options.service ? "there is no audio service " : "choose a service with --service",
                        options.service ? options.service : "");
        }
        component = audio(service, options.component);
        sub_channel = component->sub_channel;
    }
    if (component) type = component->type;
    unsigned size = 0;
    for (unsigned n = 0; n < held_frames && !size; n++)
        for (unsigned i = 0; i < held[n].streams; i++)
            if (held[n].stream[i].scid == (unsigned)sub_channel) size = held[n].stream[i].size;
    if (!size) return final ? fail("the stream has no such sub-channel", "") : -1;
    unsigned bitrate = size * 8 / 24;
    if (size != 3 * bitrate) return fail("this sub-channel has no size of an audio programme", "");
    if (type < 0) {                                    /* no service names it: look at the bytes */
        uint8_t look[32 * 3 * 384];
        size_t length = 0;
        for (unsigned n = 0; n < held_frames; n++)
            for (unsigned i = 0; i < held[n].streams; i++)
                if (held[n].stream[i].scid == (unsigned)sub_channel && length + held[n].stream[i].size <= sizeof look) {
                    memcpy(look + length, held[n].stream[i].data, held[n].stream[i].size);
                    length += held[n].stream[i].size;
                }
        type = layer2_looks_like(look, length, bitrate) ? 0 : 63;
    }
    chosen.sub_channel = sub_channel;
    chosen.size = size;
    if (service) {
        chosen.has_sid = 1;
        chosen.sid = service->sid;
        memcpy(chosen.label, service->label, sizeof chosen.label);
    }
    if (type == 0) chosen.layer2 = bitrate <= 384 ? layer2_new(bitrate, sound, pad) : NULL;
    else chosen.dabplus = dabplus_new(bitrate, sound, pad);
    if (!chosen.layer2 && !chosen.dabplus) return fail("this sub-channel has no size of an audio programme", "");
    chosen.done = 1;
    if (*chosen.label) fprintf(say, "playing %s: ", chosen.label);
    else fputs("playing ", say);
    fprintf(say, "sub-channel %d, %s, %u kbit/s\n", sub_channel, type ? "DAB+" : "DAB", bitrate);
    fflush(say);
    for (unsigned n = 0; n < held_frames; n++) {
        play(held[n].count, held[n].modulus, held[n].stream, held[n].streams);
        free(held[n].stream);
    }
    held_frames = 0;
    return 0;
}

/* One logical frame. Returns -1 to go on, or the exit code to stop with. */
static int take(const struct frame *frame)
{
    if (!chosen.done && frame->fic_size) fic_feed(&ensemble, frame->fic, frame->fic_size);
    seen_frames++;
    if (options.list) {
        int complete = seen_frames >= 2 * LABEL_FRAMES && *ensemble.label && ensemble.services;
        for (int i = 0; complete && i < ensemble.services; i++)
            complete = *ensemble.service[i].label && ensemble.service[i].components;
        return complete ? 0 : -1;
    }
    if (chosen.done) {
        play(frame->count, frame->modulus, frame->stream, frame->streams);
        return -1;
    }
    size_t size = 0;
    for (unsigned i = 0; i < frame->streams; i++) size += frame->stream[i].size;
    struct held *h = &held[held_frames];
    size_t table = frame->streams * sizeof(struct stream);
    h->stream = malloc(table + size + 1);
    if (!h->stream) return fail("out of memory", "");
    uint8_t *at = (uint8_t *)h->stream + table;
    for (unsigned i = 0; i < frame->streams; i++) {
        h->stream[i] = frame->stream[i];
        memcpy(at, frame->stream[i].data, frame->stream[i].size);
        h->stream[i].data = at;
        at += frame->stream[i].size;
    }
    h->streams = frame->streams;
    h->count = frame->count;
    h->modulus = frame->modulus;
    held_bytes += table + size;
    held_frames++;
    int code = choose(held_frames == SELECT_FRAMES || held_bytes >= MAX_HELD_BYTES);
    return code == 2 ? 2 : -1;
}

/* ---- ETI(NI) -------------------------------------------------------------- */
static int eti_frame(const uint8_t *data, struct frame *frame)
{
    uint32_t sync = (uint32_t)data[1] << 16 | (uint32_t)data[2] << 8 | data[3];
    if (sync != 0x073AB6 && sync != 0xF8C549) { issue(ERROR, "frame-sync", 1); return 0; }
    int ficf = data[5] & 0x80;
    unsigned streams = data[5] & 0x7F, mode = (data[6] >> 3) & 3, words = (data[6] & 7u) << 8 | data[7];
    unsigned header_end = 8 + 4 * streams;
    if (streams > 64 || data[4] >= 250) { issue(ERROR, "frame-header", 1); return 0; }
    if (crc16(data + 4, header_end - 2) != (data[header_end + 2] << 8 | data[header_end + 3])) {
        issue(ERROR, "header-crc", 1);
        return 0;
    }
    unsigned fic_size = ficf ? (mode == 3 ? 128 : 96) : 0, size = fic_size, start = header_end + 4;
    for (unsigned i = 0; i < streams; i++) {
        const uint8_t *at = data + 8 + 4 * i;
        frame->stream[i].scid = at[0] >> 2;
        frame->stream[i].size = ((at[2] & 3u) << 8 | at[3]) * 8;
        size += frame->stream[i].size;
    }
    if (words != streams + 1 + size / 4 || start + size + 8 > ETI_BYTES) { issue(ERROR, "frame-length", 1); return 0; }
    if (crc16(data + start, size) != (data[start + size] << 8 | data[start + size + 1])) issue(ERROR, "data-crc", 1);
    frame->count = data[4];
    frame->modulus = 250;
    frame->streams = streams;
    frame->fic = data + start;
    frame->fic_size = fic_size;
    const uint8_t *at = data + start + fic_size;
    for (unsigned i = 0; i < streams; i++) {
        frame->stream[i].data = at;
        at += frame->stream[i].size;
    }
    return 1;
}

/* ---- EDI: AF packets, and PFT fragments when all of a packet arrive ------- */
static int af_packet(const uint8_t *data, size_t size)
{
    if (size < 12 || data[0] != 'A' || data[1] != 'F') { issue(ERROR, "af-sync", 1); return -1; }
    size_t length = (size_t)data[2] << 24 | (size_t)data[3] << 16 | (size_t)data[4] << 8 | data[5];
    if (size != 12 + length) { issue(ERROR, "af-length", 1); return -1; }
    if (data[8] & 0x80 && crc16(data, 10 + length) != (data[10 + length] << 8 | data[11 + length])) {
        issue(ERROR, "af-crc", 1);
        return -1;
    }
    static struct frame frame;
    frame.streams = 0;
    frame.fic_size = 0;
    int deti = 0;
    const uint8_t *tags = data + 10;
    for (size_t at = 0; at + 8 <= length;) {
        const uint8_t *name = tags + at, *value = name + 8;
        size_t bits = (size_t)name[4] << 24 | (size_t)name[5] << 16 | (size_t)name[6] << 8 | name[7];
        size_t item = bits / 8 + (bits % 8 != 0);
        if (item > length - at - 8) { issue(ERROR, "tag-length", 1); return -1; }
        at += 8 + item;
        if (!memcmp(name, "deti", 4) && item >= 6) {
            unsigned flags = (unsigned)value[0] << 8 | value[1], mode = value[3] >> 6;
            size_t fic_size = flags & 0x4000 ? (mode == 3 ? 128 : 96) : 0, start = 6 + (flags & 0x8000 ? 8 : 0);
            if (start + fic_size > item) { issue(ERROR, "deti", 1); return -1; }
            frame.count = ((flags >> 8) & 0x1F) * 250 + (flags & 0xFF);
            frame.modulus = 5000;
            frame.fic = value + start;
            frame.fic_size = fic_size;
            deti = 1;
        } else if (!memcmp(name, "est", 3) && item >= 3 && frame.streams < 64) {
            struct stream *s = &frame.stream[frame.streams++];
            s->scid = value[0] >> 2;
            s->data = value + 3;
            s->size = (unsigned)(item - 3);
        }
    }
    return deti ? take(&frame) : -1;
}

#define PFT_SLOTS 4
#define PFT_FRAGMENTS 64
static struct pft {
    int used, fec, k, z;
    unsigned pseq, count, got;
    size_t size;
    uint8_t *part[PFT_FRAGMENTS];
    size_t length[PFT_FRAGMENTS];
} pft[PFT_SLOTS];

static void pft_drop(struct pft *p)
{
    if (p->used && p->got < p->count) issue(ERROR, "pft-packet-lost", 1);
    for (int i = 0; i < PFT_FRAGMENTS; i++) free(p->part[i]);
    memset(p, 0, sizeof *p);
}

/* A packet with all its fragments. With Reed-Solomon the data is sent as it is, the parity after it in each chunk, and
 * nothing has to be rebuilt; a packet with a fragment missing is left to the Python receiver, which rebuilds it. */
static int pft_packet(struct pft *p)
{
    static uint8_t packet[MAX_AF];
    size_t length = 0;
    if (!p->fec) {
        for (unsigned i = 0; i < p->count; i++) {
            if (length + p->length[i] > sizeof packet) return -1;
            memcpy(packet + length, p->part[i], p->length[i]);
            length += p->length[i];
        }
    } else {
        size_t word = (size_t)p->k + 48, chunks = p->count * p->length[0] / word;
        length = chunks * (size_t)p->k;
        if (!chunks || length < (size_t)p->z + 12 || length > sizeof packet) return -1;
        for (size_t number = 0; number < chunks; number++)
            for (size_t i = 0; i < (size_t)p->k; i++) {
                size_t at = number * word + i;
                if (at / p->count >= p->length[at % p->count]) return -1;
                packet[number * (size_t)p->k + i] = p->part[at % p->count][at / p->count];
            }
        length -= (size_t)p->z;
    }
    return af_packet(packet, length);
}

static int pft_fragment(const uint8_t *data, size_t size)
{
    static unsigned next_slot, last_done = 0x10000;
    unsigned flags = (unsigned)data[10] << 8 | data[11], pseq = (unsigned)data[2] << 8 | data[3];
    size_t index = (size_t)data[4] << 16 | (size_t)data[5] << 8 | data[6];
    size_t count = (size_t)data[7] << 16 | (size_t)data[8] << 8 | data[9];
    size_t header = 14 + (flags & 0x8000 ? 2 : 0) + (flags & 0x4000 ? 4 : 0), length = flags & 0x3FFF;
    if (size != header + length || !length || crc16(data, header - 2) != (data[header - 2] << 8 | data[header - 1])) {
        issue(ERROR, "pft-fragment", 1);
        return -1;
    }
    if (index >= count || count > PFT_FRAGMENTS) { issue(ERROR, "pft-unsupported", 1); return -1; }
    if (pseq == last_done) return -1;
    struct pft *p = NULL;
    for (int i = 0; i < PFT_SLOTS; i++)
        if (pft[i].used && pft[i].pseq == pseq) p = &pft[i];
    if (!p) {
        p = &pft[next_slot++ % PFT_SLOTS];
        pft_drop(p);
        p->used = 1;
        p->pseq = pseq;
        p->count = (unsigned)count;
        p->fec = (flags & 0x8000) != 0;
        if (p->fec) { p->k = data[12]; p->z = data[13]; }
        if (p->fec && (p->k < 1 || p->k > 207)) { issue(ERROR, "pft-fragment", 1); p->used = 0; return -1; }
    }
    if (count != p->count || p->part[index]) return -1;
    p->part[index] = malloc(length);
    if (!p->part[index]) return fail("out of memory", "");
    memcpy(p->part[index], data + header, length);
    p->length[index] = length;
    if (++p->got < p->count) return -1;
    last_done = pseq;
    int code = pft_packet(p);
    pft_drop(p);
    return code;
}

/* ---- input ---------------------------------------------------------------- */
static int run_eti(FILE *in, uint8_t *data, size_t have)
{
    static struct frame frame;
    for (;;) {
        have += fread(data + have, 1, ETI_BYTES - have, in);
        if (!have) return -1;
        if (have < ETI_BYTES) { issue(ERROR, "truncated-frame", 1); return -1; }
        have = 0;
        if (eti_frame(data, &frame)) {
            int code = take(&frame);
            if (code >= 0) return code;
        }
    }
}

static int run_edi(FILE *in, const uint8_t *first, size_t have)
{
    static uint8_t data[MAX_AF + 4096];
    memcpy(data, first, have);
    for (;;) {
        size_t at = 0;
        while (have - at >= 14) {
            const uint8_t *piece = data + at;
            size_t size = 0;
            if (piece[0] == 'A' && piece[1] == 'F') {
                size_t length = (size_t)piece[2] << 24 | (size_t)piece[3] << 16 | (size_t)piece[4] << 8 | piece[5];
                size = length <= MAX_AF - 12 ? 12 + length : 0;
            } else if (piece[0] == 'P' && piece[1] == 'F') {
                unsigned flags = (unsigned)piece[10] << 8 | piece[11];
                size = 14 + (flags & 0x8000 ? 2 : 0) + (flags & 0x4000 ? 4 : 0) + (flags & 0x3FFF);
            }
            if (!size) { issue(ERROR, "edi-junk", 1); at++; continue; }   /* up to the next mark */
            if (have - at < size) break;
            int code = piece[0] == 'A' ? af_packet(piece, size) : pft_fragment(piece, size);
            if (code >= 0) return code;
            at += size;
        }
        memmove(data, data + at, have - at);
        have -= at;
        /* short reads, so that a live stream is held back by little */
        size_t room = sizeof data - have, got = fread(data + have, 1, room < 512 ? room : 512, in);
        if (!got) { if (have) issue(ERROR, "truncated-frame", 1); return -1; }
        have += got;
    }
}

/* The folder of --out with the folders above it; what cannot be made shows when the first file is written. */
static void make_folder(const char *folder)
{
    char path[1024];
    if (snprintf(path, sizeof path, "%s", folder) >= (int)sizeof path) return;
    for (char *c = path + 1; *path && *c; c++)
        if (*c == '/') {
            *c = 0;
            (void)MKDIR(path);
            *c = '/';
        }
    (void)MKDIR(path);
}

/* ---- the command ---------------------------------------------------------- */
static const char USAGE[] =
    "usage: synwave-rx FILE|- [--list] [--service NAME|SID] [--subchannel N] [--first] [--component N]\n"
    "                  [--wav FILE] [--pcm FILE] [--out DIR] [--meter [SECONDS]] [--realtime] [--json] [--strict]\n";

static int arguments(int argc, char **argv)
{
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i], *value = i + 1 < argc ? argv[i + 1] : NULL;
        if (!strcmp(a, "--list")) options.list = 1;
        else if (!strcmp(a, "--first")) options.first = 1;
        else if (!strcmp(a, "--json")) options.json = 1;
        else if (!strcmp(a, "--strict")) options.strict = 1;
        else if (!strcmp(a, "--realtime")) options.realtime = 1;
        else if (!strcmp(a, "--meter")) {
            options.meter = 1.0;
            char *end;
            if (value) {
                double seconds = strtod(value, &end);
                if (*value && !*end && seconds > 0) { options.meter = seconds; i++; }
            }
        } else if (!strcmp(a, "--help")) {
            fputs(USAGE, stdout);
            exit(0);
        } else if (a[0] == '-' && a[1]) {
            if (!value) return 0;
            i++;
            if (!strcmp(a, "--service")) options.service = value;
            else if (!strcmp(a, "--subchannel")) options.subchannel = atoi(value);
            else if (!strcmp(a, "--component")) options.component = atoi(value);
            else if (!strcmp(a, "--wav")) options.wav = value;
            else if (!strcmp(a, "--pcm")) options.pcm = value;
            else if (!strcmp(a, "--out")) options.out = value;
            else return 0;
        } else if (!options.input) {
            options.input = a;
        } else {
            return 0;
        }
    }
    return options.input && !(options.service && options.subchannel >= 0)
           && !(options.wav && options.pcm && !strcmp(options.wav, "-") && !strcmp(options.pcm, "-"));
}

int main(int argc, char **argv)
{
    if (!arguments(argc, argv)) { fputs(USAGE, stderr); return 2; }
    int piped = (options.wav && !strcmp(options.wav, "-")) || (options.pcm && !strcmp(options.pcm, "-"));
    say = piped ? stderr : stdout;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), piped ? _O_BINARY : _O_TEXT);
#else
    signal(SIGPIPE, SIG_IGN);                        /* a player that stops is a write error, not a death */
#endif
    FILE *in = !strcmp(options.input, "-") ? stdin : fopen(options.input, "rb");
    if (!in) return fail("cannot open ", options.input);
    sound = sound_new(options.wav, options.pcm, options.meter, options.realtime, say);
    if (options.out) make_folder(options.out);
    pad = pad_new(options.out, say);
    if (!sound || !pad) return fail("out of memory", "");
    /* a live stream is taken as it arrives: no buffer of the library on the input */
    if (in == stdin) setvbuf(in, NULL, _IONBF, 0);

    static uint8_t data[ETI_BYTES];
    size_t have = fread(data, 1, 2, in);
    int edi = have == 2 && (!memcmp(data, "AF", 2) || !memcmp(data, "PF", 2));
    int code = edi ? run_edi(in, data, have) : run_eti(in, data, have);
    if (in != stdin) fclose(in);
    for (int i = 0; i < PFT_SLOTS; i++) pft_drop(&pft[i]);

    if (options.list) {
        list(stdout, options.json);
        return ensemble.services ? 0 : 2;
    }
    if (code != 2 && !chosen.done) code = choose(1) == 2 ? 2 : -1;
    for (unsigned n = 0; n < held_frames; n++) free(held[n].stream);
    held_frames = 0;
    if (code == 2 || !chosen.done) {
        sound_close(sound);
        pad_free(pad);
        return code == 2 ? 2 : fail("nothing to receive", "");
    }
    if (chosen.layer2) layer2_finish(chosen.layer2);
    else dabplus_finish(chosen.dabplus);

    double seconds = sound_seconds(sound), peak[2], rms[2];
    unsigned channels = sound_channels(sound);
    sound_levels(sound, peak, rms);
    int broken = sound_close(sound);
    if (broken) issue(ERROR, "write-failed", 1);
    unsigned long errors = issue_total(ERROR), warnings = issue_total(WARNING);
    if (options.json) {
        fprintf(say, "{\"result\": \"%s\", \"errors\": %lu, \"warnings\": %lu, \"sub_channel\": %d, \"codec\": \"%s\", "
                     "\"seconds\": %.3f, \"channels\": %u, \"labels\": %lu, \"pictures\": %lu, \"issues\": [",
                errors ? "FAIL" : "PASS", errors, warnings, chosen.sub_channel, chosen.layer2 ? "dab" : "dab+", seconds,
                channels, pad_labels(pad), pad_pictures(pad));
        issues_print(say, 1);
        fputs("]}\n", say);
    } else {
        fprintf(say, "RECEIVER=%s errors=%lu warnings=%lu\n", errors ? "FAIL" : "PASS", errors, warnings);
        if (seconds > 0)
            fprintf(say, "audio: %.3f s, %u channels; rms %.1f %.1f dBFS, peak %.1f %.1f dBFS\n", seconds, channels,
                    rms[0], rms[channels - 1], peak[0], peak[channels - 1]);
        else
            fprintf(say, "audio: none of sub-channel %d\n", chosen.sub_channel);
        fprintf(say, "labels: %lu, pictures: %lu\n", pad_labels(pad), pad_pictures(pad));
        issues_print(say, 0);
    }
    if (chosen.layer2) layer2_free(chosen.layer2);
    else dabplus_free(chosen.dabplus);
    pad_free(pad);
    return errors || (options.strict && warnings) ? 1 : 0;
}
