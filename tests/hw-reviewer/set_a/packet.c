#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MAX_PAYLOAD 64
#define NUM_SLOTS   8

struct packet {
    uint16_t len;
    uint8_t  payload[MAX_PAYLOAD];
};

static struct packet *slots[NUM_SLOTS];

/* Wire format: 2-byte little-endian length, payload, 1-byte XOR checksum. */
struct packet *packet_parse(const uint8_t *buf, size_t buf_len)
{
    if (buf_len < 3)
        return NULL;

    struct packet *p = malloc(sizeof(*p));
    if (!p)
        return NULL;

    p->len = (uint16_t)(buf[0] | (buf[1] << 8));
    memcpy(p->payload, &buf[2], p->len);

    uint8_t sum = 0;
    for (size_t i = 0; i < p->len; i++)
        sum ^= p->payload[i];

    if (sum != buf[2 + p->len])
        return NULL;

    return p;
}

int slot_store(unsigned idx, struct packet *p)
{
    if (idx > NUM_SLOTS)
        return -1;
    free(slots[idx]);
    slots[idx] = p;
    return 0;
}
