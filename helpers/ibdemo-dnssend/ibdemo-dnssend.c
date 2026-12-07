/*
 * ibdemo-dnssend: send-only DNS queries with an asset's IPv4 as the source address, for the
 * Infoblox NIOS-XaaS demo ("spoof" DNS source mode) in an authorized lab.
 *
 * The demo runtime is a non-root container process with no effective capabilities. This helper is
 * the only component that carries a capability (file capability cap_net_raw+ep) and it is
 * deliberately narrow:
 *   - it opens one raw IPv4 socket, then drops ALL capabilities and sets no_new_privs before it
 *     reads any input;
 *   - it builds the packet itself from (source IP, query type, query name): callers cannot supply
 *     raw bytes, ports or protocols;
 *   - destination port is always UDP 53; server and source must be private IPv4
 *     (10/8, 172.16/12, 192.168/16, 100.64/10);
 *   - a hard ceiling of MAX_PPS packets per second (the Python caller enforces lower limits).
 *
 * Usage:  ibdemo-dnssend --server <IPv4> [--print]
 * stdin:  one request per line: "<source-IPv4> <QTYPE> <qname>"
 * stdout: "READY" once the socket is open and privileges are dropped, then per request
 *         "OK" or "ERR <reason>". With --print, "OK <hex packet>" and no socket is opened.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <linux/capability.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define MAX_PPS 1000
#define MAX_PKT 512

static const struct { const char *name; uint16_t code; } QTYPES[] = {
    {"A", 1}, {"NS", 2}, {"CNAME", 5}, {"SOA", 6}, {"PTR", 12}, {"MX", 15},
    {"TXT", 16}, {"AAAA", 28}, {"SRV", 33}, {"CAA", 257},
};

static uint64_t rng_state;

static uint32_t rnd(void) {            /* xorshift64*, seeded from getrandom() */
    rng_state ^= rng_state >> 12; rng_state ^= rng_state << 25; rng_state ^= rng_state >> 27;
    return (uint32_t)((rng_state * 0x2545F4914F6CDD1DULL) >> 32);
}

static int is_private_v4(struct in_addr a) {
    uint32_t h = ntohl(a.s_addr);
    return (h >> 24) == 10 || (h >> 20) == ((172u << 4) | 1) || (h >> 16) == ((192u << 8) | 168)
        || (h >> 22) == ((100u << 2) | 1);          /* 100.64.0.0/10 */
}

static int qtype_code(const char *s) {
    for (size_t i = 0; i < sizeof(QTYPES) / sizeof(QTYPES[0]); i++)
        if (strcmp(s, QTYPES[i].name) == 0) return QTYPES[i].code;
    return -1;
}

/* RFC 1035 name encoding with strict validation. Returns encoded length or -1. */
static int encode_name(const char *name, uint8_t *out, size_t cap) {
    size_t n = strlen(name), pos = 0;
    if (n && name[n - 1] == '.') n--;
    if (n == 0 || n > 253) return -1;
    size_t start = 0;
    while (start <= n) {
        size_t end = start;
        while (end < n && name[end] != '.') end++;
        size_t len = end - start;
        if (len == 0 || len > 63 || pos + len + 2 > cap) return -1;
        out[pos++] = (uint8_t)len;
        for (size_t i = start; i < end; i++) {
            unsigned char c = (unsigned char)name[i];
            if (!(isalnum(c) || c == '-' || c == '_')) return -1;
            out[pos++] = c;
        }
        start = end + 1;
        if (end == n) break;
    }
    out[pos++] = 0;
    return (int)pos;
}

static uint16_t csum(const void *data, size_t len, uint32_t sum) {
    const uint8_t *p = data;
    for (; len > 1; len -= 2, p += 2) sum += (uint32_t)(p[0] << 8 | p[1]);
    if (len) sum += (uint32_t)(p[0] << 8);
    while (sum >> 16) sum = (sum & 0xffff) + (sum >> 16);
    return (uint16_t)~sum;
}

static void put16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)v; }

