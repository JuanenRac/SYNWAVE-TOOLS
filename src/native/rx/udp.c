/* =============================================================================
 * SYNWAVE - src/native/rx/udp.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * EDI datagrams from the network (udp://[HOST]:PORT). Without a host only this computer is listened on; a multicast
 * address is joined. POSIX sockets: on Windows the input is refused.
 */
#define _DEFAULT_SOURCE
#include "rx.h"

#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
int udp_open(const char *spec, double seconds) { (void)spec; (void)seconds; return -1; }
long udp_receive(int socket_number, uint8_t *data, size_t room) { (void)socket_number; (void)data; (void)room; return -1; }
void udp_close(int socket_number) { (void)socket_number; }
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

/* The socket of "[HOST]:PORT" (a numeric IPv4 address), which gives up after `seconds` of silence (0: never). -1 when it
 * cannot be opened. */
int udp_open(const char *spec, double seconds)
{
    char host[64] = "127.0.0.1";
    const char *colon = strrchr(spec, ':');
    if (!colon || (size_t)(colon - spec) >= sizeof host) return -1;
    if (colon != spec) {
        memcpy(host, spec, (size_t)(colon - spec));
        host[colon - spec] = 0;
    }
    char *end;
    long port = strtol(colon + 1, &end, 10);
    if (end == colon + 1 || *end || port < 0 || port > 65535) return -1;
    struct sockaddr_in address;
    memset(&address, 0, sizeof address);
    address.sin_family = AF_INET;
    address.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host, &address.sin_addr) != 1) return -1;
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    if (s < 0) return -1;
    int on = 1, room = 1 << 22;
    setsockopt(s, SOL_SOCKET, SO_RCVBUF, &room, sizeof room);
    int multicast = (ntohl(address.sin_addr.s_addr) >> 28) == 0xE;
    if (multicast) setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &on, sizeof on);
    if (bind(s, (struct sockaddr *)&address, sizeof address)) { close(s); return -1; }
    if (multicast) {
        struct ip_mreq group;
        group.imr_multiaddr = address.sin_addr;
        group.imr_interface.s_addr = htonl(INADDR_ANY);
        if (setsockopt(s, IPPROTO_IP, IP_ADD_MEMBERSHIP, &group, sizeof group)) { close(s); return -1; }
    }
    if (seconds > 0) {
        struct timeval wait = { (time_t)seconds, (suseconds_t)((seconds - (double)(time_t)seconds) * 1e6) };
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &wait, sizeof wait);
    }
    return s;
}

/* One datagram; 0 or less when nothing came in time. */
long udp_receive(int socket_number, uint8_t *data, size_t room)
{
    return (long)recv(socket_number, data, room, 0);
}

void udp_close(int socket_number) { close(socket_number); }
#endif
