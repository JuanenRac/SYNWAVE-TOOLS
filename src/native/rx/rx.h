/* =============================================================================
 * SYNWAVE - src/native/rx/rx.h
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * The native receiver: what its parts share. Data streams only, no radio.
 */
#ifndef SYNWAVE_RX_H
#define SYNWAVE_RX_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

/* ---- problems found, counted by kind ------------------------------------- */
enum severity { INFO, WARNING, ERROR };
void issue(enum severity severity, const char *code, unsigned long count);
unsigned long issue_total(enum severity severity);
void issues_print(FILE *out, int json);

/* ---- check sums ----------------------------------------------------------- */
uint16_t crc16(const uint8_t *data, size_t size);   /* CRC-16/CCITT of DAB, inverted */

/* ---- PFT and the network --------------------------------------------------- */
#define PFT_PACKET_BYTES (1u << 16)

/* Restores the `lost` bytes at `erasures` (zeros there) of a chunk of k data and 48 parity bytes. 1 when it could. */
int rs_repair(uint8_t *chunk, unsigned k, const unsigned *erasures, unsigned lost);

struct pft;
/* Takes an AF packet; returns -1 to go on, or the exit code to stop with. */
typedef int (*pft_deliver)(const uint8_t *packet, size_t size);
struct pft *pft_new(pft_deliver deliver);
int pft_fragment(struct pft *pft, const uint8_t *data, size_t size);   /* as pft_deliver */
int pft_flush(struct pft *pft);                                        /* the packets still waiting, at the end */
void pft_free(struct pft *pft);

int udp_open(const char *spec, double silence_seconds);
long udp_receive(int socket_number, uint8_t *data, size_t room);
void udp_close(int socket_number);

/* ---- ensemble information (FIC) ------------------------------------------- */
#define MAX_SERVICES 64
#define MAX_COMPONENTS 8

struct component { uint8_t sub_channel, type, primary; };
struct service {
    uint32_t sid;
    char label[64], short_label[64];
    int components;
    struct component part[MAX_COMPONENTS];
};
struct ensemble {
    char label[64];
    int eid;                 /* -1 until FIG 0/0 */
    int services;
    struct service service[MAX_SERVICES];   /* in the order of their identifiers */
};
void fic_feed(struct ensemble *ensemble, const uint8_t *fic, size_t size);

/* ---- text ----------------------------------------------------------------- */
/* The text of a label field as UTF-8 without padding and without control characters; `out` holds `room` bytes. */
void charset_text(const uint8_t *raw, size_t size, int charset, char *out, size_t room);

/* ---- programme associated data ------------------------------------------- */
struct pad;
struct pad *pad_new(const char *folder, FILE *say);  /* folder: where pictures and dls.txt go, or NULL */
void pad_feed(struct pad *pad, const uint8_t *field, size_t size);
void pad_gap(struct pad *pad);
unsigned long pad_labels(const struct pad *pad);
unsigned long pad_pictures(const struct pad *pad);
unsigned long pad_tags(const struct pad *pad);       /* DL Plus tags received */
void pad_free(struct pad *pad);

/* ---- sound out ------------------------------------------------------------ */
struct sound;
struct sound *sound_new(const char *wav, const char *pcm, double meter_seconds, int realtime, FILE *say);
/* `samples` 16 bit values, channels interleaved. Returns 0, or -1 when the output can no longer be written. */
int sound_write(struct sound *sound, const int16_t *samples, size_t count, unsigned rate, unsigned channels);
int sound_silence(struct sound *sound, double seconds);
double sound_seconds(const struct sound *sound);
unsigned sound_channels(const struct sound *sound);
void sound_levels(const struct sound *sound, double peak[2], double rms[2]);
int sound_close(struct sound *sound);

/* ---- the two codecs ------------------------------------------------------- */
struct layer2;
struct layer2 *layer2_new(unsigned bitrate_kbps, struct sound *sound, struct pad *pad);
void layer2_feed(struct layer2 *decoder, const uint8_t *data, size_t size);
void layer2_finish(struct layer2 *decoder);
void layer2_free(struct layer2 *decoder);
int layer2_looks_like(const uint8_t *data, size_t size, unsigned bitrate_kbps);

struct dabplus;
struct dabplus *dabplus_new(unsigned bitrate_kbps, struct sound *sound, struct pad *pad);
void dabplus_feed(struct dabplus *decoder, const uint8_t *data, size_t size);
void dabplus_finish(struct dabplus *decoder);
void dabplus_free(struct dabplus *decoder);

#endif
