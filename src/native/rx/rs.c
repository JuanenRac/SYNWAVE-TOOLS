/* =============================================================================
 * SYNWAVE - src/native/rx/rs.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * The Reed-Solomon code RS(255,207) of the PFT layer (ETSI TS 102 821 clause 7.3): GF(2^8) with x^8+x^4+x^3+x^2+1,
 * generator roots alpha^1 to alpha^48. Only erasures (bytes lost at known places) are restored, as many as 48 a chunk.
 */
#include "rx.h"

#include <string.h>

#define PARITY 48
#define WORD 255
#define DATA (WORD - PARITY)

static uint8_t power[510], logarithm[256], times[PARITY][256];
static int ready;

static void tables(void)
{
    unsigned value = 1;
    for (int i = 0; i < 255; i++) {
        power[i] = power[i + 255] = (uint8_t)value;
        logarithm[value] = (uint8_t)i;
        value <<= 1;
        if (value & 0x100) value ^= 0x11D;
    }
    for (int j = 0; j < PARITY; j++)
        for (int v = 1; v < 256; v++) times[j][v] = power[logarithm[v] + j + 1];
    ready = 1;
}

static uint8_t multiply(uint8_t a, uint8_t b)
{
    return a && b ? power[logarithm[a] + logarithm[b]] : 0;
}

/* The syndromes of a whole code word; 1 when any of them is not zero. */
static int syndromes(const uint8_t *word, uint8_t *out)
{
    int any = 0;
    for (int j = 0; j < PARITY; j++) {
        uint8_t total = 0;
        for (int i = 0; i < WORD; i++) total = times[j][total] ^ word[i];
        out[j] = total;
        any |= total;
    }
    return any != 0;
}

int rs_repair(uint8_t *chunk, unsigned k, const unsigned *erasures, unsigned lost)
{
    if (!k || k > DATA || lost > PARITY) return 0;
    if (!ready) tables();
    /* the full word of a shortened chunk: the data, the zeros that are not sent, the parity */
    uint8_t word[WORD] = { 0 }, s[PARITY];
    memcpy(word, chunk, k);
    memcpy(word + DATA, chunk + k, PARITY);
    if (syndromes(word, s)) {
        if (!lost) return 0;
        unsigned place[PARITY];
        uint8_t locator[PARITY], powers[PARITY], row[PARITY][PARITY + 1];
        for (unsigned i = 0; i < lost; i++) {
            if (erasures[i] >= k + PARITY) return 0;
            place[i] = erasures[i] < k ? erasures[i] : erasures[i] + DATA - k;
            powers[i] = locator[i] = power[WORD - 1 - place[i]];
        }
        /* sum(e_i * X_i^j) = S_j for j = 1..lost, solved by Gauss-Jordan elimination */
        for (unsigned j = 0; j < lost; j++) {
            memcpy(row[j], powers, lost);
            row[j][lost] = s[j];
            for (unsigned i = 0; i < lost; i++) powers[i] = multiply(powers[i], locator[i]);
        }
        for (unsigned column = 0; column < lost; column++) {
            unsigned pivot = column;
            while (pivot < lost && !row[pivot][column]) pivot++;
            if (pivot == lost) return 0;
            for (unsigned n = 0; n <= lost; n++) {
                uint8_t t = row[column][n];
                row[column][n] = row[pivot][n];
                row[pivot][n] = t;
            }
            uint8_t inverse = power[255 - logarithm[row[column][column]]];
            for (unsigned n = 0; n <= lost; n++) row[column][n] = multiply(row[column][n], inverse);
            for (unsigned r = 0; r < lost; r++) {
                uint8_t factor = row[r][column];
                if (r == column || !factor) continue;
                for (unsigned n = 0; n <= lost; n++) row[r][n] ^= multiply(factor, row[column][n]);
            }
        }
        for (unsigned i = 0; i < lost; i++) word[place[i]] ^= row[i][lost];
        if (syndromes(word, s)) return 0;
    }
    memcpy(chunk, word, k);
    memcpy(chunk + k, word + DATA, PARITY);
    return 1;
}
