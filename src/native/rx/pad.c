/* =============================================================================
 * SYNWAVE - src/native/rx/pad.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * Programme associated data: X-PAD and F-PAD (ETSI EN 300 401 clause 7.4), the dynamic label and the MOT slideshow in
 * header mode (ETSI EN 301 234, TS 101 499), and the DL Plus tags of the label (ETSI TS 102 980).
 */
#include "rx.h"

#include <stdlib.h>
#include <string.h>

enum { LENGTH_INDICATOR = 1, DLS_START = 2, DLS_MORE = 3, MOT_START = 12, MOT_MORE = 13 };
#define MAX_BODY (1u << 20)
#define MAX_OBJECTS 4
#define MAX_SEGMENTS 256
#define MAX_SEEN 64
static const uint8_t SIZES[8] = { 4, 6, 8, 12, 16, 24, 32, 48 };

struct part { uint8_t *data; size_t size; };
struct object {
    int used, ident;
    unsigned long age;
    struct part segment[2][MAX_SEGMENTS];   /* header (0) and body (1) */
    int last[2];
    size_t held[2];
};

struct pad {
    const char *folder;
    FILE *say;
    /* the data groups being received */
    uint8_t dls[64];
    int dls_size;                            /* -1: none */
    uint8_t mot[16384 + 64];
    size_t mot_size, mot_wanted;
    int mot_open, mot_length;                /* mot_length -1: not said */
    int last_application, last_size, field;
    /* the label */
    uint8_t text[8][16];
    int text_size[8], segment_end, toggle, charset, last_toggle;
    char label[512];
    unsigned long labels, pictures, ages, tags;
    int shown;                               /* 0 after a command that clears the display */
    char last_tags[1024];
    struct object object[MAX_OBJECTS];
    uint32_t seen[MAX_SEEN];
    unsigned seen_count;
};

static void object_free(struct object *o)
{
    for (int k = 0; k < 2; k++)
        for (int i = 0; i < MAX_SEGMENTS; i++) free(o->segment[k][i].data);
    memset(o, 0, sizeof *o);
}

void pad_gap(struct pad *p)
{
    p->dls_size = -1;
    p->mot_open = 0;
    p->mot_length = -1;
    p->last_application = p->last_size = p->field = 0;
    p->segment_end = p->toggle = -1;
    p->charset = 0;
    memset(p->text_size, -1, sizeof p->text_size);
    for (int i = 0; i < MAX_OBJECTS; i++) object_free(&p->object[i]);
}

struct pad *pad_new(const char *folder, FILE *say)
{
    struct pad *p = calloc(1, sizeof *p);
    if (!p) return NULL;
    p->folder = folder;
    p->say = say;
    p->last_toggle = -1;
    pad_gap(p);
    return p;
}

void pad_free(struct pad *p)
{
    if (!p) return;
    pad_gap(p);
    free(p);
}

unsigned long pad_labels(const struct pad *p) { return p->labels; }
unsigned long pad_pictures(const struct pad *p) { return p->pictures; }
unsigned long pad_tags(const struct pad *p) { return p->tags; }

static FILE *in_folder(struct pad *p, const char *name, const char *mode)
{
    char path[1024];
    if (snprintf(path, sizeof path, "%s/%s", p->folder, name) >= (int)sizeof path) return NULL;
    FILE *file = fopen(path, mode);
    if (!file) issue(ERROR, "write-failed", 1);
    return file;
}

/* ---- dynamic label -------------------------------------------------------- */
static void label_done(struct pad *p)
{
    uint8_t raw[8 * 16];
    size_t size = 0;
    for (int i = 0; i <= p->segment_end; i++) {
        if (p->text_size[i] < 0) return;
        memcpy(raw + size, p->text[i], (size_t)p->text_size[i]);
        size += (size_t)p->text_size[i];
    }
    char text[sizeof p->label];
    charset_text(raw, size, p->charset, text, sizeof text);
    p->shown = 1;
    if (p->labels && p->toggle == p->last_toggle && !strcmp(text, p->label)) return;
    strcpy(p->label, text);
    p->last_toggle = p->toggle;
    p->labels++;
    fprintf(p->say, "label: %s\n", text);
    fflush(p->say);
    if (p->folder) {
        FILE *file = in_folder(p, "dls.txt", p->labels == 1 ? "wb" : "ab");
        if (file) { fprintf(file, "%s\n", text); fclose(file); }
    }
}

/* The bytes of `text` before its character number `count` (UTF-8). */
static size_t characters(const char *text, unsigned count)
{
    size_t at = 0;
    while (text[at] && count) {
        at++;
        while ((text[at] & 0xC0) == 0x80) at++;
        count--;
    }
    return at;
}

