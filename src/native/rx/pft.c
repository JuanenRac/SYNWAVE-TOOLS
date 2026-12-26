/* =============================================================================
 * SYNWAVE - src/native/rx/pft.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * PFT fragments (ETSI TS 102 821) put together into AF packets. With Reed-Solomon, fragments that are lost are restored.
 * As many packets as WINDOW wait for their missing fragments; a later packet that is complete delivers, in order, every
 * older one first.
 */
#include "rx.h"

#include <stdlib.h>
#include <string.h>

#define WINDOW 16
#define FRAGMENTS 256
#define PARITY 48
#define MAX_CHUNKS 512
#define MIN_SHARED_K 104          /* a smaller k would let a packet of a few fragments ask for a great many chunks */

struct packet {
    int used, fec, k, z;
    unsigned pseq, count, got;
    unsigned long order;          /* of the first fragment to arrive */
    uint8_t *part[FRAGMENTS];
    size_t length[FRAGMENTS];
};

struct pft {
    pft_deliver deliver;
    struct packet packet[WINDOW];
    unsigned long arrivals;
    unsigned done[4 * WINDOW], next_done;
};

struct pft *pft_new(pft_deliver deliver)
{
    struct pft *p = calloc(1, sizeof *p);
    if (!p) return NULL;
    p->deliver = deliver;
    for (unsigned i = 0; i < 4 * WINDOW; i++) p->done[i] = 0x10000;      /* no sequence number */
    return p;
}

static void release(struct packet *q)
{
    for (int i = 0; i < FRAGMENTS; i++) free(q->part[i]);
    memset(q, 0, sizeof *q);
}

/* The AF packet of the fragments that arrived, into `out`; 0 when it cannot be built. */
static size_t assemble(struct packet *q, uint8_t *out, size_t room, int *restored)
{
    size_t length = 0, size = 0;
    if (!q->fec) {
        if (q->got < q->count) return 0;
        for (unsigned i = 0; i < q->count; i++) {
            if (length + q->length[i] > room) return 0;
            memcpy(out + length, q->part[i], q->length[i]);
            length += q->length[i];
        }
        return length;
    }
    for (unsigned i = 0; i < q->count; i++)
        if (q->part[i]) {
            if (size && q->length[i] != size) return 0;
            size = q->length[i];
        }
    size_t k = (size_t)q->k, word = k + PARITY, chunks = q->count * size / word;
    length = chunks * k;
    if (!chunks || chunks > MAX_CHUNKS || (chunks > 1 && k < MIN_SHARED_K) || length < (size_t)q->z + 12
        || length - (size_t)q->z > room || length > room + 255)
        return 0;
    for (size_t number = 0; number < chunks; number++) {
        uint8_t chunk[255] = { 0 };
        unsigned erasures[255], lost = 0;
        for (size_t i = 0; i < word; i++) {
            size_t at = number * word + i;
            const uint8_t *part = q->part[at % q->count];
            if (part) chunk[i] = part[at / q->count];
            else erasures[lost++] = (unsigned)i;
        }
        /* with every byte of the data there the parity is not needed: the AF packet has its own check */
        if (lost && !rs_repair(chunk, (unsigned)k, erasures, lost)) return 0;
        if (lost) *restored = 1;
        size_t at = number * k, part_size = at + k <= room ? k : at < room ? room - at : 0;
        memcpy(out + at, chunk, part_size);
    }
    return length - (size_t)q->z;
}

static int close_packet(struct pft *p, struct packet *q)
{
    static uint8_t out[PFT_PACKET_BYTES];
    int restored = 0;
    p->done[p->next_done++ % (4 * WINDOW)] = q->pseq;
    size_t length = assemble(q, out, sizeof out, &restored);
    release(q);
    if (!length) {
        issue(ERROR, "pft-unrecoverable", 1);
        return -1;
    }
    if (restored) issue(WARNING, "pft-repaired", 1);
    return p->deliver(out, length);
}

static struct packet *oldest(struct pft *p)
{
    struct packet *found = NULL;
    for (int i = 0; i < WINDOW; i++)
        if (p->packet[i].used && (!found || p->packet[i].order < found->order)) found = &p->packet[i];
    return found;
}

int pft_flush(struct pft *p)
{
    int code = -1;
    struct packet *q;
    while ((q = oldest(p)) != NULL) {
        int now = close_packet(p, q);
        if (code < 0) code = now;
    }
    return code;
}

int pft_fragment(struct pft *p, const uint8_t *data, size_t size)
{
    if (size < 14) { issue(ERROR, "pft-fragment", 1); return -1; }
    unsigned flags = (unsigned)data[10] << 8 | data[11], pseq = (unsigned)data[2] << 8 | data[3];
    size_t index = (size_t)data[4] << 16 | (size_t)data[5] << 8 | data[6];
    size_t count = (size_t)data[7] << 16 | (size_t)data[8] << 8 | data[9];
    size_t header = 14 + (flags & 0x8000 ? 2 : 0) + (flags & 0x4000 ? 4 : 0), length = flags & 0x3FFF;
    if (size != header + length || !length || crc16(data, header - 2) != (data[header - 2] << 8 | data[header - 1])) {
        issue(ERROR, "pft-fragment", 1);
        return -1;
    }
    if (index >= count || count > FRAGMENTS) { issue(ERROR, "pft-unsupported", 1); return -1; }
    int fec = (flags & 0x8000) != 0, k = fec ? data[12] : 0, z = fec ? data[13] : 0;
    if (fec && (k < 1 || k > 207)) { issue(ERROR, "pft-fragment", 1); return -1; }
    for (unsigned i = 0; i < 4 * WINDOW; i++)
        if (p->done[i] == pseq) return -1;                     /* more fragments than were needed */
    struct packet *q = NULL, *spare = NULL;
    for (int i = 0; i < WINDOW; i++) {
        if (p->packet[i].used && p->packet[i].pseq == pseq) q = &p->packet[i];
        if (!p->packet[i].used && !spare) spare = &p->packet[i];
    }
    int code = -1;
    if (!q) {
        if (!spare) {
            spare = oldest(p);
            code = close_packet(p, spare);
        }
        q = spare;
        q->used = 1;
        q->pseq = pseq;
        q->count = (unsigned)count;
        q->fec = fec;
        q->k = k;
        q->z = z;
        q->order = ++p->arrivals;
    }
    if (q->count != count || q->fec != fec || q->k != k || q->z != z) { issue(ERROR, "pft-inconsistent", 1); return code; }
    if (q->part[index]) return code;
    q->part[index] = malloc(length);
    if (!q->part[index]) { issue(ERROR, "out-of-memory", 1); return 2; }
    memcpy(q->part[index], data + header, length);
    q->length[index] = length;
    if (++q->got < q->count) return code;
    for (;;) {                                               /* this one is complete: the older ones go first */
        struct packet *first = oldest(p);
        int last = first == q, now = close_packet(p, first);
        if (code < 0) code = now;
        if (last) return code;
    }
}

void pft_free(struct pft *p)
{
    if (!p) return;
    for (int i = 0; i < WINDOW; i++) release(&p->packet[i]);
    free(p);
}
