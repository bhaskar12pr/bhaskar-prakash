#include <stdint.h>

#define UART_BASE     0x40001000u
#define UART_CTRL     0x00u
#define UART_STATUS   0x04u
#define UART_DATA     0x08u

#define STATUS_TX_FULL   (1u << 0)
#define STATUS_RX_EMPTY  (1u << 2)

static inline uint32_t reg_read(uint32_t off)
{
    return *(uint32_t *)(uintptr_t)(UART_BASE + off);
}

static inline void reg_write(uint32_t off, uint32_t val)
{
    *(uint32_t *)(uintptr_t)(UART_BASE + off) = val;
}

void uart_init(void)
{
    reg_write(UART_CTRL, 1u);
}

void uart_putc(uint8_t c)
{
    while (reg_read(UART_STATUS) & STATUS_TX_FULL)
        ;
    reg_write(UART_DATA, c);
}

int uart_getc(void)
{
    if (reg_read(UART_STATUS) & STATUS_RX_EMPTY)
        return -1;
    return (int)(reg_read(UART_DATA) & 0xFFu);
}