/* DL Plus: the tags say which part of the label is the title, the artist and so on. */
static void label_tags(struct pad *p, const uint8_t *body, int size, int toggle)
{
    if (!p->labels || !p->shown || toggle != p->last_toggle || size < 1 || body[0] >> 4) return;
    int count = (body[0] & 3) + 1;
    if (size != 1 + 3 * count) { issue(WARNING, "dl-plus-length", 1); return; }
    unsigned length = 0;
    for (const char *c = p->label; *c; c++) length += (*c & 0xC0) != 0x80;
    char all[sizeof p->last_tags];
    size_t used = 0;
    unsigned found = 0;
    all[0] = 0;
    for (int n = 0; n < count; n++) {
        const uint8_t *tag = body + 1 + 3 * n;
        unsigned content = tag[0] & 0x7F, start = tag[1] & 0x7F, more = tag[2] & 0x7F;
        if (!content) continue;                                          /* a dummy tag */
        if (start + more >= length) { issue(WARNING, "dl-plus-range", 1); continue; }
        size_t from = characters(p->label, start), to = characters(p->label, start + more + 1);
        char name[24];
        if (content == 1) strcpy(name, "ITEM.TITLE");
        else if (content == 4) strcpy(name, "ITEM.ARTIST");
        else snprintf(name, sizeof name, "%u", content);
        int wrote = snprintf(all + used, sizeof all - used, "tag: %s = %.*s\n", name, (int)(to - from), p->label + from);
        if (wrote < 0 || (size_t)wrote >= sizeof all - used) break;
        used += (size_t)wrote;
        found++;
    }
    if (!found || !strcmp(all, p->last_tags)) return;                    /* nothing new: sent again */
    strcpy(p->last_tags, all);
    p->tags += found;
    fputs(all, p->say);
    fflush(p->say);
}

static void dynamic_label(struct pad *p)
{
    const uint8_t *buffer = p->dls;
    if (p->dls_size < 2) return;
    int command = buffer[0] & 0x10;
    int size = command ? ((buffer[0] & 0x0F) == 2 ? (buffer[1] & 0x0F) + 1 : 0) : (buffer[0] & 0x0F) + 1;
    if (p->dls_size < size + 4) return;
    p->dls_size = -1;
    if (crc16(buffer, (size_t)size + 2) != (buffer[size + 2] << 8 | buffer[size + 3])) { issue(WARNING, "dls-crc", 1); return; }
    if (command) {
        if ((buffer[0] & 0x0F) == 1) {                        /* clear display */
            p->toggle = -1;
            p->shown = 0;
        } else if ((buffer[0] & 0x0F) == 2) {
            label_tags(p, buffer + 2, size, buffer[1] >> 7);
        }
        return;
    }
    int toggle = buffer[0] >> 7;
    if (toggle != p->toggle) {
        p->toggle = toggle;
        p->segment_end = -1;
        memset(p->text_size, -1, sizeof p->text_size);
    }
    int number = 0;
    if (buffer[0] & 0x40) p->charset = buffer[1] >> 4;
    else number = (buffer[1] >> 4) & 7;
    memcpy(p->text[number], buffer + 2, (size_t)size);
    p->text_size[number] = size;
    if (buffer[0] & 0x20) p->segment_end = number;
    if (p->segment_end >= 0) label_done(p);
}

