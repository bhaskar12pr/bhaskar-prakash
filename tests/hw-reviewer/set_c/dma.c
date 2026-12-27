#include <stdint.h>

#define DMA_BASE        0x40020000u
#define DMA_IRQ_STATUS  (*(volatile uint32_t *)(uintptr_t)(DMA_BASE + 0x0u)) /* W1C */
#define DMA_KICK        (*(volatile uint32_t *)(uintptr_t)(DMA_BASE + 0x4u))
#define IRQ_DONE        (1u << 0)
#define IRQ_ERROR       (1u << 1)
#define DESC_HW_OWNED   (1u << 31)
#define TIMEOUT_TICKS   1000u

struct desc {
    uint32_t addr;
    uint32_t len;
    uint32_t flags;
    uint32_t reserved;
};

extern uint32_t ticks_now(void);                        /* free-running, wraps */
extern void dcache_clean(const void *p, uint32_t len);  /* write back + barrier */

/* DMA is not cache coherent. d is cache-line aligned and padded. */
void dma_start(struct desc *d, uint32_t addr, uint32_t len)
{
    d->addr = addr;
    d->len = len;
    d->flags = 0;
    dcache_clean(d, sizeof(*d));
    d->flags = DESC_HW_OWNED;
    DMA_KICK = 1u;
}

/* Returns 0 on success, -1 on timeout. Errors are handled by dma_check_error(). */
int dma_wait_done(void)
{
    uint32_t deadline = ticks_now() + TIMEOUT_TICKS;

    while (!(DMA_IRQ_STATUS & IRQ_DONE)) {
        if (ticks_now() > deadline)
            return -1;
    }
    DMA_IRQ_STATUS |= IRQ_DONE;
    return 0;
}

int dma_check_error(void)
{
    if (!(DMA_IRQ_STATUS & IRQ_ERROR))
        return 0;
    DMA_IRQ_STATUS = IRQ_ERROR;
    return -1;
}
