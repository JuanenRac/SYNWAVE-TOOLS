/* =============================================================================
 * SYNWAVE - src/native/rx/fic.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * What the receiver needs of the Fast Information Channel (ETSI EN 300 401 clauses 5.2, 6 and 8): the services, their
 * audio components (FIG 0/2) and their labels (FIG 1).
 */
#include "rx.h"

#include <string.h>

static struct service *service_of(struct ensemble *e, uint32_t sid)
{
    int at = 0;
    while (at < e->services && e->service[at].sid < sid) at++;
    if (at < e->services && e->service[at].sid == sid) return &e->service[at];
    if (e->services == MAX_SERVICES) return NULL;
    memmove(&e->service[at + 1], &e->service[at], (size_t)(e->services - at) * sizeof e->service[0]);
    e->services++;
    memset(&e->service[at], 0, sizeof e->service[0]);
    e->service[at].sid = sid;
    return &e->service[at];
}

static void components(struct ensemble *e, const uint8_t *body, size_t size, unsigned sid_size)
{
    size_t at = 0;
    while (at + sid_size + 1 <= size) {
        uint32_t sid = 0;
        for (unsigned i = 0; i < sid_size; i++) sid = sid << 8 | body[at + i];
        unsigned count = body[at + sid_size] & 0x0F;
        at += sid_size + 1;
        if (at + 2 * count > size) return;
        struct service *s = service_of(e, sid);
        if (s) s->components = 0;
        for (unsigned i = 0; i < count; i++, at += 2) {
            if (body[at] >> 6 != 0 || !s || s->components == MAX_COMPONENTS) continue;  /* stream mode audio only */
            struct component *c = &s->part[s->components++];
            c->type = body[at] & 0x3F;
            c->sub_channel = body[at + 1] >> 2;
            c->primary = (body[at + 1] >> 1) & 1;
        }
    }
}

/* The short label: the characters of the first 16 that the flags pick. */
static void short_of(const char *label, unsigned flags, char *out, size_t room)
{
    size_t at = 0;
    for (int i = 0; i < 16 && *label; i++) {
        size_t length = 1;
        while (((unsigned char)label[length] & 0xC0) == 0x80) length++;
        if (flags & (0x8000u >> i) && at + length + 1 <= room) { memcpy(out + at, label, length); at += length; }
        label += length;
    }
    while (at && out[at - 1] == ' ') at--;
    out[at] = 0;
}

static void label(struct ensemble *e, unsigned extension, int charset, const uint8_t *body, size_t size)
{
    size_t head = extension == 0 || extension == 1 ? 2 : extension == 5 ? 4 : 0;
    if (!head || size != head + 18) return;
    unsigned flags = (unsigned)body[head + 16] << 8 | body[head + 17];
    if (extension == 0) {
        charset_text(body + head, 16, charset, e->label, sizeof e->label);
        return;
    }
    uint32_t sid = 0;
    for (size_t i = 0; i < head; i++) sid = sid << 8 | body[i];
    struct service *s = service_of(e, sid);
    if (!s) return;
    charset_text(body + head, 16, charset, s->label, sizeof s->label);
    short_of(s->label, flags, s->short_label, sizeof s->short_label);
}

void fic_feed(struct ensemble *e, const uint8_t *fic, size_t size)
{
    for (size_t start = 0; start + 32 <= size; start += 32) {
        const uint8_t *fib = fic + start;
        if (crc16(fib, 30) != (fib[30] << 8 | fib[31])) { issue(ERROR, "fib-crc", 1); continue; }
        size_t at = 0;
        while (at < 30 && fib[at] != 0xFF) {
            unsigned kind = fib[at] >> 5, length = fib[at] & 0x1F;
            if (!length || at + 1 + length > 30) { issue(ERROR, "fig-length", 1); break; }
            const uint8_t *data = fib + at + 1;
            at += 1 + length;
            if (kind == 0) {
                unsigned extension = data[0] & 0x1F;
                if (data[0] & 0x40) continue;                       /* another ensemble */
                if (extension == 0 && length >= 5) e->eid = data[1] << 8 | data[2];
                else if (extension == 2 && !(data[0] & 0x80))       /* not the next configuration */
                    components(e, data + 1, length - 1, data[0] & 0x20 ? 4 : 2);
            } else if (kind == 1 && !(data[0] & 0x08)) {
                label(e, data[0] & 0x07, data[0] >> 4, data + 1, length - 1);
            }
        }
    }
}
