/* =============================================================================
 * SYNWAVE - src/native/rx/common.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * Check sums, the count of problems and the character sets of the labels.
 */
#include "rx.h"

#include <string.h>

/* ---- problems ------------------------------------------------------------- */
#define MAX_ISSUES 48
static struct { const char *code; enum severity severity; unsigned long count; } found[MAX_ISSUES];
static int kinds;
static const char *const NAMES[] = { "info", "warning", "error" };

void issue(enum severity severity, const char *code, unsigned long count)
{
    for (int i = 0; i < kinds; i++)
        if (!strcmp(found[i].code, code)) { found[i].count += count; return; }
    if (kinds < MAX_ISSUES) {
        found[kinds].code = code;
        found[kinds].severity = severity;
        found[kinds++].count = count;
    }
}

unsigned long issue_total(enum severity severity)
{
    unsigned long total = 0;
    for (int i = 0; i < kinds; i++)
        if (found[i].severity == severity) total++;
    return total;
}

void issues_print(FILE *out, int json)
{
    for (int i = 0; i < kinds; i++) {
        if (json)
            fprintf(out, "%s{\"severity\": \"%s\", \"code\": \"%s\", \"count\": %lu}", i ? ", " : "",
                    NAMES[found[i].severity], found[i].code, found[i].count);
        else
            fprintf(out, "%s %s x%lu\n", found[i].severity == ERROR ? "ERROR" : found[i].severity == WARNING ? "WARNING" : "INFO",
                    found[i].code, found[i].count);
    }
}

/* ---- check sums ----------------------------------------------------------- */
static uint16_t table[256];

uint16_t crc16(const uint8_t *data, size_t size)
{
    if (!table[1])
        for (unsigned byte = 0; byte < 256; byte++) {
            unsigned value = byte << 8;
            for (int bit = 0; bit < 8; bit++)
                value = value & 0x8000 ? (value << 1) ^ 0x1021 : value << 1;
            table[byte] = (uint16_t)value;
        }
    uint16_t crc = 0xFFFF;
    while (size--)
        crc = (uint16_t)((crc << 8) ^ table[(crc >> 8) ^ *data++]);
    return (uint16_t)~crc;
}

/* ---- character sets ------------------------------------------------------- */
/* Complete EBU Latin based repertoire (ETSI TS 101 756), one row of sixteen codes each; a zero byte only pads. */
static const char *const EBU_ROWS[16] = {
    "\x01ĘĮŲĂĖĎȘȚĊ\n\x0bĠĹŻŃ", "ąęįųăėďșțċŇĚġĺż\xc2\xad", " !\"#ł%&'()*+,-./", "0123456789:;<=>?",
    "@ABCDEFGHIJKLMNO", "PQRSTUVWXYZ[Ů]Ł_", "Ąabcdefghijklmno", "pqrstuvwxyz«ů»ĽĦ",
    "áàéèíìóòúùÑÇŞß¡Ÿ", "âäêëîïôöûüñçşğıÿ", "ĶŅ©ĢĞěňőŐ€£$ĀĒĪŪ", "ķņĻģļİńűŰ¿ľ°āēīū",
    "ÁÀÉÈÍÌÓÒÚÙŘČŠŽÐĿ", "ÂÄÊËÎÏÔÖÛÜřčšžđŀ", "ÃÅÆŒŷÝÕØÞŊŔĆŚŹŤð", "ãåæœŵýõøþŋŕćśźťħ",
};

static size_t utf8_length(unsigned char lead)
{
    return lead < 0x80 ? 1 : (lead & 0xE0) == 0xC0 ? 2 : (lead & 0xF0) == 0xE0 ? 3 : (lead & 0xF8) == 0xF0 ? 4 : 1;
}

static size_t encode(uint32_t point, char *out)
{
    if (point < 0x80) { out[0] = (char)point; return 1; }
    if (point < 0x800) { out[0] = (char)(0xC0 | point >> 6); out[1] = (char)(0x80 | (point & 0x3F)); return 2; }
    if (point < 0x10000) {
        out[0] = (char)(0xE0 | point >> 12);
        out[1] = (char)(0x80 | (point >> 6 & 0x3F));
        out[2] = (char)(0x80 | (point & 0x3F));
        return 3;
    }
    out[0] = (char)(0xF0 | point >> 18);
    out[1] = (char)(0x80 | (point >> 12 & 0x3F));
    out[2] = (char)(0x80 | (point >> 6 & 0x3F));
    out[3] = (char)(0x80 | (point & 0x3F));
    return 4;
}

/* Appends one character, with control characters as spaces: the text goes to a terminal. */
static void append(char *out, size_t room, size_t *at, const char *bytes, size_t size)
{
    if (*at + size + 1 > room) return;
    if (size == 1 && ((unsigned char)bytes[0] < 0x20 || bytes[0] == 0x7F)) out[(*at)++] = ' ';
    else { memcpy(out + *at, bytes, size); *at += size; }
}

void charset_text(const uint8_t *raw, size_t size, int charset, char *out, size_t room)
{
    size_t at = 0;
    char one[4];
    if (charset == 6) {
        for (size_t i = 0; i + 1 < size; i += 2) {
            uint32_t point = (uint32_t)raw[i] << 8 | raw[i + 1];
            if (point >= 0xD800 && point <= 0xDFFF) point = 0xFFFD;
            if (point) append(out, room, &at, one, encode(point, one));
        }
    } else {
        for (size_t i = 0; i < size;) {
            unsigned char byte = raw[i];
            if (!byte) { i++; continue; }
            if (charset == 0) {
                const char *row = EBU_ROWS[byte >> 4];
                for (int n = byte & 15; n; n--) row += utf8_length((unsigned char)*row);
                append(out, room, &at, row, utf8_length((unsigned char)*row));
                i++;
            } else if (charset == 15) {
                size_t length = utf8_length(byte), good = byte < 0x80 || length > 1;
                for (size_t n = 1; good && n < length; n++)
                    good = i + n < size && (raw[i + n] & 0xC0) == 0x80;
                if (good) { append(out, room, &at, (const char *)raw + i, length); i += length; }
                else { append(out, room, &at, one, encode(0xFFFD, one)); i++; }
            } else {
                append(out, room, &at, one, encode(0xFFFD, one));
                i++;
            }
        }
    }
    while (at && out[at - 1] == ' ') at--;
    out[at] = 0;
}
