#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RING_SIZE 16u /* power of two, so index wrap-around stays consistent */

/* Single-threaded byte queue. Zero-initialise before use. */
struct ring {
    uint32_t head;
    uint32_t tail;
    uint8_t  data[RING_SIZE];
};

bool ring_put(struct ring *r, uint8_t byte)
{
    if (r == NULL || r->head - r->tail == RING_SIZE)
        return false;
    r->data[r->head % RING_SIZE] = byte;
    r->head++;
    return true;
}

bool ring_get(struct ring *r, uint8_t *out)
{
    if (r == NULL || out == NULL || r->head == r->tail)
        return false;
    *out = r->data[r->tail % RING_SIZE];
    r->tail++;
    return true;
}
