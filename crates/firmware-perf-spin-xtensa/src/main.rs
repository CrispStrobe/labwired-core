// LabWired - Firmware Simulation Platform
// Copyright (C) 2026 Andrii Shylenko
//
// This software is released under the MIT License.
// See the LICENSE file in the project root for full license information.

//! Xtensa throughput fixture for `scripts/perf/board_perf.py`.
//!
//! The Xtensa twin of `crates/firmware-perf-spin`: the same bare ALU spin loop,
//! no peripheral touched, so every host instruction the simulator spends on a
//! step is its own overhead.
//!
//! `esp-hal`'s `linkall.x` supplies the selected chip's memory layout. LabWired
//! loads the ELF, seeds the stack and windowed ABI, and enters `main` directly.
//! The loop uses a stack slot for `black_box` and needs no HAL initialization.
//!
//! A number from this fixture is comparable to *this board's own history*, not
//! to a Cortex-M board's: a different ISA means a different instruction mix per
//! simulated step.

#![no_std]
#![no_main]

use esp_hal::main;
use panic_halt as _;

#[main]
fn main() -> ! {
    let mut acc: u32 = 0;
    loop {
        // `black_box` keeps LLVM from folding the loop away. Xtensa emits the
        // short stack-store loop used by the throughput gate.
        acc = acc.wrapping_add(1);
        core::hint::black_box(acc);
    }
}