/* ---- MOT ------------------------------------------------------------------ */
static void save_picture(struct pad *p, const uint8_t *head, size_t head_size, const uint8_t *body, size_t body_size,
                         int ident)
{
    uint64_t core = 0;
    for (int i = 0; i < 7; i++) core = core << 8 | head[i];
    size_t said_body = (size_t)(core >> 28), said_head = (size_t)(core >> 15) & 0x1FFF;
    unsigned content = (unsigned)(core >> 9) & 0x3F, subtype = (unsigned)core & 0x1FF;
    if (said_head != head_size || said_body != body_size) { issue(WARNING, "mot-size", 1); return; }
    uint32_t key = 2166136261u ^ (uint32_t)ident;                         /* an object sent again is not counted again */
    for (size_t i = 0; i < body_size; i++) key = (key ^ body[i]) * 16777619u;
    for (unsigned i = 0; i < p->seen_count && i < MAX_SEEN; i++)
        if (p->seen[i] == key) return;
    p->seen[p->seen_count++ % MAX_SEEN] = key;
    /* ContentName: parameter 0x0C of the header extension, a character set byte and the name */
    char name[128] = "picture";
    for (size_t at = 7; at < head_size;) {
        unsigned indicator = head[at] >> 6, parameter = head[at] & 0x3F;
        size_t size = indicator == 0 ? 0 : indicator == 1 ? 1 : 4;
        at++;
        if (indicator == 3) {
            if (at >= head_size) break;
            size = head[at] & 0x7F;
            if (head[at] & 0x80) {
                if (at + 1 >= head_size) break;
                size = size << 8 | head[++at];
            }
            at++;
        }
        if (at + size > head_size) size = head_size - at;
        if (parameter == 0x0C && size > 1) {
            size_t length = size - 1 < sizeof name - 1 ? size - 1 : sizeof name - 1;
            memcpy(name, head + at + 1, length);
            name[length] = 0;
            break;
        }
        at += size;
    }
    char *dot = strrchr(name, '.');
    if (dot) *dot = 0;
    for (char *c = name; *c; c++)
        if (!((*c >= 'a' && *c <= 'z') || (*c >= 'A' && *c <= 'Z') || (*c >= '0' && *c <= '9') || *c == '-' || *c == '_'))
            *c = '_';
    name[80] = 0;
    static const struct { const char *extension, *magic; size_t size; } IMAGES[4] = {
        { "gif", "GIF8", 4 }, { "jpg", "\xff\xd8\xff", 3 }, { "bmp", "BM", 2 }, { "png", "\x89PNG", 4 } };
    const char *extension = "bin";
    if (content == 2 && subtype < 4) {
        extension = IMAGES[subtype].extension;
        if (body_size < IMAGES[subtype].size || memcmp(body, IMAGES[subtype].magic, IMAGES[subtype].size))
            issue(WARNING, "mot-content", 1);
    }
    char file_name[160];
    p->pictures++;
    snprintf(file_name, sizeof file_name, "slide-%03lu-%s.%s", p->pictures, *name ? name : "picture", extension);
    if (p->folder) {
        FILE *file = in_folder(p, file_name, "wb");
        if (file) {
            if (fwrite(body, 1, body_size, file) != body_size) issue(ERROR, "write-failed", 1);
            fclose(file);
        }
    }
    /* said once the file is whole: whoever reads the line can open it */
    fprintf(p->say, "picture: %s (%zu bytes)\n", file_name, body_size);
    fflush(p->say);
}

static void complete(struct pad *p, struct object *o)
{
    for (int k = 0; k < 2; k++) {
        if (o->last[k] < 0) return;
        for (int i = 0; i <= o->last[k]; i++)
            if (!o->segment[k][i].data) return;
    }
    uint8_t *whole[2];
    size_t size[2] = { 0, 0 };
    for (int k = 0; k < 2; k++) {
        whole[k] = malloc(o->held[k] + 1);
        if (!whole[k]) { free(k ? whole[0] : NULL); return; }
        for (int i = 0; i <= o->last[k]; i++) {
            memcpy(whole[k] + size[k], o->segment[k][i].data, o->segment[k][i].size);
            size[k] += o->segment[k][i].size;
        }
    }
    int ident = o->ident;
    object_free(o);
    if (size[0] < 7) issue(WARNING, "mot-header", 1);
    else save_picture(p, whole[0], size[0], whole[1], size[1], ident);
    free(whole[0]);
    free(whole[1]);
}

static void data_group(struct pad *p, const uint8_t *group, size_t size)
{
    if (size < 4 || !(group[0] & 0x40) || crc16(group, size - 2) != (group[size - 2] << 8 | group[size - 1])) {
        issue(WARNING, "mot-crc", 1);
        return;
    }
    unsigned flags = group[0], kind = group[0] & 0x0F;
    size_t at = 2, end = size - 2;
    int last = 1, number = 0, ident = -1;
    if (flags & 0x80) at += 2;
    if (flags & 0x20) {
        if (at + 2 > end) goto broken;
        last = group[at] & 0x80;
        number = (group[at] & 0x7F) << 8 | group[at + 1];
        at += 2;
    }
    if (flags & 0x10) {
        if (at + 1 > end) goto broken;
        unsigned access = group[at];
        if (access & 0x10) {
            if (at + 3 > end) goto broken;
            ident = group[at + 1] << 8 | group[at + 2];
        }
        at += 1 + (access & 0x0F);
    }
    if (at + 2 > end) goto broken;
    size_t length = (size_t)(group[at] & 0x1F) << 8 | group[at + 1];
    at += 2;
    if ((kind != 3 && kind != 4) || ident < 0 || at + length > end || number >= MAX_SEGMENTS) {
        issue(WARNING, "mot-unsupported", 1);            /* directory mode, scrambling and other forms are not read */
        return;
    }
    struct object *o = NULL, *oldest = &p->object[0];
    for (int i = 0; i < MAX_OBJECTS; i++) {
        if (p->object[i].used && p->object[i].ident == ident) o = &p->object[i];
        if (p->object[i].age < oldest->age) oldest = &p->object[i];
    }
    if (!o) {
        o = oldest;
        object_free(o);
        o->used = 1;
        o->ident = ident;
        o->age = ++p->ages;
        o->last[0] = o->last[1] = -1;
    }
    int k = kind == 4;
    struct part *segment = &o->segment[k][number];
    size_t held = o->held[k] - (segment->data ? segment->size : 0);
    if (held + length > MAX_BODY) { issue(WARNING, "mot-too-large", 1); return; }
    free(segment->data);
    segment->data = malloc(length + 1);
    if (!segment->data) { o->held[k] = held; return; }
    memcpy(segment->data, group + at, length);
    segment->size = length;
    o->held[k] = held + length;
    if (last) o->last[k] = number;
    complete(p, o);
    return;
broken:
    issue(WARNING, "mot-group", 1);
}

