// SPDX-License-Identifier: MIT
// Single-hart SRAM entry on ESP-Mosaico. No ROM, SDK or flash image.
.section .text
.globl _start
_start:
    li t0, 0x20583000       // GPIO low bank
    li t1, 8                // GPIO3
    sw t1, 0x38(t0)         // ENABLE_W1TS
    lw t2, 0x34(t0)
    and t2, t2, t1
    bne t2, t1, fail
    sw t1, 0x08(t0)         // OUT_W1TS
    lw t2, 0x04(t0)
    and t2, t2, t1
    bne t2, t1, fail
    sw t1, 0x0c(t0)         // OUT_W1TC
    lw t2, 0x04(t0)
    and t2, t2, t1
    bnez t2, fail

    li t0, 0x2038a000       // UART0 FIFO
    li t1, 'S'
    sw t1, 0(t0)
    li t1, '3'
    sw t1, 0(t0)
    li t1, '1'
    sw t1, 0(t0)
    li t1, 10
    sw t1, 0(t0)
done:
    j done
fail:
    li t0, 0x2038a000
    li t1, '!'
    sw t1, 0(t0)
    j done
