/* SPDX-License-Identifier: MIT */
ENTRY(_start)
MEMORY { SRAM (rx) : ORIGIN = 0x2f000000, LENGTH = 512K }
SECTIONS { .text : { *(.text*) } > SRAM }
