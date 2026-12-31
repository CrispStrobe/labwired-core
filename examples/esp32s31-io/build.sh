#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p target
clang --target=riscv32-unknown-elf -march=rv32i -mabi=ilp32 -nostdlib -fuse-ld=lld \
  -Wl,--no-relax,-T,examples/esp32s31-io/io-smoke.ld \
  examples/esp32s31-io/io-smoke.S -o target/esp32s31-io.elf