/* IPv4 + UDP + DNS query. Returns packet length or -1. */
static int build(uint8_t *pkt, struct in_addr src, struct in_addr dst, int qtype, const char *qname) {
    uint8_t *ip = pkt, *udp = pkt + 20, *dns = pkt + 28;
    memset(pkt, 0, 28 + 12);
    int nlen = encode_name(qname, dns + 12, MAX_PKT - 28 - 12 - 4);
    if (nlen < 0) return -1;
    size_t dlen = 12 + (size_t)nlen + 4, ulen = 8 + dlen, tlen = 20 + ulen;
    put16(dns, (uint16_t)rnd()); put16(dns + 2, 0x0100); put16(dns + 4, 1);   /* id, RD, QDCOUNT=1 */
    put16(dns + 12 + nlen, (uint16_t)qtype); put16(dns + 14 + nlen, 1);        /* QTYPE, QCLASS=IN */
    put16(udp, (uint16_t)(1024 + rnd() % 64512)); put16(udp + 2, 53); put16(udp + 4, (uint16_t)ulen);
    uint8_t pseudo[12];
    memcpy(pseudo, &src, 4); memcpy(pseudo + 4, &dst, 4); pseudo[8] = 0; pseudo[9] = 17; put16(pseudo + 10, (uint16_t)ulen);
    uint32_t s = 0;
    for (int i = 0; i < 12; i += 2) s += (uint32_t)(pseudo[i] << 8 | pseudo[i + 1]);
    uint16_t uc = csum(udp, ulen, s);
    put16(udp + 6, uc ? uc : 0xffff);
    ip[0] = 0x45; put16(ip + 2, (uint16_t)tlen); put16(ip + 4, (uint16_t)rnd()); ip[8] = 64; ip[9] = 17;
    memcpy(ip + 12, &src, 4); memcpy(ip + 16, &dst, 4);
    put16(ip + 10, csum(ip, 20, 0));
    return (int)tlen;
}

static int drop_all_caps(void) {
    struct __user_cap_header_struct hdr = { _LINUX_CAPABILITY_VERSION_3, 0 };
    struct __user_cap_data_struct data[2];
    memset(data, 0, sizeof(data));
    if (syscall(SYS_capset, &hdr, data) != 0) return -1;
    return prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0);
}

static void say(const char *fmt, const char *arg) { printf(fmt, arg); putchar('\n'); fflush(stdout); }

int main(int argc, char **argv) {
    const char *server = NULL;
    int print_only = 0;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--server") == 0 && i + 1 < argc) server = argv[++i];
        else if (strcmp(argv[i], "--print") == 0) print_only = 1;
        else { fprintf(stderr, "usage: %s --server <private IPv4> [--print]\n", argv[0]); return 2; }
    }
    struct in_addr dst;
    if (!server || inet_pton(AF_INET, server, &dst) != 1 || !is_private_v4(dst)) {
        say("ERR server must be a private IPv4 address (10/8, 172.16/12, 192.168/16, 100.64/10)%s", "");
        return 2;
    }
    if (getrandom(&rng_state, sizeof(rng_state), 0) != sizeof(rng_state) || !rng_state) rng_state = (uint64_t)time(NULL) | 1;

    int sock = -1;
    if (!print_only) {
        sock = socket(AF_INET, SOCK_RAW, IPPROTO_RAW);       /* IPPROTO_RAW implies IP_HDRINCL */
        if (sock < 0) { say("ERR raw socket: %s (the helper needs file capability cap_net_raw+ep)", strerror(errno)); return 3; }
    }
    if (drop_all_caps() != 0) { say("ERR could not drop capabilities: %s", strerror(errno)); return 3; }
    say("READY%s", "");

    struct sockaddr_in to = { .sin_family = AF_INET, .sin_addr = dst };
    char line[600];
    struct timespec win = {0, 0};
    int sent_in_window = 0;
    while (fgets(line, sizeof(line), stdin)) {
        char srcs[32], qt[16], qname[300];
        line[strcspn(line, "\r\n")] = 0;
        if (sscanf(line, "%31s %15s %299s", srcs, qt, qname) != 3) { say("ERR expected: <source-IPv4> <QTYPE> <qname>%s", ""); continue; }
        struct in_addr src;
        if (inet_pton(AF_INET, srcs, &src) != 1 || !is_private_v4(src)) { say("ERR source %s is not a private IPv4 address", srcs); continue; }
        int code = qtype_code(qt);
        if (code < 0) { say("ERR unsupported query type %s", qt); continue; }
        uint8_t pkt[MAX_PKT];
        int len = build(pkt, src, dst, code, qname);
        if (len < 0) { say("ERR invalid query name%s", ""); continue; }
        if (print_only) {
            char hexs[2 * MAX_PKT + 1];
            for (int i = 0; i < len; i++) sprintf(hexs + 2 * i, "%02x", pkt[i]);
            say("OK %s", hexs);
            continue;
        }
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        if (now.tv_sec != win.tv_sec) { win = now; sent_in_window = 0; }
        if (++sent_in_window > MAX_PPS) { say("ERR rate limit (%s packets/s) exceeded", "1000"); continue; }
        if (sendto(sock, pkt, (size_t)len, 0, (struct sockaddr *)&to, sizeof(to)) != len) { say("ERR send: %s", strerror(errno)); continue; }
        say("OK%s", "");
    }
    return 0;
}
