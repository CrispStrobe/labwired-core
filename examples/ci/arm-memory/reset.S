/* SPDX-License-Identifier: MIT
 * Cortex-M reset and RAM smoke. The linker supplies the vector address. */
.syntax unified
.thumb
.section .text,"ax",%progbits
.word RAM_BASE + 4096
.word reset
.global reset
.thumb_func
reset:
    ldr r0, =RAM_BASE
    movs r1, #73
    str r1, [r0]
    ldr r2, [r0]
    adds r2, #1
    str r2, [r0, #4]
1:  b 1b