/* ---- X-PAD ---------------------------------------------------------------- */
static void sub_field(struct pad *p, int application, const uint8_t *data, int size)
{
    p->last_application = application;
    p->last_size = size;
    if (application == LENGTH_INDICATOR) {
        if (size >= 4 && crc16(data, 2) == (data[2] << 8 | data[3])) p->mot_length = (data[0] & 0x3F) << 8 | data[1];
        else issue(WARNING, "length-indicator-crc", 1);
    } else if (application == DLS_START || (application == DLS_MORE && p->dls_size >= 0)) {
        if (application == DLS_START) p->dls_size = 0;
        int room = (int)sizeof p->dls - p->dls_size, part = size < room ? size : room;
        memcpy(p->dls + p->dls_size, data, (size_t)part);
        p->dls_size += part;
        dynamic_label(p);
    } else if (application == MOT_START || (application == MOT_MORE && p->mot_open)) {
        if (application == MOT_START) {
            if (p->mot_length < 0) { issue(WARNING, "mot-without-length", 1); p->mot_open = 0; return; }
            p->mot_wanted = (size_t)p->mot_length;
            p->mot_length = -1;
            p->mot_size = 0;
            p->mot_open = 1;
        }
        size_t room = sizeof p->mot - p->mot_size, part = (size_t)size < room ? (size_t)size : room;
        memcpy(p->mot + p->mot_size, data, part);
        p->mot_size += part;
        if (p->mot_size >= p->mot_wanted) {
            p->mot_open = 0;
            data_group(p, p->mot, p->mot_wanted);
        }
    }
}

static void continue_last(struct pad *p, const uint8_t *data, int size)
{
    int last = p->last_application;
    if (!size || !last) return;
    int next = last == DLS_START || last == DLS_MORE ? DLS_MORE : last == MOT_START || last == MOT_MORE ? MOT_MORE : 0;
    if (next) sub_field(p, next, data, size);
}

void pad_feed(struct pad *p, const uint8_t *pad, size_t size)
{
    if (size < 2) return;
    unsigned first = pad[size - 2], second = pad[size - 1], indicator = (first >> 4) & 3;
    if (first >> 6 || !indicator) return;
    uint8_t xpad[196];                                /* reversed: the X-PAD is read from its end */
    int length = size - 2 < sizeof xpad ? (int)(size - 2) : (int)sizeof xpad;
    for (int i = 0; i < length; i++) xpad[i] = pad[size - 3 - (size_t)i];
    int with_list = second & 2;
    if (indicator == 1) {
        if (length < 4) issue(WARNING, "xpad-length", 1);
        else if (with_list) sub_field(p, xpad[0] & 0x1F, xpad + 1, 3);
        else continue_last(p, xpad, 4);
    } else if (indicator == 2) {
        if (!with_list) {
            continue_last(p, xpad, p->last_application ? (p->field < length ? p->field : length) : 0);
            return;
        }
        int at = 0, count = 0, application[4], sizes[4];
        while (at < length && count < 4) {
            unsigned byte = xpad[at++];
            if (!(byte & 0x1F)) break;                /* end marker */
            application[count] = (int)(byte & 0x1F);
            sizes[count++] = SIZES[byte >> 5];
        }
        for (int i = 0; i < count; i++) {
            if (at + sizes[i] > length) { issue(WARNING, "xpad-length", 1); return; }
            sub_field(p, application[i], xpad + at, sizes[i]);
            at += sizes[i];
        }
        p->field = at;
    } else {
        issue(WARNING, "xpad-indicator", 1);
    }
}
