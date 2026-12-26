# ESP32-S31 SRAM smoke test

This RV32I guest starts at `0x2f000000` on the ESP-Mosaico system. It enables
GPIO3, sets and clears the output latch, and checks each change by reading
the register back. A successful sequence sends `S31` and a line feed through
UART0. A failed readback sends `!` instead. The CLI also checks the final
enable and output bits.

From the repository root, with Clang and LLD installed, run

```sh
examples/esp32s31-io/build.sh
LABWIRED_ESP32S31_ROM='' cargo run --locked -p labwired-cli --bin labwired --features event-scheduler -- test \
  --script examples/esp32s31-io/io-smoke.yaml --output-dir out/chips/esp32s31
```

The example requires no SDK or external ROM. It covers the primary hart,
registers and serial output. Boot ROM, secondary hart startup, the external
button and physical LED behavior are outside its scope.
